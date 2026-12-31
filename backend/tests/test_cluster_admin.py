"""DR-043 后台簇审核发布真库、API 与业务场景测试。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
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
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import AppUser
from app.routers import public as public_router
from app.services import cluster_admin as admin_service

SECRET_BODY = "评论原文正文绝对不能出现在后台详情响应里"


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
    """干净测试库 + 独立会话工厂 + 临时审计目录 + 缓存失效记录器。"""
    await _truncate(migrated_db)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    invalidations: list[dict[str, Any]] = []

    async def _fake_invalidate(*, reason: str, cluster_id: int | None = None) -> bool:
        invalidations.append({"reason": reason, "cluster_id": cluster_id})
        return True

    monkeypatch.setattr(admin_service, "invalidate_public_caches", _fake_invalidate)
    try:
        async with factory() as session:
            yield session, factory, tmp_path, invalidations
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
        app.dependency_overrides[public_router.get_cache_client] = lambda: None
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


async def _create_user(session: AsyncSession, email: str, role: str) -> int:
    user = AppUser(
        email=email,
        password_hash="not-used-for-token-tests",
        role=role,
        is_active=True,
        failed_login_count=0,
    )
    session.add(user)
    await session.commit()
    return int(user.id)


class _Seed:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._seq = 0

    async def category(self, code: str, name: str) -> Category:
        row = Category(code=code, name=name, is_active=True)
        self.session.add(row)
        await self.session.flush()
        return row

    async def theme(self, code: str, name: str) -> Theme:
        row = Theme(code=code, name=name, keywords=["关键词"], priority=50)
        self.session.add(row)
        await self.session.flush()
        return row

    async def product(self, name: str, category_id: int) -> Product:
        self._seq += 1
        row = Product(
            itunes_track_id=900000 + self._seq,
            name=name,
            category_id=category_id,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def cluster(
        self,
        *,
        title: str,
        category_id: int | None,
        theme_id: int | None,
        status: str = "draft",
        gap: str | None = "50.00",
        one_liner: str | None = "一句话候选",
        version: int = 0,
    ) -> Cluster:
        row = Cluster(
            title=title,
            one_liner=one_liner,
            category_id=category_id,
            theme_id=theme_id,
            status=status,
            version=version,
            gap_score=Decimal(gap) if gap is not None else None,
            trend="up",
            signal_level="B",
            coverage_start=date(2026, 12, 1),
            coverage_end=date(2026, 12, 22),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def evidence(self, product_id: int, theme_id: int, tag: str) -> Evidence:
        self._seq += 1
        row = Evidence(
            product_id=product_id,
            source="appstore",
            channel="appstore",
            source_ref=f"ref-{tag}-{self._seq}",
            source_url=f"https://apps.apple.com/app/id{product_id}",
            rating=2,
            body=SECRET_BODY,
            summary_60=f"摘要{tag}",
            review_date=date(2026, 12, 10),
            theme_id=theme_id,
            dedup_hash=f"dedup-{tag}-{self._seq}",
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def add_members(
        self, cluster_id: int, *, evidence_count: int, product_count: int
    ) -> list[int]:
        theme_row = (
            await self.session.execute(select(Cluster.theme_id).where(Cluster.id == cluster_id))
        ).scalar_one()
        category_row = (
            await self.session.execute(select(Cluster.category_id).where(Cluster.id == cluster_id))
        ).scalar_one()
        products = []
        for i in range(product_count):
            products.append(await self.product(f"产品{i}-{self._seq}", category_row))
        ids: list[int] = []
        for i in range(evidence_count):
            prod = products[i % len(products)]
            ev = await self.evidence(prod.id, int(theme_row), f"{cluster_id}-{i}")
            self.session.add(ClusterEvidence(cluster_id=cluster_id, evidence_id=ev.id))
            ids.append(int(ev.id))
        await self.session.commit()
        return sorted(ids)


async def _publish_ready_cluster(
    session: AsyncSession, seed: _Seed, title: str = "达标草稿簇"
) -> tuple[Cluster, list[int]]:
    category = await seed.category(f"cat-{title}", "记账理财")
    theme = await seed.theme(f"theme-{title}", "广告骚扰")
    cluster = await seed.cluster(title=title, category_id=category.id, theme_id=theme.id)
    ev_ids = await seed.add_members(int(cluster.id), evidence_count=5, product_count=3)
    return cluster, ev_ids


async def test_gwt1_publish_gate_blocked_and_auth(env: Any) -> None:
    """GWT-1：证据 4 条/产品 2 款发布被 422 逐条拒绝且仍为 draft；游客 401/普通用户 403。"""
    session, factory, _tmp, invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops@example.com", "admin")
    user_id = await _create_user(session, "user@example.com", "user")
    category = await seed.category("acc", "记账理财")
    theme = await seed.theme("ads", "广告骚扰")
    cluster = await seed.cluster(title="门禁不足", category_id=category.id, theme_id=theme.id)
    await seed.add_members(int(cluster.id), evidence_count=4, product_count=2)
    cluster_id = int(cluster.id)
    async with _client(session, factory) as client:
        guest = await client.post(f"/api/admin/clusters/{cluster_id}/publish")
        assert guest.status_code == 401
        normal = await client.post(
            f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(user_id, "user")
        )
        assert normal.status_code == 403
        blocked = await client.post(
            f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id)
        )
        assert blocked.status_code == 422
        body = blocked.json()
        assert body["code"] == "publish_blocked"
        assert "证据不足 5 条（当前 4 条）" in body["reasons"]
        assert "覆盖产品不足 3 款（当前 2 款）" in body["reasons"]
    await session.refresh(cluster)
    assert cluster.status == "draft"
    assert int(cluster.version) == 0
    count = (
        await session.execute(
            select(func.count(ClusterVersion.id)).where(ClusterVersion.cluster_id == cluster_id)
        )
    ).scalar_one()
    assert count == 0
    assert invalidations == []


async def test_gwt2_publish_visible_audit_and_cache_invalidation(env: Any) -> None:
    """GWT-2：门禁满足发布写 version+1 快照（含 evidence_ids）、审计、失效缓存；前台立即可见。"""
    session, factory, _tmp, invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops2@example.com", "admin")
    cluster, ev_ids = await _publish_ready_cluster(session, seed, "发布成功簇")
    cluster_id = int(cluster.id)
    async with _client(session, factory) as client:
        published = await client.post(
            f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id)
        )
        assert published.status_code == 200
        body = published.json()
        assert body["status"] == "published"
        assert body["version"] == 1
        assert body["republished"] is False
        assert body["evidence_count"] == 5
        assert body["product_count"] == 3
        home = await client.get("/api/clusters")
        assert home.status_code == 200
        ids = [item["id"] for item in home.json()["items"]]
        assert cluster.id in ids
        detail = await client.get(f"/api/clusters/{cluster_id}")
        assert detail.status_code == 200
        assert detail.json()["cluster"]["title"] == "发布成功簇"
        admin_detail = await client.get(
            f"/api/admin/clusters/{cluster_id}", headers=_auth(admin_id)
        )
        assert admin_detail.status_code == 200
        assert admin_detail.json()["latest_published"]["published_by_email"] == "o***@example.com"
    await session.refresh(cluster)
    assert cluster.status == "published"
    assert int(cluster.version) == 1
    assert int(cluster.published_by or 0) == admin_id
    assert cluster.published_at is not None
    snapshot = (
        await session.execute(
            select(ClusterVersion).where(
                ClusterVersion.cluster_id == cluster_id, ClusterVersion.version == 1
            )
        )
    ).scalar_one()
    assert snapshot.snapshot["evidence_ids"] == ev_ids
    assert snapshot.snapshot["published_by"] == admin_id
    assert snapshot.snapshot["title"] == "发布成功簇"
    assert snapshot.snapshot["coverage_start"] == "2026-12-10"
    assert snapshot.snapshot["coverage_end"] == "2026-12-10"
    events = [e for e in read_audit_events() if e["event"] == "cluster_published"]
    assert len(events) == 1
    assert events[0]["user_id"] == admin_id
    assert events[0]["role"] == "admin"
    assert invalidations == [{"reason": "publish", "cluster_id": int(cluster.id)}]


async def test_gwt3_edit_published_keeps_front_until_republish(env: Any) -> None:
    """GWT-3：发布后编辑工作字段前台不变；重新发布 version+1 才变；快照成员冻结（TD-056）。"""
    session, factory, _tmp, invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops3@example.com", "admin")
    cluster, ev_ids = await _publish_ready_cluster(session, seed, "初始标题")
    cluster_id = int(cluster.id)
    async with _client(session, factory) as client:
        assert (
            await client.post(f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id))
        ).status_code == 200

        # 发布后新增第 6 条成员：旧快照成员仍应冻结为 5 条
        extra_ev = await seed.evidence(
            int(
                (
                    await session.execute(
                        select(Evidence.product_id).where(Evidence.id == ev_ids[0])
                    )
                ).scalar_one()
            ),
            int(
                (
                    await session.execute(select(Cluster.theme_id).where(Cluster.id == cluster_id))
                ).scalar_one()
            ),
            "extra",
        )
        session.add(ClusterEvidence(cluster_id=cluster.id, evidence_id=extra_ev.id))
        await session.commit()

        edited = await client.patch(
            f"/api/admin/clusters/{cluster.id}",
            json={
                "title": "改后的标题",
                "one_liner": "改后的一句话",
                "scene_tags": ["场景A", "场景A", "场景B"],
                "audience_tags": ["新手"],
                "counter_evidence": "也有用户说可以接受",
            },
            headers=_auth(admin_id),
        )
        assert edited.status_code == 200
        work = edited.json()["cluster"]
        assert work["title"] == "改后的标题"
        assert work["status"] == "published"
        assert work["version"] == 1
        assert work["scene_tags"] == ["场景A", "场景B"]

        # 前台仍读旧快照（标题/一句话/反证/首页都不变，证据链仍 5 条）
        home = await client.get("/api/clusters")
        item = next(i for i in home.json()["items"] if i["id"] == cluster.id)
        assert item["title"] == "初始标题"
        detail = await client.get(f"/api/clusters/{cluster_id}")
        assert detail.status_code == 200
        assert detail.json()["cluster"]["title"] == "初始标题"
        assert detail.json()["cluster"]["one_liner"] == "一句话候选"
        assert detail.json()["counter_evidence"] is None
        evidence = await client.get(f"/api/clusters/{cluster.id}/evidence")
        assert evidence.status_code == 200
        assert evidence.json()["total"] == 5
        events = [e for e in read_audit_events() if e["event"] == "cluster_updated"]
        assert len(events) == 1
        assert events[0]["user_id"] == admin_id

        republished = await client.post(
            f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id)
        )
        assert republished.status_code == 200
        assert republished.json()["version"] == 2
        assert republished.json()["republished"] is True
        assert republished.json()["evidence_count"] == 6
        detail2 = await client.get(f"/api/clusters/{cluster_id}")
        assert detail2.json()["cluster"]["title"] == "改后的标题"
        assert detail2.json()["cluster"]["one_liner"] == "改后的一句话"
        assert detail2.json()["counter_evidence"] == "也有用户说可以接受"
        assert detail2.json()["cluster"]["version"] == 2
        evidence2 = await client.get(f"/api/clusters/{cluster.id}/evidence")
        assert evidence2.json()["total"] == 6
    snapshots = (
        (
            await session.execute(
                select(ClusterVersion.version)
                .where(ClusterVersion.cluster_id == cluster_id)
                .order_by(ClusterVersion.version.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [int(v) for v in snapshots] == [1, 2]
    assert invalidations == [
        {"reason": "publish", "cluster_id": int(cluster.id)},
        {"reason": "publish", "cluster_id": int(cluster.id)},
    ]


async def test_gwt4_archive_hides_front_keeps_history_and_terminal(env: Any) -> None:
    """GWT-4/GWT-5：归档后前台 404/列表移除，快照与证据保留；archived 终态其他转移 409。"""
    session, factory, _tmp, invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops4@example.com", "admin")
    cluster, _ = await _publish_ready_cluster(session, seed, "待归档簇")
    cluster_id = int(cluster.id)
    async with _client(session, factory) as client:
        assert (
            await client.post(f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id))
        ).status_code == 200
        archived = await client.post(
            f"/api/admin/clusters/{cluster_id}/archive", headers=_auth(admin_id)
        )
        assert archived.status_code == 200
        assert archived.json()["status"] == "archived"
        assert (await client.get(f"/api/clusters/{cluster_id}")).status_code == 404
        home_ids = [i["id"] for i in (await client.get("/api/clusters")).json()["items"]]
        assert cluster_id not in home_ids
        for action in ("publish", "unpublish", "archive"):
            resp = await client.post(
                f"/api/admin/clusters/{cluster_id}/{action}", headers=_auth(admin_id)
            )
            assert resp.status_code == 409, action
            assert resp.json()["code"] == "invalid_transition"
        patch = await client.patch(
            f"/api/admin/clusters/{cluster_id}",
            json={"title": "不能改"},
            headers=_auth(admin_id),
        )
        assert patch.status_code == 409
    snap_count = (
        await session.execute(
            select(func.count(ClusterVersion.id)).where(ClusterVersion.cluster_id == cluster_id)
        )
    ).scalar_one()
    member_count = (
        await session.execute(
            select(func.count(ClusterEvidence.evidence_id)).where(
                ClusterEvidence.cluster_id == cluster_id
            )
        )
    ).scalar_one()
    assert snap_count == 1
    assert member_count == 5
    archived_state = (
        await session.execute(
            select(Cluster.status, Cluster.version).where(Cluster.id == cluster_id)
        )
    ).one()
    assert archived_state[0] == "archived"
    assert invalidations[-1] == {"reason": "archive", "cluster_id": cluster_id}
    events = [e for e in read_audit_events() if e["event"] == "cluster_archived"]
    assert len(events) == 1


async def test_unpublish_to_draft_then_republish_version_increments(env: Any) -> None:
    """published→draft 下架回草稿（前台隐藏、快照保留）；再发布 version+1。"""
    session, factory, _tmp, invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops5@example.com", "admin")
    cluster, _ = await _publish_ready_cluster(session, seed, "下架再发布")
    cluster_id = int(cluster.id)
    async with _client(session, factory) as client:
        assert (
            await client.post(f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id))
        ).status_code == 200
        unpublished = await client.post(
            f"/api/admin/clusters/{cluster_id}/unpublish", headers=_auth(admin_id)
        )
        assert unpublished.status_code == 200
        assert unpublished.json()["status"] == "draft"
        assert (await client.get(f"/api/clusters/{cluster_id}")).status_code == 404
        assert cluster_id not in [
            i["id"] for i in (await client.get("/api/clusters")).json()["items"]
        ]
        again = await client.post(
            f"/api/admin/clusters/{cluster_id}/publish", headers=_auth(admin_id)
        )
        assert again.status_code == 200
        assert again.json()["version"] == 2
        assert (await client.get(f"/api/clusters/{cluster_id}")).status_code == 200
    await session.refresh(cluster)
    assert cluster.status == "published"
    assert int(cluster.version) == 2
    assert {"reason": "unpublish", "cluster_id": int(cluster.id)} in invalidations
    events = {e["event"] for e in read_audit_events()}
    assert "cluster_unpublished" in events


async def test_draft_invalid_transitions_and_merge_split(env: Any) -> None:
    """非法转移 409；草稿合并/拆分沿用 DR-022 规则并写审计；跨品类合并 422。"""
    session, factory, _tmp, _invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops6@example.com", "admin")
    category = await seed.category("cat-m", "记账理财")
    other_category = await seed.category("cat-o", "笔记")
    theme = await seed.theme("theme-m", "广告骚扰")
    draft = await seed.cluster(title="源草稿", category_id=category.id, theme_id=theme.id)
    target = await seed.cluster(title="目标草稿", category_id=category.id, theme_id=theme.id)
    cross = await seed.cluster(title="跨品类草稿", category_id=other_category.id, theme_id=theme.id)
    await seed.add_members(int(draft.id), evidence_count=2, product_count=1)
    await seed.add_members(int(target.id), evidence_count=3, product_count=2)
    await seed.add_members(int(cross.id), evidence_count=1, product_count=1)
    draft_id, target_id, cross_id = int(draft.id), int(target.id), int(cross.id)
    async with _client(session, factory) as client:
        for action in ("unpublish", "archive"):
            resp = await client.post(
                f"/api/admin/clusters/{draft_id}/{action}", headers=_auth(admin_id)
            )
            assert resp.status_code == 409
        cross_merge = await client.post(
            f"/api/admin/clusters/{draft_id}/merge",
            json={"target_id": cross_id},
            headers=_auth(admin_id),
        )
        assert cross_merge.status_code == 422
        merged = await client.post(
            f"/api/admin/clusters/{draft_id}/merge",
            json={"target_id": target_id},
            headers=_auth(admin_id),
        )
        assert merged.status_code == 200
        assert merged.json()["target_version"] == 1
        assert merged.json()["moved_evidence"] == 2
        await session.refresh(draft)
        await session.refresh(target)
        assert draft.status == "archived"
        assert target.one_liner is None

        # 拆分：从目标草稿拆出 1 条成员
        target_members = (
            (
                await session.execute(
                    select(ClusterEvidence.evidence_id).where(
                        ClusterEvidence.cluster_id == target_id
                    )
                )
            )
            .scalars()
            .all()
        )
        split = await client.post(
            f"/api/admin/clusters/{target_id}/split",
            json={"evidence_ids": [int(target_members[0])]},
            headers=_auth(admin_id),
        )
        assert split.status_code == 200
        assert split.json()["moved_evidence"] == 1
        assert split.json()["new_cluster_id"] != target_id
        whole = await client.post(
            f"/api/admin/clusters/{target_id}/split",
            json={"evidence_ids": [int(x) for x in target_members[1:]]},
            headers=_auth(admin_id),
        )
        assert whole.status_code == 422

        # published 簇不能合并/拆分
        published_cluster, _ = await _publish_ready_cluster(session, seed, "发布不可合并")
        assert (
            await client.post(
                f"/api/admin/clusters/{published_cluster.id}/publish", headers=_auth(admin_id)
            )
        ).status_code == 200
        not_draft = await client.post(
            f"/api/admin/clusters/{target_id}/merge",
            json={"target_id": published_cluster.id},
            headers=_auth(admin_id),
        )
        assert not_draft.status_code == 409
    events = {e["event"] for e in read_audit_events()}
    assert "cluster_merged" in events
    assert "cluster_split" in events


async def test_admin_list_detail_edit_validation_and_no_body(env: Any) -> None:
    """列表筛选/分页/门禁缺口、详情不含正文、PATCH 校验与清空字段。"""
    session, factory, _tmp, _invalidations = env
    seed = _Seed(session)
    admin_id = await _create_user(session, "ops7@example.com", "admin")
    category = await seed.category("cat-l", "记账理财")
    theme = await seed.theme("theme-l", "广告骚扰")
    draft = await seed.cluster(title="可搜索草稿标题", category_id=category.id, theme_id=theme.id)
    await seed.add_members(int(draft.id), evidence_count=4, product_count=2)
    draft_id = int(draft.id)
    async with _client(session, factory) as client:
        listed = await client.get(
            "/api/admin/clusters?status=draft&q=可搜索&page=1&size=10",
            headers=_auth(admin_id),
        )
        assert listed.status_code == 200
        data = listed.json()
        assert data["total"] == 1
        item = data["items"][0]
        assert item["id"] == draft_id
        assert item["gate_blockers"] == [
            "证据不足 5 条（当前 4 条）",
            "覆盖产品不足 3 款（当前 2 款）",
        ]
        bad_status = await client.get("/api/admin/clusters?status=bad", headers=_auth(admin_id))
        assert bad_status.status_code == 422
        detail = await client.get(f"/api/admin/clusters/{draft_id}", headers=_auth(admin_id))
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["cluster"]["title"] == "可搜索草稿标题"
        assert len(payload["members"]) == 4
        assert all(len(m["summary_60"]) <= 60 for m in payload["members"])
        assert SECRET_BODY not in json.dumps(payload, ensure_ascii=False)
        assert "body" not in json.dumps(payload, ensure_ascii=False)

        empty = await client.patch(
            f"/api/admin/clusters/{draft_id}", json={}, headers=_auth(admin_id)
        )
        assert empty.status_code == 422
        blank_title = await client.patch(
            f"/api/admin/clusters/{draft_id}",
            json={"title": "   "},
            headers=_auth(admin_id),
        )
        assert blank_title.status_code == 422
        long_title = await client.patch(
            f"/api/admin/clusters/{draft_id}",
            json={"title": "x" * 81},
            headers=_auth(admin_id),
        )
        assert long_title.status_code == 422
        too_many_tags = await client.patch(
            f"/api/admin/clusters/{draft_id}",
            json={"scene_tags": [str(i) for i in range(11)]},
            headers=_auth(admin_id),
        )
        assert too_many_tags.status_code == 422
        cleared = await client.patch(
            f"/api/admin/clusters/{draft_id}",
            json={"one_liner": None, "counter_evidence": "  "},
            headers=_auth(admin_id),
        )
        assert cleared.status_code == 200
        assert cleared.json()["cluster"]["one_liner"] is None
        assert cleared.json()["cluster"]["counter_evidence"] is None
        missing = await client.get("/api/admin/clusters/999999", headers=_auth(admin_id))
        assert missing.status_code == 404
    assert (
        SECRET_BODY
        not in (await session.execute(text("SELECT summary_60 FROM evidence"))).scalars().first()
    )
