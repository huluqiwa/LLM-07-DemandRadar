"""DR-041 鉴权与登录真库/API 集成与业务场景测试。

覆盖 GWT-1~5 与红线：
- 登录失败 5 次锁 15 分钟、第 6 次正确密码也 429；
- 刷新令牌每次轮换、旧令牌重放 401、并发只成功一次；
- `/api/admin/*` 统一拦截：游客 401、普通用户 403 + 审计、篡改角色仍以库为准、管理员放行；
- 密码 bcrypt cost 12、全库/响应/审计无明文密码与令牌；
- 登出撤销会话并清 Cookie；注册/重复邮箱/密码规则；`/api/auth/me`；停用用户；
- `users ensure-admin` 复用管理员引导（幂等）。
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import cli as cli_module
from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token, hash_password, verify_password
from app.config import get_settings
from app.main import app
from app.models.users import AppUser, UserSession
from app.services import auth as auth_service
from app.services.auth import (
    AuthSessionResult,
    InvalidRefreshError,
)
from app.services.cluster_review import resolve_operator_admin

PASSWORD = "Correct-Horse-9!"
WRONG = "definitely-wrong-9"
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
    password: str = PASSWORD,
    role: str = "user",
    active: bool = True,
) -> AppUser:
    user = AppUser(
        email=email.strip().lower(),
        password_hash=await _hash(password),
        role=role,
        is_active=active,
        failed_login_count=0,
    )
    session.add(user)
    await session.commit()
    return user


async def _load_user(factory: async_sessionmaker[AsyncSession], user_id: int) -> AppUser:
    async with factory() as fresh:
        user = await fresh.get(AppUser, user_id)
        assert user is not None
        return user


async def _session_rows(factory: async_sessionmaker[AsyncSession]) -> list[UserSession]:
    async with factory() as fresh:
        return list((await fresh.execute(select(UserSession).order_by(UserSession.id))).scalars())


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


def _set_cookies(response: Any) -> list[str]:
    return [value for key, value in response.headers.multi_items() if key.lower() == "set-cookie"]


def _cookie_header(resp_set_cookies: list[str], name: str) -> str | None:
    prefix = f"{name}="
    for header in resp_set_cookies:
        if header.startswith(prefix):
            return header.split(";", 1)[0].split("=", 1)[1]
    return None


async def test_gwt1_login_lockout_after_five_failures(env: Any) -> None:
    """GWT-1：连续 5 次错误密码置 locked_until≈15 分钟；第 6 次即使正确也 429；到期后可登录清零。"""
    session, factory, tmp_path = env
    user = await _create_user(session, "lin@example.com")
    user_id, user_email = user.id, user.email

    async with _client(session, factory) as client:
        for attempt in (1, 2, 3, 4):
            resp = await client.post(
                "/api/auth/login", json={"email": " LIN@Example.com ", "password": WRONG}
            )
            assert resp.status_code == 401
            body = resp.json()
            assert body["code"] == "invalid_credentials"
            assert body["message"] == "邮箱或密码不正确"
            assert "trace_id" in body
            row = await _load_user(factory, user_id)
            assert row.failed_login_count == attempt
            assert row.locked_until is None

        fifth = await client.post("/api/auth/login", json={"email": user_email, "password": WRONG})
        assert fifth.status_code == 401
        locked_user = await _load_user(factory, user_id)
        assert locked_user.failed_login_count == 5
        assert locked_user.locked_until is not None
        remaining = locked_user.locked_until - datetime.now(UTC)
        assert timedelta(minutes=13) <= remaining <= timedelta(minutes=16)

        sixth = await client.post(
            "/api/auth/login", json={"email": user.email, "password": PASSWORD}
        )
        assert sixth.status_code == 429
        body = sixth.json()
        assert body["code"] == "account_locked"
        assert "trace_id" in body
        retry_after = int(sixth.headers["Retry-After"])
        assert 1 <= retry_after <= 15 * 60
        assert await _session_rows(factory) == []

        # 锁定到期（模拟时间过去）：正确密码可登录并清零计数
        async with factory() as fresh:
            await fresh.execute(
                update(AppUser)
                .where(AppUser.id == user_id)
                .values(locked_until=datetime.now(UTC) - timedelta(minutes=1))
            )
            await fresh.commit()
        ok = await client.post("/api/auth/login", json={"email": user_email, "password": PASSWORD})
        assert ok.status_code == 200
        assert ok.json()["user"] == {"id": user_id, "email": user_email, "role": "user"}
        unlocked = await _load_user(factory, user_id)
        assert unlocked.failed_login_count == 0
        assert unlocked.locked_until is None
        assert len(await _session_rows(factory)) == 1

    events = read_audit_events()
    assert any(e["event"] == "login_locked" and e["user_id"] == user_id for e in events)
    assert any(e["event"] == "login_success" and e["user_id"] == user_id for e in events)
    raw_audit = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    assert PASSWORD not in raw_audit
    assert WRONG not in raw_audit
    assert user_email not in raw_audit


async def test_login_unknown_disabled_and_invalid_input(env: Any) -> None:
    """未知邮箱与错误密码同一 401 文案；停用用户凭据正确 403；非法邮箱/空密码 422。"""
    session, factory, _tmp = env
    disabled = await _create_user(session, "off@example.com", active=False)

    async with _client(session, factory) as client:
        unknown = await client.post(
            "/api/auth/login", json={"email": "ghost@example.com", "password": WRONG}
        )
        wrong_user = await _create_user(session, "real@example.com")
        wrong = await client.post(
            "/api/auth/login", json={"email": wrong_user.email, "password": WRONG}
        )
        assert unknown.status_code == 401 and wrong.status_code == 401
        assert unknown.json()["code"] == wrong.json()["code"] == "invalid_credentials"
        assert unknown.json()["message"] == wrong.json()["message"]

        off = await client.post(
            "/api/auth/login", json={"email": disabled.email, "password": PASSWORD}
        )
        assert off.status_code == 403
        assert off.json()["code"] == "account_disabled"
        assert await _session_rows(factory) == []

        bad_email = await client.post(
            "/api/auth/login", json={"email": "not-an-email", "password": PASSWORD}
        )
        assert bad_email.status_code == 422
        assert bad_email.json()["code"] == "invalid_request"

        missing = await client.post("/api/auth/login", json={"email": "a@example.com"})
        assert missing.status_code == 422
        assert missing.json()["code"] == "invalid_request"


async def test_gwt2_refresh_rotates_and_old_token_rejected(env: Any) -> None:
    """GWT-2：刷新返回新双令牌；旧 refresh 立即失效（401）；新 refresh 可继续；过期令牌 401。"""
    session, factory, _tmp = env
    user = await _create_user(session, "lin@example.com")
    user_id, user_email = user.id, user.email

    async with _client(session, factory) as client:
        login = await client.post(
            "/api/auth/login", json={"email": user_email, "password": PASSWORD}
        )
        assert login.status_code == 200
        login_cookies = _set_cookies(login)
        old_refresh = _cookie_header(login_cookies, "dr_refresh")
        old_access = _cookie_header(login_cookies, "dr_access")
        assert old_refresh and old_access
        for cookie in login_cookies:
            lowered = cookie.lower()
            assert "httponly" in lowered
            assert "samesite=lax" in lowered
            assert "secure" not in lowered  # 默认 COOKIE_SECURE=false
        refresh_header = next(c for c in login_cookies if c.startswith("dr_refresh="))
        access_header = next(c for c in login_cookies if c.startswith("dr_access="))
        assert "path=/api/auth" in refresh_header.lower()
        assert "path=/;" in access_header.lower() or "path=/" in access_header.lower()
        assert "max-age=604800" in refresh_header.lower()
        assert "max-age=7200" in access_header.lower()

        refreshed = await client.post("/api/auth/refresh")
        assert refreshed.status_code == 200
        new_cookies = _set_cookies(refreshed)
        new_refresh = _cookie_header(new_cookies, "dr_refresh")
        new_access = _cookie_header(new_cookies, "dr_access")
        assert new_refresh and new_refresh != old_refresh
        assert new_access and new_access != old_access
        assert refreshed.json()["user"]["id"] == user_id

        rows = await _session_rows(factory)
        assert len(rows) == 2
        assert rows[0].revoked_at is not None
        assert rows[1].revoked_at is None

    # 旧 refresh 重放：新会话无 Cookie，手动带旧令牌
    async with _client(session, factory) as replay:
        old_resp = await replay.post(
            "/api/auth/refresh", headers={"cookie": f"dr_refresh={old_refresh}"}
        )
        assert old_resp.status_code == 401
        assert old_resp.json()["code"] == "invalid_refresh"
        assert any("dr_refresh=" in c for c in _set_cookies(old_resp))  # 失败时清 Cookie
        new_resp = await replay.post(
            "/api/auth/refresh", headers={"cookie": f"dr_refresh={new_refresh}"}
        )
        assert new_resp.status_code == 200
        newest_refresh = _cookie_header(_set_cookies(new_resp), "dr_refresh")
        assert newest_refresh

    # 过期 refresh：401
    async with factory() as fresh:
        await fresh.execute(
            update(UserSession)
            .where(UserSession.token_hash == auth_service.hash_refresh_token(newest_refresh))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await fresh.commit()
    async with _client(session, factory) as expired_client:
        expired = await expired_client.post(
            "/api/auth/refresh", headers={"cookie": f"dr_refresh={newest_refresh}"}
        )
        assert expired.status_code == 401
        assert expired.json()["code"] == "invalid_refresh"


async def test_refresh_concurrent_replay_only_one_succeeds(env: Any) -> None:
    """并发用同一个 refresh 刷新：只允许一个成功，另一个 401（原子撤销）。"""
    session, factory, _tmp = env
    user = await _create_user(session, "race@example.com")
    async with _client(session, factory) as client:
        login = await client.post(
            "/api/auth/login", json={"email": user.email, "password": PASSWORD}
        )
        token = _cookie_header(_set_cookies(login), "dr_refresh")
        assert token

    async def _attempt() -> Any:
        async with factory() as own:
            return await auth_service.refresh_session(own, refresh_token=token)

    results = await asyncio.gather(_attempt(), _attempt(), return_exceptions=True)
    successes = [item for item in results if isinstance(item, AuthSessionResult)]
    failures = [item for item in results if isinstance(item, InvalidRefreshError)]
    assert len(successes) == 1
    assert len(failures) == 1
    rows = await _session_rows(factory)
    assert sum(1 for row in rows if row.revoked_at is None) == 1


async def test_gwt3_admin_guard_403_and_audit(env: Any) -> None:
    """GWT-3：普通用户调后台发布路径 403 并写审计；游客 401；管理员放行。"""
    session, factory, tmp_path = env
    normal = await _create_user(session, "normal@example.com")
    admin = await _create_user(session, "admin@example.com", role="admin")
    normal_id, normal_email = normal.id, normal.email
    admin_id, admin_email = admin.id, admin.email

    async with _client(session, factory) as client:
        login = await client.post(
            "/api/auth/login", json={"email": normal_email, "password": PASSWORD}
        )
        assert login.status_code == 200
        access_cookie = _cookie_header(_set_cookies(login), "dr_access")
        assert access_cookie
        denied = await client.post("/api/admin/clusters/1/publish")
        assert denied.status_code == 403
        body = denied.json()
        assert body["code"] == "forbidden"
        trace_id = denied.headers["X-Trace-Id"]
        assert body["trace_id"] == trace_id

    events = read_audit_events()
    matched = [
        e for e in events if e["event"] == "admin_access_denied" and e["user_id"] == normal_id
    ]
    assert len(matched) == 1
    record = matched[0]
    assert record["result"] == "denied"
    assert record["role"] == "user"
    assert record["method"] == "POST"
    assert record["path"] == "/api/admin/clusters/1/publish"
    assert record["reason"] == "not_admin"
    assert record["trace_id"] == trace_id
    raw_audit = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    assert normal_email not in raw_audit
    assert access_cookie not in raw_audit
    assert "dr_access" not in raw_audit

    async with _client(session, factory) as guest:
        guest_resp = await guest.post("/api/admin/clusters/1/publish")
        assert guest_resp.status_code == 401
        assert guest_resp.json()["code"] == "unauthorized"

    # 篡改令牌里的 role 为 admin：仍按数据库角色判定 → 403
    forged = create_access_token(
        normal_id,
        "admin",
        secret=get_settings().jwt_secret,
        expires_minutes=120,
    )
    async with _client(session, factory) as forged_client:
        forged_resp = await forged_client.post(
            "/api/admin/clusters/1/publish", headers={"cookie": f"dr_access={forged}"}
        )
        assert forged_resp.status_code == 403
        assert forged_resp.json()["code"] == "forbidden"

    # 管理员通过中间件（DR-041 尚未挂业务路由 → 404 而不是 401/403）
    async with _client(session, factory) as admin_client:
        admin_login = await admin_client.post(
            "/api/auth/login", json={"email": admin_email, "password": PASSWORD}
        )
        assert admin_login.status_code == 200
        allowed = await admin_client.post("/api/admin/clusters/1/publish")
        assert allowed.status_code == 404
        assert allowed.json()["code"] == "not_found"

    # 停用管理员的旧令牌同样被拦截（每请求查库）
    await session.execute(update(AppUser).where(AppUser.id == admin_id).values(is_active=False))
    await session.commit()
    async with factory() as fresh:
        await fresh.execute(update(AppUser).where(AppUser.id == admin_id).values(is_active=False))
        await fresh.commit()
    active_token = create_access_token(
        admin_id,
        "admin",
        secret=get_settings().jwt_secret,
        expires_minutes=120,
    )
    async with _client(session, factory) as disabled_client:
        blocked = await disabled_client.post(
            "/api/admin/clusters/1/publish", headers={"cookie": f"dr_access={active_token}"}
        )
        assert blocked.status_code == 403
    assert any(
        e["event"] == "admin_access_denied"
        and e["user_id"] == admin_id
        and e["reason"] == "account_disabled"
        for e in read_audit_events()
    )


async def test_gwt4_bcrypt_hash_and_no_secret_leak(env: Any) -> None:
    """GWT-4：注册写 bcrypt cost 12；全库/响应/审计无明文密码与令牌；重复邮箱 409；非法输入 422。"""
    session, factory, tmp_path = env
    password = "Strong-Pass-9"
    async with _client(session, factory) as client:
        created = await client.post(
            "/api/auth/register",
            json={"email": "  New@Example.com ", "password": password, "role": "admin"},
        )
        assert created.status_code == 201
        body = created.json()
        assert set(body["user"]) == {"id", "email", "role"}
        assert body["user"]["email"] == "new@example.com"
        assert body["user"]["role"] == "user"  # 公开注册不能指定管理员
        assert password not in created.text
        assert "dr_access" not in created.text and "dr_refresh" not in created.text
        cookies = _set_cookies(created)
        token = _cookie_header(cookies, "dr_access")
        assert token and token not in created.text
        for header in cookies:
            assert "httponly" in header.lower()

        async with factory() as fresh:
            row = await fresh.get(AppUser, body["user"]["id"])
            assert row is not None
            assert row.password_hash.startswith("$2b$12$")
            assert verify_password(password, row.password_hash)
            assert password not in row.password_hash
        async with factory() as fresh:
            users = list((await fresh.execute(select(AppUser))).scalars())
            assert all(password not in repr(user.__dict__) for user in users)

        duplicate = await client.post(
            "/api/auth/register", json={"email": "new@example.com", "password": "Another-Pass-9"}
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "email_exists"

        cases = [
            {"email": "bad-email", "password": "Valid-Pass-9"},
            {"email": "short@example.com", "password": "1234567"},
            {"email": "long@example.com", "password": "a" * 73},
            {"email": "blank@example.com", "password": "        "},
        ]
        for payload in cases:
            resp = await client.post("/api/auth/register", json=payload)
            assert resp.status_code == 422
            assert resp.json()["code"] == "invalid_request"

    raw_audit = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    assert password not in raw_audit
    assert "Another-Pass-9" not in raw_audit
    assert "new@example.com" not in raw_audit
    assert token not in raw_audit
    assert any(e["event"] == "register_success" for e in read_audit_events())


async def test_gwt5_logout_revokes_session_and_clears_cookies(env: Any) -> None:
    """GWT-5：登出撤销 user_session、清 Cookie、旧 refresh 401；重复登出幂等 204。"""
    session, factory, _tmp = env
    user = await _create_user(session, "lin@example.com")
    user_email = user.email
    async with _client(session, factory) as client:
        login = await client.post(
            "/api/auth/login", json={"email": user_email, "password": PASSWORD}
        )
        assert login.status_code == 200
        refresh_token = _cookie_header(_set_cookies(login), "dr_refresh")
        assert refresh_token
        me = await client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == user_email

        logout = await client.post("/api/auth/logout")
        assert logout.status_code == 204
        clear_cookies = _set_cookies(logout)
        assert any(c.startswith("dr_access=;") or c.startswith("dr_access=") for c in clear_cookies)
        assert any(
            c.startswith("dr_refresh=") and ("max-age=0" in c.lower() or "expires=" in c.lower())
            for c in clear_cookies
        )
        assert client.cookies.get("dr_refresh") in (None, "")

        rows = await _session_rows(factory)
        assert len(rows) == 1
        assert rows[0].revoked_at is not None

        again = await client.post("/api/auth/logout")
        assert again.status_code == 204
        after_me = await client.get("/api/auth/me")
        assert after_me.status_code == 401
        assert after_me.json()["code"] == "unauthorized"

    async with _client(session, factory) as replay:
        resp = await replay.post(
            "/api/auth/refresh", headers={"cookie": f"dr_refresh={refresh_token}"}
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == "invalid_refresh"


async def test_me_rejects_expired_tampered_and_inactive(env: Any) -> None:
    """`/api/auth/me`：无 Cookie/篡改/过期令牌 401；停用用户 401；停用用户刷新 403。"""
    session, factory, _tmp = env
    user = await _create_user(session, "me@example.com")
    user_id, user_email = user.id, user.email
    secret = get_settings().jwt_secret
    expired = create_access_token(
        user_id,
        "user",
        secret=secret,
        expires_minutes=120,
        now=datetime.now(UTC) - timedelta(hours=3),
    )
    valid = create_access_token(user_id, "user", secret=secret, expires_minutes=120)
    tampered = valid[:-2] + ("AA" if not valid.endswith("AA") else "BB")

    async with _client(session, factory) as client:
        assert (await client.get("/api/auth/me")).status_code == 401
        expired_resp = await client.get("/api/auth/me", headers={"cookie": f"dr_access={expired}"})
        assert expired_resp.status_code == 401
        tampered_resp = await client.get(
            "/api/auth/me", headers={"cookie": f"dr_access={tampered}"}
        )
        assert tampered_resp.status_code == 401
        ok_resp = await client.get("/api/auth/me", headers={"cookie": f"dr_access={valid}"})
        assert ok_resp.status_code == 200
        assert ok_resp.json()["user"]["id"] == user_id

    # 停用后：me 401；refresh 403 且撤销会话
    async with factory() as fresh:
        login_svc = await auth_service.login(
            fresh, email=user_email, password=PASSWORD, trace_id="t-disable"
        )
        refresh_token = login_svc.refresh_token
        await fresh.execute(update(AppUser).where(AppUser.id == user_id).values(is_active=False))
        await fresh.commit()
    session.expire_all()
    async with _client(session, factory) as client:
        disabled_me = await client.get("/api/auth/me", headers={"cookie": f"dr_access={valid}"})
        assert disabled_me.status_code == 401
        disabled_refresh = await client.post(
            "/api/auth/refresh", headers={"cookie": f"dr_refresh={refresh_token}"}
        )
        assert disabled_refresh.status_code == 403
        assert disabled_refresh.json()["code"] == "account_disabled"
    rows = await _session_rows(factory)
    assert all(row.revoked_at is not None for row in rows)


async def test_revoke_user_sessions_helper(env: Any) -> None:
    """服务层一次性撤销某用户全部刷新令牌会话（供停用/删除/踢下线复用）。"""
    session, factory, _tmp = env
    user = await _create_user(session, "revoke@example.com")
    async with factory() as fresh:
        first = await auth_service.login(fresh, email=user.email, password=PASSWORD)
        second = await auth_service.login(fresh, email=user.email, password=PASSWORD)
        assert first.refresh_token != second.refresh_token
        revoked = await auth_service.revoke_user_sessions(fresh, user_id=user.id)
        await fresh.commit()
        assert revoked == 2
        assert await auth_service.revoke_user_sessions(fresh, user_id=user.id) == 0
    rows = await _session_rows(factory)
    assert len(rows) == 2
    assert all(row.revoked_at is not None for row in rows)


async def test_users_ensure_admin_is_idempotent_and_bcrypt_12(env: Any) -> None:
    """K4：管理员引导按归一化邮箱创建（bcrypt cost 12）、幂等、大小写均可登录、重复注册 409。"""
    session, factory, _tmp = env
    init_password = "Strong-Init-Pass-123!"
    cfg = get_settings().model_copy(
        update={"admin_email": "Ops@Example.com", "admin_init_password": init_password}
    )
    first = await resolve_operator_admin(session, settings=cfg)
    await session.commit()
    assert first.email == "ops@example.com"
    assert first.role == "admin"
    assert first.is_active is True
    assert first.password_hash.startswith("$2b$12$")
    assert verify_password(init_password, first.password_hash)
    second = await resolve_operator_admin(session, settings=cfg)
    await session.commit()
    assert second.id == first.id
    async with session.begin():
        count = (await session.execute(select(func.count(AppUser.id)))).scalar_one()
    assert count == 1

    async with _client(session, factory) as client:
        upper = await client.post(
            "/api/auth/login", json={"email": "OPS@EXAMPLE.COM", "password": init_password}
        )
        lower = await client.post(
            "/api/auth/login", json={"email": "ops@example.com", "password": init_password}
        )
        assert upper.status_code == 200 and lower.status_code == 200
        assert upper.json()["user"]["role"] == "admin"
        duplicate = await client.post(
            "/api/auth/register", json={"email": "Ops@Example.com", "password": "Another-Pass-9"}
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "email_exists"


async def test_login_accepts_legacy_uppercase_email(env: Any) -> None:
    """历史已有大小写混合邮箱行（如旧版 .env 创建的管理员）也能用小写登录，重复注册被拒。"""
    session, factory, _tmp = env
    legacy = AppUser(
        email="Legacy@Example.com",
        password_hash=await _hash(PASSWORD),
        role="user",
        is_active=True,
        failed_login_count=0,
    )
    session.add(legacy)
    await session.commit()
    async with _client(session, factory) as client:
        ok = await client.post(
            "/api/auth/login", json={"email": "legacy@example.com", "password": PASSWORD}
        )
        assert ok.status_code == 200
        assert ok.json()["user"]["email"] == "Legacy@Example.com"
        duplicate = await client.post(
            "/api/auth/register", json={"email": "LEGACY@example.com", "password": "Another-Pass-9"}
        )
        assert duplicate.status_code == 409


async def test_cookie_secure_flag_follows_setting(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """COOKIE_SECURE=true 时 access/refresh 两个 Cookie 都带 Secure 标记。"""
    session, factory, _tmp = env
    user = await _create_user(session, "secure@example.com")
    from app.routers import auth as auth_router_module

    secure_settings = get_settings().model_copy(update={"cookie_secure": True})
    monkeypatch.setattr(auth_router_module, "get_settings", lambda: secure_settings)
    async with _client(session, factory) as client:
        resp = await client.post(
            "/api/auth/login", json={"email": user.email, "password": PASSWORD}
        )
        assert resp.status_code == 200
        cookies = _set_cookies(resp)
        assert len(cookies) == 2
        for header in cookies:
            assert "httponly" in header.lower()
            assert "samesite=lax" in header.lower()
            assert "; secure" in header.lower()


async def test_admin_guard_deleted_user_and_path_variants(env: Any) -> None:
    """已删除用户的旧令牌返回 401 + user_missing 审计；/api/admin 各路径变体都被拦截。"""
    session, factory, _tmp = env
    deleted = await _create_user(session, "deleted@example.com")
    deleted_id = deleted.id
    token = create_access_token(
        deleted_id, "user", secret=get_settings().jwt_secret, expires_minutes=120
    )
    await session.delete(deleted)
    await session.commit()
    async with _client(session, factory) as client:
        gone = await client.post(
            "/api/admin/clusters/1/publish", headers={"cookie": f"dr_access={token}"}
        )
        assert gone.status_code == 401
        assert gone.json()["code"] == "unauthorized"
    events = [
        e
        for e in read_audit_events()
        if e["event"] == "admin_access_denied" and e["user_id"] == deleted_id
    ]
    assert len(events) == 1
    assert events[0]["reason"] == "user_missing"
    assert events[0]["role"] is None

    normal = await _create_user(session, "variant@example.com")
    async with _client(session, factory) as client:
        login = await client.post(
            "/api/auth/login", json={"email": normal.email, "password": PASSWORD}
        )
        assert login.status_code == 200
        for path in ("/api/admin", "/api/admin/", "/api/admin/clusters/1/publish/"):
            resp = await client.post(path)
            assert resp.status_code == 403, path
            assert resp.json()["code"] == "forbidden"


async def test_refresh_missing_cookie_returns_401(env: Any) -> None:
    """无 refresh Cookie 调刷新：401 invalid_refresh，并清 Cookie。"""
    session, factory, _tmp = env
    async with _client(session, factory) as client:
        resp = await client.post("/api/auth/refresh")
        assert resp.status_code == 401
        assert resp.json()["code"] == "invalid_refresh"
        assert any(c.startswith("dr_refresh=") for c in _set_cookies(resp))


async def test_admin_guard_db_failure_returns_503_with_audit(env: Any) -> None:
    """中间件查库异常时不返回裸 500：统一 503 错误体 + guard_unavailable 审计。"""
    session, factory, _tmp = env
    token = create_access_token(50, "admin", secret=get_settings().jwt_secret, expires_minutes=120)

    class _BrokenFactory:
        def __call__(self) -> Any:
            raise RuntimeError("db down")

    async with _client(session, factory) as client:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(main_module, "get_session_factory", lambda: _BrokenFactory())
            resp = await client.post(
                "/api/admin/clusters/1/publish", headers={"cookie": f"dr_access={token}"}
            )
    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "service_unavailable"
    assert resp.headers["x-trace-id"] == body["trace_id"]
    events = [
        e
        for e in read_audit_events()
        if e["event"] == "admin_access_denied" and e["reason"] == "guard_unavailable"
    ]
    assert len(events) == 1
    assert events[0]["result"] == "error"
    assert events[0]["user_id"] == 50
    assert events[0]["role"] is None


async def test_auth_responses_set_no_store_cache_control(env: Any) -> None:
    """/api/auth/* 的成功、401/422 错误体都带 Cache-Control: no-store，避免缓存登录态。"""
    session, factory, _tmp = env
    user = await _create_user(session, "nostore@example.com")
    async with _client(session, factory) as client:
        bad = await client.post("/api/auth/login", json={"email": user.email, "password": WRONG})
        assert bad.status_code == 401
        assert bad.headers.get("cache-control") == "no-store"
        missing = await client.get("/api/auth/me")
        assert missing.status_code == 401
        assert missing.headers.get("cache-control") == "no-store"
        invalid = await client.post("/api/auth/login", json={"email": user.email})
        assert invalid.status_code == 422
        assert invalid.headers.get("cache-control") == "no-store"
        ok = await client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
        assert ok.status_code == 200
        assert ok.headers.get("cache-control") == "no-store"
        me = await client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.headers.get("cache-control") == "no-store"


async def test_users_cli_parser_and_error_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI：解析 users ensure-admin；缺配置返回 1、管理员不可用返回 2，且不打印密码。"""
    args = cli_module.build_parser().parse_args(["users", "ensure-admin"])
    assert args.command == "users" and args.users_command == "ensure-admin"

    class _FakeFactory:
        def __call__(self) -> Any:
            return _FakeSession()

    class _FakeSession:
        async def __aenter__(self) -> _FakeSession:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

        async def commit(self) -> None:
            return None

    from app.services.cluster_review import ClusterReviewError, OperatorConfigError

    monkeypatch.setattr(cli_module, "get_session_factory", lambda: _FakeFactory())

    async def _raise_missing(*args: Any, **kwargs: Any) -> Any:
        raise OperatorConfigError("缺少管理员引导所需配置: ADMIN_EMAIL")

    monkeypatch.setattr(cli_module, "resolve_operator_admin", _raise_missing)
    assert await cli_module._cmd_users(args) == 1

    async def _raise_unusable(*args: Any, **kwargs: Any) -> Any:
        raise ClusterReviewError("管理员用户不可用")

    monkeypatch.setattr(cli_module, "resolve_operator_admin", _raise_unusable)
    assert await cli_module._cmd_users(args) == 2

    async def _ok(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(id=9, role="admin", email="ops@example.com")

    monkeypatch.setattr(cli_module, "resolve_operator_admin", _ok)
    assert await cli_module._cmd_users(args) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out.strip()) == {"user_id": 9, "role": "admin"}
