"""DR-044 后台主题词表 / 意图词表配置与试跑真库、API 与业务场景测试。"""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token
from app.config import get_settings
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.search import IntentTerm
from app.models.tasks import TaskRun
from app.models.theme import Theme, ThemeCandidate
from app.models.users import AppUser, SearchLog
from app.services import public_search as public_search_service
from app.services import themes as themes_service
from app.services import vocab_admin as vocab_service

SECRET_BODY_MARK = "评论正文绝对不能在试跑结果里出现"


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, intent_term, feedback, search_log, favorite, watch, "
                    "export_log, user_session, product, category, theme, task_state, task_run, "
                    "snapshot, app_user RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    await _truncate(migrated_db)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    published: list[dict[str, Any]] = []

    async def _fake_publish(**kwargs: Any) -> bool:
        published.append(kwargs)
        return True

    monkeypatch.setattr(vocab_service, "publish_reference_invalidation", _fake_publish)
    try:
        async with factory() as session:
            yield session, factory, tmp_path, published
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


def _auth(user_id: int, role: str = "admin") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    async def _override_session():
        yield session

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(main_module, "get_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


async def _create_user(session: AsyncSession, email: str, role: str) -> int:
    row = AppUser(
        email=email,
        password_hash="not-used-for-token-tests",
        role=role,
        is_active=True,
        failed_login_count=0,
    )
    session.add(row)
    await session.commit()
    return int(row.id)


async def _category(session: AsyncSession, code: str, name: str) -> int:
    row = Category(code=code, name=name, is_active=True)
    session.add(row)
    await session.commit()
    return int(row.id)


async def _product(session: AsyncSession, track_id: int, name: str, category_id: int) -> int:
    row = Product(
        itunes_track_id=track_id,
        name=name,
        category_id=category_id,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 22),
    )
    session.add(row)
    await session.commit()
    return int(row.id)


async def _evidence(
    session: AsyncSession,
    *,
    product_id: int,
    body: str,
    summary: str,
    dedup: str,
    review_date: date | None = None,
) -> int:
    row = Evidence(
        product_id=product_id,
        source="appstore",
        channel="appstore",
        source_ref=f"ref-{dedup}",
        source_url=f"https://apps.apple.com/app/id{product_id}",
        rating=2,
        body=body,
        summary_60=summary,
        review_date=review_date or date(2026, 12, 10),
        dedup_hash=f"hash-{dedup}",
    )
    session.add(row)
    await session.commit()
    return int(row.id)


async def test_theme_crud_audit_and_classify_effective(env: Any) -> None:
    """GWT-1/GWT-4：新增/修改主题规则保存后下次归类生效；校验/审计/导出。"""
    session, factory, _tmp, _published = env
    admin_id = await _create_user(session, "vocab-ops@example.com", "admin")
    normal_id = await _create_user(session, "vocab-user@example.com", "user")
    category_id = await _category(session, "vocab-cat", "记账理财")
    product_id = await _product(session, 880001, "测试产品", category_id)
    async with _client(session, factory) as client:
        guest = await client.get("/api/admin/themes")
        assert guest.status_code == 401
        forbidden = await client.get("/api/admin/themes", headers=_auth(normal_id, "user"))
        assert forbidden.status_code == 403

        created = await client.post(
            "/api/admin/themes",
            json={
                "code": "e2e_theme",
                "name": "测试主题",
                "keywords": ["测试关键词甲"],
                "regex_patterns": [r"开屏.{0,3}弹窗"],
                "priority": 50,
            },
            headers=_auth(admin_id),
        )
        assert created.status_code == 201
        theme = created.json()["theme"]
        theme_id = int(theme["id"])
        assert theme["code"] == "e2e_theme"
        assert theme["keywords"] == ["测试关键词甲"]

        ev1 = await _evidence(
            session,
            product_id=product_id,
            body="这里出现测试关键词甲",
            summary="摘要甲",
            dedup="d1",
        )
        await themes_service.classify_pending(session)
        ev1_theme = (
            await session.execute(select(Evidence.theme_id).where(Evidence.id == ev1))
        ).scalar_one()
        assert ev1_theme == theme_id

        updated = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"keywords": ["测试关键词甲", "测试关键词乙"], "priority": 60},
            headers=_auth(admin_id),
        )
        assert updated.status_code == 200
        assert updated.json()["theme"]["keywords"] == ["测试关键词甲", "测试关键词乙"]
        ev2 = await _evidence(
            session, product_id=product_id, body="这里有测试关键词乙", summary="摘要乙", dedup="d2"
        )
        await themes_service.classify_pending(session)
        ev2_theme = (
            await session.execute(select(Evidence.theme_id).where(Evidence.id == ev2))
        ).scalar_one()
        assert ev2_theme == theme_id

        # 校验：重复 code 409、非法正则/嵌套量词/反向引用/非法 code/控制字符 422
        duplicate = await client.post(
            "/api/admin/themes",
            json={"code": "e2e_theme", "name": "重复"},
            headers=_auth(admin_id),
        )
        assert duplicate.status_code == 409
        for bad_payload in (
            {"code": "bad code", "name": "x"},
            {"code": "ok_code_1", "name": "x", "regex_patterns": ["("]},
            {"code": "ok_code_2", "name": "x", "regex_patterns": ["(a+)+"]},
            {"code": "ok_code_3", "name": "x", "regex_patterns": [r"(\w+)\1"]},
            {"code": "ok_code_4", "name": "x", "keywords": ["a\x00b"]},
            {"code": "ok_code_5", "name": "x", "priority": 1001},
            {"code": "ok_code_6", "name": "x", "regex_patterns": ["((a+))+"]},
            {"code": "ok_code_7", "name": "x", "regex_patterns": ["(a|a)+"]},
            {"code": "ok_code_8", "name": "x", "keywords": ["a‮b"]},
        ):
            resp = await client.post("/api/admin/themes", json=bad_payload, headers=_auth(admin_id))
            assert resp.status_code == 422, bad_payload

        # 父级成环校验
        child = await client.post(
            "/api/admin/themes",
            json={"code": "e2e_child", "name": "子主题", "parent_id": theme_id},
            headers=_auth(admin_id),
        )
        assert child.status_code == 201
        child_id = int(child.json()["theme"]["id"])
        cycle = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"parent_id": child_id},
            headers=_auth(admin_id),
        )
        assert cycle.status_code == 422
        self_parent = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"parent_id": theme_id},
            headers=_auth(admin_id),
        )
        assert self_parent.status_code == 422
        immutable_code = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"code": "other_code"},
            headers=_auth(admin_id),
        )
        assert immutable_code.status_code == 422
        null_patch = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"name": None},
            headers=_auth(admin_id),
        )
        assert null_patch.status_code == 422
        same_value = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"name": "测试主题"},
            headers=_auth(admin_id),
        )
        assert same_value.status_code == 422
        missing_patch = await client.patch(
            "/api/admin/themes/999999", json={"name": "x"}, headers=_auth(admin_id)
        )
        assert missing_patch.status_code == 404

        # 软停用：下次归类不再命中
        disabled = await client.patch(
            f"/api/admin/themes/{theme_id}",
            json={"is_active": False},
            headers=_auth(admin_id),
        )
        assert disabled.status_code == 200
        ev3 = await _evidence(
            session, product_id=product_id, body="仍有测试关键词甲", summary="摘要丙", dedup="d3"
        )
        await themes_service.classify_pending(session)
        ev3_theme = (
            await session.execute(select(Evidence.theme_id).where(Evidence.id == ev3))
        ).scalar_one()
        assert ev3_theme is None

        listed = await client.get("/api/admin/themes", headers=_auth(admin_id))
        assert listed.status_code == 200
        body = listed.json()
        assert any(item["id"] == theme_id and item["is_active"] is False for item in body["items"])
        assert "pending_candidate_total" in body

        exported = await client.get("/api/admin/themes/export", headers=_auth(admin_id))
        assert exported.status_code == 200
        assert any(item["code"] == "e2e_theme" for item in exported.json()["themes"])
        events = [e["event"] for e in read_audit_events()]
        assert "theme_created" in events
        assert "theme_updated" in events
        assert "vocab_exported" in events
        created_event = next(e for e in read_audit_events() if e["event"] == "theme_created")
        assert created_event["user_id"] == admin_id


async def test_theme_dryrun_read_only_and_compare(env: Any) -> None:
    """GWT-2/GWT-3：试跑返回改前/改后/新增/丢失/改判且严格零写库；不保存无副作用。"""
    session, factory, _tmp, _published = env
    admin_id = await _create_user(session, "dry-ops@example.com", "admin")
    category_id = await _category(session, "dry-cat", "记账理财")
    product_id = await _product(session, 880002, "试跑产品", category_id)
    async with _client(session, factory) as client:
        created = await client.post(
            "/api/admin/themes",
            json={"code": "dry_old", "name": "旧主题", "keywords": ["旧词"], "priority": 50},
            headers=_auth(admin_id),
        )
        assert created.status_code == 201
        theme_id = int(created.json()["theme"]["id"])
        e_new = await _evidence(
            session,
            product_id=product_id,
            body="只包含新词 " + SECRET_BODY_MARK,
            summary="新词摘要",
            dedup="dry1",
            review_date=date(2026, 12, 11),
        )
        e_old = await _evidence(
            session,
            product_id=product_id,
            body="只包含旧词 " + SECRET_BODY_MARK,
            summary="旧词摘要",
            dedup="dry2",
            review_date=date(2026, 12, 12),
        )
        e_both = await _evidence(
            session,
            product_id=product_id,
            body="同时含旧词和新词 " + SECRET_BODY_MARK,
            summary="双词摘要",
            dedup="dry3",
            review_date=date(2026, 12, 13),
        )
        await _evidence(
            session,
            product_id=product_id,
            body="完全无关的文本",
            summary="无关摘要",
            dedup="dry4",
            review_date=date(2026, 12, 14),
        )

        async def _snapshot() -> dict[str, Any]:
            theme_rows = (
                (await session.execute(select(Theme).order_by(Theme.id.asc()))).scalars().all()
            )
            evidence_rows = (
                (await session.execute(select(Evidence).order_by(Evidence.id.asc())))
                .scalars()
                .all()
            )
            product_rows = (
                (await session.execute(select(Product).order_by(Product.id.asc()))).scalars().all()
            )
            category_rows = (
                (await session.execute(select(Category).order_by(Category.id.asc())))
                .scalars()
                .all()
            )
            return {
                "themes": [
                    (
                        row.id,
                        row.code,
                        row.name,
                        row.parent_id,
                        tuple(row.keywords or ()),
                        tuple(row.regex_patterns or ()),
                        row.priority,
                        row.is_active,
                        row.created_at,
                        row.updated_at,
                    )
                    for row in theme_rows
                ],
                "evidence": [
                    (
                        row.id,
                        row.product_id,
                        row.body,
                        row.summary_60,
                        row.theme_id,
                        row.theme_audit,
                        row.ingested_at,
                    )
                    for row in evidence_rows
                ],
                "products": [
                    (row.id, row.name, row.category_id, row.updated_at) for row in product_rows
                ],
                "categories": [
                    (row.id, row.code, row.name, row.is_active) for row in category_rows
                ],
                "candidates": int(
                    (await session.execute(select(func.count(ThemeCandidate.id)))).scalar_one()
                ),
                "runs": int((await session.execute(select(func.count(TaskRun.id)))).scalar_one()),
                "search_log": int(
                    (await session.execute(select(func.count(SearchLog.id)))).scalar_one()
                ),
            }

        before_snapshot = await _snapshot()
        dryrun = await client.post(
            "/api/admin/themes/dryrun",
            json={
                "themes": [
                    {
                        "id": theme_id,
                        "code": "dry_new",
                        "name": "新主题",
                        "keywords": ["新词"],
                        "regex_patterns": [],
                        "priority": 50,
                        "is_active": True,
                    }
                ]
            },
            headers=_auth(admin_id),
        )
        assert dryrun.status_code == 200
        result = dryrun.json()
        assert result["sample_size"] == 4
        assert result["before"]["matched"] == 2
        assert result["after"]["matched"] == 2
        assert result["before"]["by_theme"]["dry_old"] == 2
        assert result["newly_matched"]["count"] == 1
        assert result["newly_matched"]["samples"][0]["evidence_id"] == e_new
        assert result["lost_matched"]["count"] == 1
        assert result["lost_matched"]["samples"][0]["evidence_id"] == e_old
        assert result["changed_theme"]["count"] == 1
        assert result["changed_theme"]["samples"][0]["evidence_id"] == e_both
        assert all(len(s["summary_60"]) <= 60 for s in result["newly_matched"]["samples"])
        assert SECRET_BODY_MARK not in json.dumps(result, ensure_ascii=False)
        assert "body" not in json.dumps(result, ensure_ascii=False)
        assert await _snapshot() == before_snapshot

        # 试跑后不保存：词表保持旧关键词，已归类结果也不变
        still = (
            await session.execute(select(Theme.keywords).where(Theme.id == theme_id))
        ).scalar_one()
        assert list(still) == ["旧词"]
        bad = await client.post(
            "/api/admin/themes/dryrun",
            json={"themes": [{"code": "dry_old", "keywords": ["x"], "regex_patterns": ["("]}]},
            headers=_auth(admin_id),
        )
        assert bad.status_code == 422
        events = [e["event"] for e in read_audit_events()]
        assert "theme_dryrun" in events


async def test_intent_terms_crud_audit_dryrun_and_cache_refresh(env: Any) -> None:
    """意图词 CRUD/校验/审计/导出、试跑只读对比，保存后清空搜索参考缓存并广播。"""
    session, factory, _tmp, published = env
    admin_id = await _create_user(session, "intent-ops@example.com", "admin")
    category_id = await _category(session, "intent-cat", "记账理财")
    other_category = await _category(session, "intent-other", "笔记")
    await _product(session, 880003, "记账产品", category_id)
    session.add_all(
        [
            SearchLog(user_id=None, query="记账", intent="explore", result_count=1),
            SearchLog(user_id=None, query="闪退", intent="verify_hypothesis", result_count=1),
            SearchLog(user_id=None, query="随便看看", intent="verify_hypothesis", result_count=0),
        ]
    )
    await session.commit()
    async with _client(session, factory) as client:
        created_eval = await client.post(
            "/api/admin/intent-terms",
            json={"term": "闪退", "term_type": "evaluative", "weight": 1.0},
            headers=_auth(admin_id),
        )
        assert created_eval.status_code == 201
        eval_id = int(created_eval.json()["item"]["id"])
        created_cat = await client.post(
            "/api/admin/intent-terms",
            json={"term": "记账", "term_type": "category", "category_id": category_id},
            headers=_auth(admin_id),
        )
        assert created_cat.status_code == 201
        cat_term_id = int(created_cat.json()["item"]["id"])
        assert created_cat.json()["item"]["category_name"] == "记账理财"
        assert len(published) == 2

        for bad_payload in (
            {"term": "闪退", "term_type": "evaluative"},
            {"term": "别名", "term_type": "category"},
            {"term": "别名2", "term_type": "category", "category_id": 999999},
            {"term": "别名3", "term_type": "category", "category_id": 9223372036854775808},
            {"term": "评价", "term_type": "evaluative", "category_id": category_id},
            {"term": "超重", "term_type": "evaluative", "weight": 1.5},
            {"term": "x" * 31, "term_type": "evaluative"},
        ):
            resp = await client.post(
                "/api/admin/intent-terms", json=bad_payload, headers=_auth(admin_id)
            )
            assert resp.status_code in (409, 422), bad_payload
        duplicate = await client.post(
            "/api/admin/intent-terms",
            json={"term": "闪退", "term_type": "evaluative"},
            headers=_auth(admin_id),
        )
        assert duplicate.status_code == 409

        # 保存前填充参考缓存，保存后应被清空
        public_search_service._reference_cache = (time.monotonic() + 30, object())  # noqa: SLF001
        updated = await client.patch(
            f"/api/admin/intent-terms/{eval_id}",
            json={"weight": 0.5},
            headers=_auth(admin_id),
        )
        assert updated.status_code == 200
        assert updated.json()["item"]["weight"] == 0.5
        assert public_search_service._reference_cache is None  # noqa: SLF001
        assert len(published) == 3

        listed = await client.get(
            "/api/admin/intent-terms?term_type=evaluative", headers=_auth(admin_id)
        )
        assert listed.status_code == 200
        assert [item["term"] for item in listed.json()["items"]] == ["闪退"]

        term_count_before = (await session.execute(select(func.count(IntentTerm.id)))).scalar_one()
        log_count_before = (await session.execute(select(func.count(SearchLog.id)))).scalar_one()
        dryrun = await client.post(
            "/api/admin/intent-terms/dryrun",
            json={
                "terms": [
                    {"term": "闪退", "term_type": "evaluative", "weight": 1.0, "is_active": True},
                    {
                        "term": "记账",
                        "term_type": "category",
                        "category_id": category_id,
                        "weight": 1.0,
                        "is_active": True,
                    },
                    {"term": "记账", "term_type": "evaluative", "weight": 1.0, "is_active": True},
                ]
            },
            headers=_auth(admin_id),
        )
        assert dryrun.status_code == 200
        data = dryrun.json()
        assert data["sample_size"] == 3
        assert set(data["before"]["by_intent"]) == {
            "product",
            "verify_hypothesis",
            "explore",
            "fallback",
        }
        assert data["changed_count"] >= 1
        assert any(s["query"] == "记账" for s in data["samples"])
        assert (
            await session.execute(select(func.count(IntentTerm.id)))
        ).scalar_one() == term_count_before
        assert (
            await session.execute(select(func.count(SearchLog.id)))
        ).scalar_one() == log_count_before

        exported = await client.get("/api/admin/intent-terms/export", headers=_auth(admin_id))
        assert exported.status_code == 200
        assert any(item["term"] == "闪退" for item in exported.json()["terms"])
        events = [e["event"] for e in read_audit_events()]
        assert "intent_term_created" in events
        assert "intent_term_updated" in events
        assert "intent_term_dryrun" in events
        assert "vocab_exported" in events
        for bad_draft in (
            {
                "terms": [
                    {"term": "闪退", "term_type": "evaluative", "weight": 1.0},
                    {"term": "闪退", "term_type": "evaluative", "weight": 1.0},
                ]
            },
            {"terms": [{"term": "闪退", "term_type": "evaluative", "weight": 0.0}]},
            {"terms": [{"term": "别名", "term_type": "category", "category_id": 999999}]},
        ):
            bad_dry = await client.post(
                "/api/admin/intent-terms/dryrun", json=bad_draft, headers=_auth(admin_id)
            )
            assert bad_dry.status_code == 422, bad_draft
        null_intent = await client.patch(
            f"/api/admin/intent-terms/{eval_id}",
            json={"term": None},
            headers=_auth(admin_id),
        )
        assert null_intent.status_code == 422
        # 评价词不允许设置 category_id
        bad_cat = await client.patch(
            f"/api/admin/intent-terms/{eval_id}",
            json={"category_id": other_category},
            headers=_auth(admin_id),
        )
        assert bad_cat.status_code == 422
        # 品类别名不允许清空 category_id
        bad_clear = await client.patch(
            f"/api/admin/intent-terms/{cat_term_id}",
            json={"category_id": None},
            headers=_auth(admin_id),
        )
        assert bad_clear.status_code == 422


async def test_intent_save_refreshes_cache_and_search_uses_new_term(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """保存意图词后下一次真实搜索立即按新词生效；publish 失败保存仍成功。"""
    session, factory, _tmp, _published = env
    admin_id = await _create_user(session, "intent-cache@example.com", "admin")
    category_id = await _category(session, "cache-cat", "记账理财")
    await _product(session, 880010, "记账产品", category_id)
    public_search_service.reset_reference_cache()
    async with _client(session, factory) as client:
        before = await public_search_service.get_public_search(
            session, raw_query="闪退", write_log=False
        )
        assert before.intent_source == "fallback"
        assert public_search_service._reference_cache is not None  # noqa: SLF001
        created = await client.post(
            "/api/admin/intent-terms",
            json={"term": "闪退", "term_type": "evaluative", "weight": 1.0},
            headers=_auth(admin_id),
        )
        assert created.status_code == 201
        assert public_search_service._reference_cache is None  # noqa: SLF001
        after = await public_search_service.get_public_search(
            session, raw_query="闪退", write_log=False
        )
        assert after.intent == "verify_hypothesis"
        assert after.intent_source == "scored"

        async def _failed_publish(**_kwargs: Any) -> bool:
            return False

        monkeypatch.setattr(vocab_service, "publish_reference_invalidation", _failed_publish)
        public_search_service._reference_cache = (  # noqa: SLF001
            time.monotonic() + 30,
            object(),
        )
        saved = await client.post(
            "/api/admin/intent-terms",
            json={"term": "卡顿", "term_type": "evaluative", "weight": 0.8},
            headers=_auth(admin_id),
        )
        assert saved.status_code == 201
        assert public_search_service._reference_cache is None  # noqa: SLF001


async def test_theme_dryrun_empty_and_parent_depth_validation(env: Any) -> None:
    """试跑空证据返回 0；父级深度超限拒绝；试跑非法草稿 422。"""
    session, factory, _tmp, _published = env
    admin_id = await _create_user(session, "depth-ops@example.com", "admin")
    async with _client(session, factory) as client:
        parent_id: int | None = None
        ids: list[int] = []
        for index in range(6):
            created = await client.post(
                "/api/admin/themes",
                json={
                    "code": f"depth_{index}",
                    "name": f"层级{index}",
                    "parent_id": parent_id,
                },
                headers=_auth(admin_id),
            )
            assert created.status_code == 201
            parent_id = int(created.json()["theme"]["id"])
            ids.append(parent_id)
        too_deep = await client.post(
            "/api/admin/themes",
            json={"code": "depth_6", "name": "超深", "parent_id": ids[-1]},
            headers=_auth(admin_id),
        )
        assert too_deep.status_code == 422

        empty = await client.post(
            "/api/admin/themes/dryrun",
            json={
                "themes": [{"id": ids[0], "code": "depth_0", "keywords": ["无"], "is_active": True}]
            },
            headers=_auth(admin_id),
        )
        assert empty.status_code == 200
        assert empty.json()["sample_size"] == 0
        assert empty.json()["before"]["matched"] == 0
        assert empty.json()["after"]["matched"] == 0

        duplicate_draft = await client.post(
            "/api/admin/themes/dryrun",
            json={
                "themes": [
                    {"code": "dup_a", "keywords": ["甲"]},
                    {"code": "dup_a", "keywords": ["乙"]},
                ]
            },
            headers=_auth(admin_id),
        )
        assert duplicate_draft.status_code == 422
        bad_regex = await client.post(
            "/api/admin/themes/dryrun",
            json={"themes": [{"code": "bad_re", "regex_patterns": ["((a+))+"]}]},
            headers=_auth(admin_id),
        )
        assert bad_regex.status_code == 422
