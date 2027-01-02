"""DR-054 证据包导出/分享真库集成与业务场景测试。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token
from app.config import get_settings
from app.export_config import ExportConfig
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.evidence_tags import EvidenceTag
from app.models.metrics import Snapshot
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import AppUser, ExportLog, ExportShare
from app.services import opportunity_export as export_service

SECRET_BODY = "绝不应该出现在导出或分享接口里的评论正文" * 6


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE export_share, export_log, evidence_tag, evidence_tag_processed, "
                    "cluster_version, cluster_evidence, cluster, theme_candidate, raw_review, "
                    "evidence, product, category, theme, task_state, task_run, snapshot, "
                    "app_user RESTART IDENTITY CASCADE"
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
    try:
        async with factory() as session:
            yield session, factory, tmp_path
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


async def _user(session: AsyncSession, email: str, *, role: str = "user") -> int:
    user = AppUser(email=email, password_hash="x", role=role, is_active=True)
    session.add(user)
    await session.commit()
    return int(user.id)


def _auth(user_id: int, role: str = "user") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    async def _override_session():
        yield session

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(main_module, "get_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


async def _seed(
    session: AsyncSession,
    *,
    status: str = "published",
    title: str = "快照标题",
) -> dict[str, Any]:
    category = Category(code="accounting", name="记账理财")
    theme = Theme(code="ads_wall", name="开屏与会员墙", keywords=["占位甲"], priority=90)
    session.add_all([category, theme])
    await session.flush()

    def product(track_id: int, name: str) -> Product:
        return Product(
            itunes_track_id=track_id,
            name=name,
            category_id=category.id,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 20),
            is_active=True,
        )

    p1, p2, p3 = product(31001, "甲产品"), product(31002, "乙产品"), product(31003, "丙产品")
    session.add_all([p1, p2, p3])
    await session.flush()

    def metrics(gap: float, share: float) -> dict[str, Any]:
        return {
            "sample_sufficient": True,
            "negative_count_30d": 20,
            "themes": [
                {
                    "theme_id": theme.id,
                    "theme_code": theme.code,
                    "theme_name": theme.name,
                    "cnt_30d": 10,
                    "theme_share": share,
                    "gap_score": gap,
                    "gap_grade": "高" if gap >= 30 else "观察",
                }
            ],
        }

    session.add_all(
        [
            Snapshot(
                scope="product",
                scope_id=p1.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(55.0, 0.8),
            ),
            Snapshot(
                scope="product",
                scope_id=p2.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(45.0, 0.7),
            ),
            Snapshot(
                scope="product",
                scope_id=p3.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(35.0, 0.6),
            ),
        ]
    )
    await session.flush()

    def evidence(product_row: Product, ref: str, summary: str) -> Evidence:
        return Evidence(
            product_id=product_row.id,
            source="appstore",
            channel="appstore",
            source_ref=ref,
            source_url=f"https://example.test/review/{ref}",
            rating=1,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=date(2026, 12, 20),
            theme_id=theme.id,
            dedup_hash=f"dr054-{ref}",
        )

    rows = [
        evidence(p1, "e1", "广告太多，已经换用 iCost 了"),
        evidence(p2, "e2", "希望增加无广告版"),
        evidence(p3, "e3", "愿意付费去广告"),
    ]
    session.add_all(rows)
    await session.flush()
    cluster = Cluster(
        title=title,
        one_liner="用户被开屏广告打断，愿意为无广告版付费",
        category_id=category.id,
        theme_id=theme.id,
        scene_tags=["通勤途中"],
        audience_tags=["高频记账用户"],
        status=status,
        version=1,
        gap_score=45.0,
        signal_level="A",
        trend="up",
        evidence_count=3,
        product_count=3,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 20),
    )
    session.add(cluster)
    await session.flush()
    session.add_all([ClusterEvidence(cluster_id=cluster.id, evidence_id=row.id) for row in rows])
    snapshot = {
        "id": cluster.id,
        "title": cluster.title,
        "one_liner": cluster.one_liner,
        "trend": "up",
        "status": status,
        "version": 1,
        "theme_id": theme.id,
        "gap_score": "45.00",
        "category_id": category.id,
        "coverage_start": "2026-11-01",
        "coverage_end": "2026-12-20",
        "published_at": "2026-12-21T03:00:00+08:00",
        "signal_level": "A",
        "audience_tags": ["高频记账用户"],
        "scene_tags": ["通勤途中"],
        "product_count": 3,
        "evidence_count": 3,
        "evidence_ids": [row.id for row in rows],
    }
    session.add(ClusterVersion(cluster_id=cluster.id, version=1, snapshot=snapshot))
    await session.flush()
    return {"cluster": cluster, "evidence": rows}


@pytest.mark.asyncio
async def test_public_export_config_endpoint(env: Any) -> None:
    """GWT-9：前端可读取有效期选项（路径为固定路由，不在配置中），无需登录。"""
    session, factory, _tmp = env
    async with _client(session, factory) as client:
        resp = await client.get("/api/export/config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is True
        assert body["share_ttl_days"] == 30
        assert body["share_min_ttl_days"] == 1
        assert body["share_max_ttl_days"] == 90
        assert body["share_option_days"] == [7, 30, 90]
        assert "print_path_template" not in body
        assert "share_path_prefix" not in body
        assert resp.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_public_export_config_reflects_runtime_config_and_disabled(
    env: Any, monkeypatch
) -> None:
    """GWT-9：公开配置端点读取实际配置（非硬编码默认值），关闭态返回 enabled=false。"""
    from app.routers import opportunity_export as export_router

    session, factory, _tmp = env
    monkeypatch.setattr(
        export_router,
        "get_export_config",
        lambda: ExportConfig(
            enabled=False,
            share_ttl_days=14,
            share_option_days=[14, 30],
            share_max_per_cluster=5,
        ),
    )
    async with _client(session, factory) as client:
        resp = await client.get("/api/export/config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is False
        assert body["share_ttl_days"] == 14
        assert body["share_option_days"] == [14, 30]
        assert "print_path_template" not in body


@pytest.mark.asyncio
async def test_export_requires_login_and_writes_logs(env: Any) -> None:
    """GWT-1/2/7/8：游客 401；Markdown/JSON/PDF 导出写 export_log；无正文。"""
    session, factory, _tmp = env
    seeded = await _seed(session)
    cluster_id = int(seeded["cluster"].id)
    user_id = await _user(session, "export-user@example.com")
    headers = _auth(user_id)

    async with _client(session, factory) as client:
        guest = await client.post(
            f"/api/opportunities/{cluster_id}/exports", json={"format": "markdown"}
        )
        assert guest.status_code == 401

        md = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=headers,
            json={"format": "markdown"},
        )
        assert md.status_code == 200
        body = md.json()
        assert body["format"] == "markdown"
        assert body["filename"].endswith(".md")
        assert "[E" in body["content"]
        assert "https://example.test/review/e1" in body["content"]
        assert SECRET_BODY not in body["content"]
        assert md.headers["cache-control"] == "no-store"

        js = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=headers,
            json={"format": "json"},
        )
        assert js.status_code == 200
        parsed = json.loads(js.json()["content"])
        assert parsed["cluster_id"] == cluster_id
        assert parsed["export_meta"]["cluster_id"] == cluster_id
        assert SECRET_BODY not in js.json()["content"]

        pdf = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=headers,
            json={"format": "pdf"},
        )
        assert pdf.status_code == 200
        assert pdf.json()["format"] == "pdf"
        assert pdf.json()["content"] == ""
        assert pdf.json()["filename"].endswith(".pdf")

        bad = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=headers,
            json={"format": "docx"},
        )
        assert bad.status_code == 422

    logs = (await session.execute(select(ExportLog).order_by(ExportLog.id))).scalars().all()
    assert [(row.user_id, row.cluster_id, row.format) for row in logs] == [
        (user_id, cluster_id, "markdown"),
        (user_id, cluster_id, "json"),
        (user_id, cluster_id, "pdf"),
    ]


@pytest.mark.asyncio
async def test_export_hidden_for_draft_and_includes_approved_tags(env: Any) -> None:
    """GWT-6/8：草稿簇 404 不写日志；Markdown 仅含 approved 结构化标签。"""
    session, factory, _tmp = env
    seeded = await _seed(session, title="已发布标题")
    cluster = seeded["cluster"]
    cluster_id = int(cluster.id)
    e1 = seeded["evidence"][0]
    user_id = await _user(session, "export-draft@example.com")

    cluster.status = "draft"
    await session.commit()
    async with _client(session, factory) as client:
        resp = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=_auth(user_id),
            json={"format": "markdown"},
        )
        assert resp.status_code == 404
        share_resp = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(user_id),
            json={},
        )
        assert share_resp.status_code == 404
    assert (await session.execute(select(ExportLog))).scalars().all() == []
    assert (await session.execute(select(ExportShare))).scalars().all() == []

    cluster.status = "published"
    session.add_all(
        [
            EvidenceTag(
                evidence_id=e1.id,
                tag_type="switching_intent",
                value="换用 iCost",
                quote_60="已经换用 iCost 了",
                confidence="high",
                method="llm",
                status="approved",
            ),
            EvidenceTag(
                evidence_id=e1.id,
                tag_type="jtbd",
                value="未审核标签",
                quote_60="广告太多",
                confidence="medium",
                method="llm",
                status="pending",
            ),
        ]
    )
    await session.commit()
    async with _client(session, factory) as client:
        resp = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=_auth(user_id),
            json={"format": "markdown"},
        )
        assert resp.status_code == 200
        content = resp.json()["content"]
        assert "迁移意图：换用 iCost" in content
        assert "未审核标签" not in content

    logs = (await session.execute(select(ExportLog))).scalars().all()
    assert len(logs) == 1 and logs[0].cluster_id == cluster_id


@pytest.mark.asyncio
async def test_share_lifecycle_public_read_revoke_and_audit(env: Any) -> None:
    """GWT-5/6/7/8：创建只存 hash、公开只读、列表不泄露 token、撤销与越权。"""
    session, factory, _tmp = env
    seeded = await _seed(session)
    cluster_id = int(seeded["cluster"].id)
    owner = await _user(session, "share-owner@example.com")
    other = await _user(session, "share-other@example.com")
    admin = await _user(session, "share-admin@example.com", role="admin")

    async with _client(session, factory) as client:
        guest = await client.post(
            f"/api/opportunities/{cluster_id}/shares", json={"expires_days": 7}
        )
        assert guest.status_code == 401

        created = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(owner),
            json={"expires_days": 7},
        )
        assert created.status_code == 200
        share = created.json()
        token = share["token"]
        assert share["path"] == f"/share/opportunity/{token}"
        assert len(token) >= 40
        row = (
            await session.execute(select(ExportShare).where(ExportShare.id == share["id"]))
        ).scalar_one()
        assert row.token_hash == export_service.hash_token(token)
        assert token not in row.token_hash

        listed = await client.get(f"/api/opportunities/{cluster_id}/shares", headers=_auth(owner))
        assert listed.status_code == 200
        item = listed.json()["items"][0]
        assert item["active"] is True
        assert "token" not in item and "token_hash" not in item

        public = await client.get(f"/api/shared/opportunities/{token}")
        assert public.status_code == 200
        payload = public.json()
        assert payload["shared"] is True
        assert payload["brief"]["cluster_id"] == cluster_id
        assert payload["brief"]["summary"]["title"] == "快照标题"
        assert SECRET_BODY not in public.text
        assert public.headers["cache-control"] == "no-store"
        assert "noindex" in public.headers["x-robots-tag"]

        other_created = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(other),
            json={},
        )
        assert other_created.status_code == 200
        other_share_id = other_created.json()["id"]
        other_token = other_created.json()["token"]
        default_expires = datetime.fromisoformat(other_created.json()["expires_at"])
        assert 29 <= (default_expires - datetime.now(UTC)).days <= 30
        created_trace = created.headers["x-trace-id"]
        owner_list = await client.get(
            f"/api/opportunities/{cluster_id}/shares", headers=_auth(owner)
        )
        assert [x["id"] for x in owner_list.json()["items"]] == [share["id"]]

        forbidden = await client.delete(f"/api/shares/{other_share_id}", headers=_auth(owner))
        assert forbidden.status_code == 403

        revoked = await client.delete(f"/api/shares/{share['id']}", headers=_auth(owner))
        assert revoked.status_code == 204
        again = await client.delete(f"/api/shares/{share['id']}", headers=_auth(owner))
        assert again.status_code == 204
        gone = await client.get(f"/api/shared/opportunities/{token}")
        assert gone.status_code == 404

        admin_revoke = await client.delete(
            f"/api/shares/{other_share_id}", headers=_auth(admin, "admin")
        )
        assert admin_revoke.status_code == 204
        gone2 = await client.get(f"/api/shared/opportunities/{other_token}")
        assert gone2.status_code == 404

    logs = (await session.execute(select(ExportLog).order_by(ExportLog.id))).scalars().all()
    formats = [row.format for row in logs]
    assert formats.count("share") == 2
    assert formats.count("share_revoke") == 2  # 第二次幂等撤销不重复记日志

    events = read_audit_events()
    assert [e["event"] for e in events].count("share_created") == 2
    assert [e["event"] for e in events].count("share_revoked") == 2
    assert all("token" not in json.dumps(e) for e in events)
    assert any(e["trace_id"] == created_trace for e in events if e["event"] == "share_created")


@pytest.mark.asyncio
async def test_share_expiry_and_unpublish_live_semantics(env: Any) -> None:
    """GWT-6：过期 404；簇下架后 404、重新发布恢复；无效 token 404。"""
    session, factory, _tmp = env
    seeded = await _seed(session)
    cluster = seeded["cluster"]
    cluster_id = int(cluster.id)
    user_id = await _user(session, "share-expiry@example.com")

    async with _client(session, factory) as client:
        created = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(user_id),
            json={"expires_days": 7},
        )
        assert created.status_code == 200
        token = created.json()["token"]
        share_id = created.json()["id"]

        bad = await client.get("/api/shared/opportunities/not-a-valid-token")
        assert bad.status_code == 404
        too_long = await client.get(f"/api/shared/opportunities/{'A' * 200}")
        assert too_long.status_code == 404

        cluster.status = "draft"
        await session.commit()
        hidden = await client.get(f"/api/shared/opportunities/{token}")
        assert hidden.status_code == 404
        draft_list = await client.get(
            f"/api/opportunities/{cluster_id}/shares", headers=_auth(user_id)
        )
        draft_item = draft_list.json()["items"][0]
        assert draft_item["active"] is False
        assert draft_item["cluster_visible"] is False

        cluster.status = "published"
        await session.commit()
        visible = await client.get(f"/api/shared/opportunities/{token}")
        assert visible.status_code == 200

        cluster.status = "archived"
        await session.commit()
        archived = await client.get(f"/api/shared/opportunities/{token}")
        assert archived.status_code == 404
        archived_list = await client.get(
            f"/api/opportunities/{cluster_id}/shares", headers=_auth(user_id)
        )
        archived_item = archived_list.json()["items"][0]
        assert archived_item["active"] is False
        assert archived_item["cluster_visible"] is False
        cluster.status = "published"
        await session.commit()

        share = await session.get(ExportShare, share_id)
        assert share is not None
        now = datetime.now(UTC)
        share.created_at = now - timedelta(days=2)
        share.expires_at = now - timedelta(days=1)
        await session.commit()
        expired = await client.get(f"/api/shared/opportunities/{token}")
        assert expired.status_code == 404
        expired_list = await client.get(
            f"/api/opportunities/{cluster_id}/shares", headers=_auth(user_id)
        )
        expired_item = expired_list.json()["items"][0]
        assert expired_item["active"] is False
        assert expired_item["cluster_visible"] is True


@pytest.mark.asyncio
async def test_share_quota_validation_and_disabled(env: Any) -> None:
    """GWT-6/9：配额上限、过期天数校验、配置关闭 503。"""
    session, _factory, _tmp = env
    seeded = await _seed(session)
    cluster_id = int(seeded["cluster"].id)
    user_id = await _user(session, "share-quota@example.com")
    cfg = ExportConfig(share_max_per_cluster=2)
    first = await export_service.create_share(
        session, user_id=user_id, actor_role="user", cluster_id=cluster_id, config=cfg
    )
    second = await export_service.create_share(
        session, user_id=user_id, actor_role="user", cluster_id=cluster_id, config=cfg
    )
    with pytest.raises(export_service.ShareLimitError):
        await export_service.create_share(
            session, user_id=user_id, actor_role="user", cluster_id=cluster_id, config=cfg
        )
    await export_service.revoke_share(
        session, actor_id=user_id, actor_role="user", share_id=first.id
    )
    third = await export_service.create_share(
        session, user_id=user_id, actor_role="user", cluster_id=cluster_id, config=cfg
    )
    assert third.id != first.id and second.id != third.id
    limited = await export_service.list_shares(
        session, user_id=user_id, cluster_id=cluster_id, limit=1
    )
    assert [item.id for item in limited.items] == [third.id]
    with pytest.raises(export_service.ExportValidationError):
        await export_service.create_share(
            session,
            user_id=user_id,
            actor_role="user",
            cluster_id=cluster_id,
            expires_days=91,
            config=cfg,
        )
    disabled = ExportConfig(enabled=False)
    with pytest.raises(export_service.ExportDisabledError):
        await export_service.export_brief(
            session,
            user_id=user_id,
            cluster_id=cluster_id,
            format="markdown",
            config=disabled,
        )
    with pytest.raises(export_service.ExportDisabledError):
        await export_service.get_shared_brief(session, token=third.token, config=disabled)


@pytest.mark.asyncio
async def test_export_share_disabled_api_returns_503(env: Any, monkeypatch) -> None:
    """GWT-7/9：游客撤销 401、列表 limit 越界 422；配置关闭时导出/创建分享/公开读取均 503。"""
    session, factory, _tmp = env
    seeded = await _seed(session)
    cluster_id = int(seeded["cluster"].id)
    user_id = await _user(session, "export-disabled@example.com")
    async with _client(session, factory) as client:
        created = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(user_id),
            json={"expires_days": 7},
        )
        share_id = created.json()["id"]
        token = created.json()["token"]
        guest_revoke = await client.delete(f"/api/shares/{share_id}")
        assert guest_revoke.status_code == 401
        for bad_limit in ("0", "201"):
            invalid_limit = await client.get(
                f"/api/opportunities/{cluster_id}/shares?limit={bad_limit}",
                headers=_auth(user_id),
            )
            assert invalid_limit.status_code == 422
    monkeypatch.setattr(
        export_service,
        "get_export_config",
        lambda: ExportConfig(enabled=False),
    )
    async with _client(session, factory) as client:
        resp = await client.post(
            f"/api/opportunities/{cluster_id}/exports",
            headers=_auth(user_id),
            json={"format": "markdown"},
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "export_disabled"
        share_resp = await client.post(
            f"/api/opportunities/{cluster_id}/shares",
            headers=_auth(user_id),
            json={},
        )
        assert share_resp.status_code == 503
        assert share_resp.json()["code"] == "export_disabled"
        shared_resp = await client.get(f"/api/shared/opportunities/{token}")
        assert shared_resp.status_code == 503
        assert shared_resp.json()["code"] == "export_disabled"
