"""DR-042 收藏/反馈/账号删除 真库、API 与业务场景测试。"""

from __future__ import annotations

import asyncio
import json
import zlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app import main as main_module
from app.audit import read_account_deletion_records, read_audit_events
from app.auth_tokens import create_access_token, hash_password
from app.config import get_settings
from app.main import app
from app.models.catalog import Product
from app.models.theme import Cluster
from app.models.users import AppUser, Favorite, Feedback, SearchLog, UserSession
from app.services import favorites as favorites_service

PASSWORD = "Correct-Horse-9!"
HASH_CACHE: dict[str, str] = {}


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, product, category, theme, task_state, task_run, "
                    "snapshot, app_user, user_session, favorite, feedback, search_log, watch, "
                    "export_log RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """每个用例一个干净测试库 + 独立会话工厂 + 临时审计目录。"""
    await _truncate(migrated_db)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            session.info["factory"] = factory
            yield session, factory, tmp_path
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


async def _hash(password: str) -> str:
    cached = HASH_CACHE.get(password)
    if cached is None:
        cached = await asyncio.to_thread(hash_password, password, cost=12)
        HASH_CACHE[password] = cached
    return cached


async def _create_user(
    session: AsyncSession,
    email: str,
    *,
    role: str = "user",
    active: bool = True,
    password: str = PASSWORD,
) -> int:
    user = AppUser(
        email=email.strip().lower(),
        password_hash=await _hash(password),
        role=role,
        is_active=active,
        failed_login_count=0,
    )
    session.add(user)
    await session.commit()
    return int(user.id)


async def _create_cluster(session: AsyncSession, title: str, status: str) -> int:
    cluster = Cluster(title=title, status=status, version=1 if status != "draft" else 0)
    session.add(cluster)
    await session.commit()
    return int(cluster.id)


async def _create_product(session: AsyncSession, name: str, *, active: bool = True) -> int:
    product = Product(
        itunes_track_id=zlib.crc32(name.encode("utf-8")) + 1,
        name=name,
        is_active=active,
    )
    session.add(product)
    await session.commit()
    return int(product.id)


def _auth(user_id: int, role: str = "user") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    """挂载测试会话与独立会话工厂（后台中间件查库用）的 HTTP 客户端。"""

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


async def test_gwt1_favorite_is_idempotent_and_hides_draft_clusters(env: Any) -> None:
    """GWT-1：同用户同簇同幂等键两次收藏只一行、两次 200 同体；草稿/归档簇不可收藏。"""
    session, factory, _tmp = env
    user_id = await _create_user(session, "fav@example.com")
    other_id = await _create_user(session, "other@example.com")
    pub_id = await _create_cluster(session, "已发布簇", "published")
    draft_id = await _create_cluster(session, "草稿簇", "draft")
    archived_id = await _create_cluster(session, "归档簇", "archived")
    key = "550e8400-e29b-41d4-a716-446655440000"
    async with _client(session, factory) as client:
        first = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={"Idempotency-Key": key, **_auth(user_id)},
        )
        second = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={"Idempotency-Key": key, **_auth(user_id)},
        )
        assert first.status_code == 200 and second.status_code == 200
        assert first.json() == second.json()
        assert first.json()["cluster_id"] == pub_id
        assert first.json()["favorited"] is True
        assert first.headers.get("cache-control") == "no-store"
        different_key = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={
                "Idempotency-Key": "660e8400-e29b-41d4-a716-446655440000",
                **_auth(user_id),
            },
        )
        assert different_key.status_code == 200
        assert different_key.json() == first.json()
        count = (
            await session.execute(
                select(func.count(Favorite.id)).where(Favorite.cluster_id == pub_id)
            )
        ).scalar_one()
        assert count == 1
        for hidden_id in (draft_id, archived_id):
            resp = await client.post(
                "/api/favorites",
                json={"cluster_id": hidden_id},
                headers={"Idempotency-Key": key, **_auth(user_id)},
            )
            assert resp.status_code == 404
            assert resp.json()["code"] == "not_found"
        missing_key = await client.post(
            "/api/favorites", json={"cluster_id": pub_id}, headers=_auth(user_id)
        )
        assert missing_key.status_code == 422
        other_fav = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={"Idempotency-Key": key, **_auth(other_id)},
        )
        assert other_fav.status_code == 200
        listed = await client.get("/api/favorites", headers=_auth(other_id))
        assert listed.status_code == 200
        assert listed.json() == {"cluster_ids": [pub_id]}
        deleted = await client.delete(f"/api/favorites/{pub_id}", headers=_auth(user_id))
        assert deleted.status_code == 204
        again = await client.delete(f"/api/favorites/{pub_id}", headers=_auth(user_id))
        assert again.status_code == 204
        remaining = (
            await session.execute(
                select(func.count(Favorite.id)).where(Favorite.user_id == user_id)
            )
        ).scalar_one()
        assert remaining == 0
        # 已收藏簇随后归档：GET /api/favorites 不再返回非已发布簇
        archived_later = await _create_cluster(session, "后来归档簇", "published")
        add = await client.post(
            "/api/favorites",
            json={"cluster_id": archived_later},
            headers={
                "Idempotency-Key": "670e8400-e29b-41d4-a716-446655440000",
                **_auth(user_id),
            },
        )
        assert add.status_code == 200
        await session.execute(
            update(Cluster).where(Cluster.id == archived_later).values(status="archived")
        )
        await session.commit()
        after_archive = await client.get("/api/favorites", headers=_auth(user_id))
        assert after_archive.status_code == 200
        assert archived_later not in after_archive.json()["cluster_ids"]


async def test_favorite_concurrent_inserts_keep_single_row(env: Any) -> None:
    """并发收藏同一簇也只剩一行，两个调用都拿到同一 created_at。"""
    _session, factory, _tmp = env
    async with factory() as session:
        user_id = await _create_user(session, "race@example.com")
        pub_id = await _create_cluster(session, "并发簇", "published")
        key = "770e8400-e29b-41d4-a716-446655440000"

    async def _one() -> Any:
        async with factory() as fresh:
            return await favorites_service.create_favorite(
                fresh, user_id=user_id, cluster_id=pub_id, idempotency_key=key
            )

    results = await asyncio.gather(_one(), _one())
    assert results[0].created_at == results[1].created_at
    async with factory() as check:
        count = (
            await check.execute(select(func.count(Favorite.id)).where(Favorite.user_id == user_id))
        ).scalar_one()
        assert count == 1


async def test_gwt2_guest_favorite_returns_401(env: Any) -> None:
    """GWT-2：游客收藏/取消/列表都返回 401，不静默成功。"""
    session, factory, _tmp = env
    pub_id = await _create_cluster(session, "公开簇", "published")
    async with _client(session, factory) as client:
        created = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={"Idempotency-Key": "550e8400-e29b-41d4-a716-446655440000"},
        )
        assert created.status_code == 401
        assert created.json()["code"] == "unauthorized"
        removed = await client.delete(f"/api/favorites/{pub_id}")
        assert removed.status_code == 401
        listed = await client.get("/api/favorites")
        assert listed.status_code == 401


async def test_gwt3_feedback_pending_admin_list_and_idempotency(env: Any) -> None:
    """GWT-3：提交反馈写 pending；幂等重放同 id、不同内容 409；后台列表管理员可见且不含个人标识。"""
    session, factory, _tmp = env
    user_id = await _create_user(session, "fb@example.com")
    admin_id = await _create_user(session, "admin@example.com", role="admin")
    pub_id = await _create_cluster(session, "反馈目标簇", "published")
    draft_id = await _create_cluster(session, "反馈草稿簇", "draft")
    product_id = await _create_product(session, "反馈产品")
    inactive_id = await _create_product(session, "停用产品", active=False)
    key = "880e8400-e29b-41d4-a716-446655440000"
    async with _client(session, factory) as client:
        created = await client.post(
            "/api/feedback",
            json={
                "target_type": "cluster",
                "target_id": pub_id,
                "content": "  希望增加按月份筛选  ",
            },
            headers={"Idempotency-Key": key, **_auth(user_id)},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["status"] == "pending"
        replay = await client.post(
            "/api/feedback",
            json={
                "target_type": "cluster",
                "target_id": pub_id,
                "content": "希望增加按月份筛选",
            },
            headers={"Idempotency-Key": key, **_auth(user_id)},
        )
        assert replay.status_code == 200
        assert replay.json() == body
        conflict = await client.post(
            "/api/feedback",
            json={"target_type": "general", "content": "换内容"},
            headers={"Idempotency-Key": key, **_auth(user_id)},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"

        rows = (await session.execute(select(Feedback))).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.status == "pending"
        assert row.user_id == user_id
        assert row.content == "希望增加按月份筛选"
        assert row.idempotency_key == f"user:{user_id}:{key}"

        for payload in (
            {"target_type": "cluster", "target_id": draft_id, "content": "看不到"},
            {"target_type": "product", "target_id": inactive_id, "content": "停用"},
            {"target_type": "cluster", "target_id": 999999, "content": "不存在"},
        ):
            resp = await client.post(
                "/api/feedback",
                json=payload,
                headers={
                    "Idempotency-Key": "990e8400-e29b-41d4-a716-446655440000",
                    **_auth(user_id),
                },
            )
            assert resp.status_code == 404
        bad_payloads = (
            {"target_type": "general", "target_id": pub_id, "content": "多余目标"},
            {"target_type": "cluster", "content": "缺目标"},
            {"target_type": "general", "content": "   "},
            {"target_type": "general", "content": "x" * 501},
            {"target_type": "general", "content": "a\x00b"},
        )
        for payload in bad_payloads:
            resp = await client.post(
                "/api/feedback",
                json=payload,
                headers={
                    "Idempotency-Key": "aa0e8400-e29b-41d4-a716-446655440000",
                    **_auth(user_id),
                },
            )
            assert resp.status_code == 422
        guest = await client.post(
            "/api/feedback",
            json={"target_type": "general", "content": "游客"},
            headers={"Idempotency-Key": "bb0e8400-e29b-41d4-a716-446655440000"},
        )
        assert guest.status_code == 401

        for idx, payload in enumerate(
            (
                {
                    "target_type": "product",
                    "target_id": product_id,
                    "content": "产品反馈" + chr(10) + "第二行",
                },
                {"target_type": "general", "content": "通用反馈"},
            )
        ):
            resp = await client.post(
                "/api/feedback",
                json=payload,
                headers={
                    "Idempotency-Key": f"cc0e8400-e29b-41d4-a716-44665544000{idx}",
                    **_auth(user_id),
                },
            )
            assert resp.status_code == 201
        product_content = (
            await session.execute(select(Feedback.content).where(Feedback.target_type == "product"))
        ).scalar_one()
        assert product_content == "产品反馈" + chr(10) + "第二行"

        accepted = Feedback(
            user_id=user_id,
            target_type="general",
            content="已处理反馈",
            idempotency_key=f"user:{user_id}:accepted-key-1",
            status="accepted",
        )
        session.add(accepted)
        await session.commit()

        guest_list = await client.get("/api/admin/feedback")
        assert guest_list.status_code == 401
        forbidden = await client.get("/api/admin/feedback", headers=_auth(user_id))
        assert forbidden.status_code == 403
        admin_list = await client.get("/api/admin/feedback", headers=_auth(admin_id, "admin"))
        assert admin_list.status_code == 200
        assert admin_list.headers.get("cache-control") == "no-store"
        listed = admin_list.json()
        assert listed["total"] == 3
        assert len(listed["items"]) == 3
        contents = [item["content"] for item in listed["items"]]
        assert "希望增加按月份筛选" in contents
        assert "已处理反馈" not in contents
        raw = json.dumps(listed, ensure_ascii=False)
        assert "user:" not in raw
        assert "fb@example.com" not in raw
        assert "user_id" not in raw
        too_many = await client.get(
            "/api/admin/feedback?limit=101", headers=_auth(admin_id, "admin")
        )
        assert too_many.status_code == 422


async def test_gwt4_delete_account_clears_data_and_writes_record(env: Any) -> None:
    """GWT-4：删除用户清除收藏/反馈/会话/用户行、匿名化搜索日志、写删除记录并让旧令牌失效。"""
    session, factory, tmp_path = env
    user_id = await _create_user(session, "delete-me@example.com")
    pub_id = await _create_cluster(session, "待删除收藏簇", "published")
    search_log = SearchLog(user_id=user_id, query="记账 广告", intent="verify", result_count=3)
    session.add(search_log)
    await session.commit()
    log_id = int(search_log.id)
    async with _client(session, factory) as client:
        guest_delete = await client.request(
            "DELETE", "/api/auth/account", json={"password": PASSWORD}
        )
        assert guest_delete.status_code == 401
        assert guest_delete.json()["code"] == "unauthorized"
        login = await client.post(
            "/api/auth/login",
            json={"email": "delete-me@example.com", "password": PASSWORD},
        )
        assert login.status_code == 200
        set_cookies = [
            value for key, value in login.headers.multi_items() if key.lower() == "set-cookie"
        ]
        access_cookie = next(c.split(";", 1)[0] for c in set_cookies if c.startswith("dr_access="))
        refresh_cookie = next(
            c.split(";", 1)[0] for c in set_cookies if c.startswith("dr_refresh=")
        )
        fav = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={"Idempotency-Key": "dd0e8400-e29b-41d4-a716-446655440000"},
        )
        assert fav.status_code == 200
        fb = await client.post(
            "/api/feedback",
            json={"target_type": "general", "content": "删除前的反馈"},
            headers={"Idempotency-Key": "ee0e8400-e29b-41d4-a716-446655440000"},
        )
        assert fb.status_code == 201
        wrong = await client.request(
            "DELETE", "/api/auth/account", json={"password": "Wrong-Password-9"}
        )
        assert wrong.status_code == 401
        assert wrong.json()["code"] == "invalid_credentials"
        still_there = (
            await session.execute(select(func.count(AppUser.id)).where(AppUser.id == user_id))
        ).scalar_one()
        assert still_there == 1

        deleted = await client.request("DELETE", "/api/auth/account", json={"password": PASSWORD})
        assert deleted.status_code == 204
        clear_cookies = [
            value for key, value in deleted.headers.multi_items() if key.lower() == "set-cookie"
        ]
        assert any(c.startswith("dr_access=") for c in clear_cookies)
        assert any(c.startswith("dr_refresh=") for c in clear_cookies)

        user_count = (
            await session.execute(select(func.count(AppUser.id)).where(AppUser.id == user_id))
        ).scalar_one()
        assert user_count == 0
        for model in (Favorite, Feedback, UserSession):
            count = (
                await session.execute(select(func.count(model.id)).where(model.user_id == user_id))
            ).scalar_one()
            assert count == 0
        user_on_log = (
            await session.execute(select(SearchLog.user_id).where(SearchLog.id == log_id))
        ).scalar_one()
        assert user_on_log is None

        delete_trace_id = deleted.headers.get("x-trace-id")
        assert delete_trace_id
        old_me = await client.get("/api/auth/me", headers={"cookie": access_cookie})
        assert old_me.status_code == 401
        old_refresh = await client.post("/api/auth/refresh", headers={"cookie": refresh_cookie})
        assert old_refresh.status_code == 401
        old_fav = await client.post(
            "/api/favorites",
            json={"cluster_id": pub_id},
            headers={
                "cookie": access_cookie,
                "Idempotency-Key": "ff0e8400-e29b-41d4-a716-446655440000",
            },
        )
        assert old_fav.status_code == 401
        old_fb = await client.post(
            "/api/feedback",
            json={"target_type": "general", "content": "旧令牌"},
            headers={
                "cookie": access_cookie,
                "Idempotency-Key": "ff0e8400-e29b-41d4-a716-446655440001",
            },
        )
        assert old_fb.status_code == 401

    records = read_account_deletion_records()
    assert len(records) == 1
    record = records[0]
    assert record["favorites_deleted"] == 1
    assert record["feedback_deleted"] == 1
    assert record["sessions_revoked"] == 1
    raw_file = (tmp_path / "logs" / "account_deletions.jsonl").read_text(encoding="utf-8")
    assert raw_file.count("\n") == 1
    assert "delete-me@example.com" not in raw_file
    assert f"user:{user_id}" not in raw_file
    assert "user_id" not in raw_file
    audit_events = read_audit_events()
    deleted_events = [
        e for e in audit_events if e["event"] == "account_deleted" and e["user_id"] == user_id
    ]
    assert len(deleted_events) == 1
    assert deleted_events[0]["result"] == "success"
    assert deleted_events[0]["path"] == "/api/auth/account"
    assert deleted_events[0]["trace_id"] == delete_trace_id
    assert "Correct-Horse-9!" not in json.dumps(audit_events)


async def test_feedback_concurrent_same_key_keeps_single_row(env: Any) -> None:
    """并发提交同一反馈（同用户同键同内容）只落一行，两个调用返回同一 feedback_id。"""
    _session, factory, _tmp = env
    async with factory() as session:
        user_id = await _create_user(session, "fb-race@example.com")
        key = "120e8400-e29b-41d4-a716-446655440000"

    async def _one() -> Any:
        from app.services import feedback as feedback_service

        async with factory() as fresh:
            return await feedback_service.create_feedback(
                fresh,
                user_id=user_id,
                target_type="general",
                target_id=None,
                content="并发反馈",
                idempotency_key=key,
            )

    results = await asyncio.gather(_one(), _one())
    assert results[0].feedback_id == results[1].feedback_id
    assert sorted(item.created for item in results) == [False, True]
    async with factory() as check:
        count = (
            await check.execute(select(func.count(Feedback.id)).where(Feedback.user_id == user_id))
        ).scalar_one()
        assert count == 1


async def test_account_delete_password_lockout_and_audit(env: Any) -> None:
    """删除用户密码确认失败 5 次锁定 15 分钟，第 6 次即使密码正确也 429；写审计事件。"""
    from app.audit import read_audit_events

    session, factory, _tmp = env
    user_id = await _create_user(session, "delete-lock@example.com")
    async with _client(session, factory) as client:
        for i in range(4):
            resp = await client.request(
                "DELETE",
                "/api/auth/account",
                json={"password": "Wrong-Password-9"},
                headers=_auth(user_id),
            )
            assert resp.status_code == 401, i
            assert resp.json()["code"] == "invalid_credentials"
        fifth = await client.request(
            "DELETE",
            "/api/auth/account",
            json={"password": "Wrong-Password-9"},
            headers=_auth(user_id),
        )
        assert fifth.status_code == 401
        locked = await client.request(
            "DELETE",
            "/api/auth/account",
            json={"password": PASSWORD},
            headers=_auth(user_id),
        )
        assert locked.status_code == 429
        assert locked.json()["code"] == "account_locked"
        assert int(locked.headers["retry-after"]) > 0
    count = (
        await session.execute(select(func.count(AppUser.id)).where(AppUser.id == user_id))
    ).scalar_one()
    assert count == 1
    events = read_audit_events()
    failures = [
        e for e in events if e["event"] == "account_delete_failure" and e["user_id"] == user_id
    ]
    assert len(failures) >= 5
    assert any(e["event"] == "account_delete_locked" and e["user_id"] == user_id for e in events)
    assert all(e["trace_id"] for e in events if e["event"].startswith("account_delete"))
    assert all("Wrong-Password-9" not in json.dumps(e) for e in events)


async def test_admin_cannot_self_delete_account(env: Any) -> None:
    """管理员用户禁止自助删除，返回 403 且数据保留。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "ops-delete@example.com", role="admin")
    async with _client(session, factory) as client:
        resp = await client.request(
            "DELETE",
            "/api/auth/account",
            json={"password": PASSWORD},
            headers=_auth(admin_id, "admin"),
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == "admin_account_delete_forbidden"
        count = (
            await session.execute(select(func.count(AppUser.id)).where(AppUser.id == admin_id))
        ).scalar_one()
        assert count == 1
    assert read_account_deletion_records() == []
