"""FastAPI 入口：存活/依赖探活、公开前台接口与统一错误契约。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import health
from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.auth_tokens import TokenInvalidError, decode_access_token
from app.catalog_config import get_catalog_config
from app.cluster_angles import get_cluster_angles_config
from app.config import get_settings
from app.daily_config import get_daily_config
from app.db import get_session_factory
from app.demand_probe_config import get_demand_probe_config
from app.errors import error_response, get_trace_id
from app.evidence_tags_config import get_evidence_tags_config
from app.export_config import get_export_config
from app.feedback_config import get_feedback_config
from app.live_probe_config import get_live_probe_config
from app.log_redaction import install_access_log_redaction
from app.models.users import AppUser
from app.on_demand_config import get_on_demand_config
from app.opportunity_config import get_opportunity_config
from app.routers import admin_catalog as admin_catalog_router
from app.routers import admin_clusters as admin_clusters_router
from app.routers import admin_evidence_tags as admin_evidence_tags_router
from app.routers import admin_feedback as admin_feedback_router
from app.routers import admin_logs as admin_logs_router
from app.routers import admin_tasks as admin_tasks_router
from app.routers import admin_vocab as admin_vocab_router
from app.routers import auth as auth_router
from app.routers import favorites as favorites_router
from app.routers import feedback as feedback_router
from app.routers import live_probe as live_probe_router
from app.routers import on_demand as on_demand_router
from app.routers import opportunity as opportunity_router
from app.routers import opportunity_export as opportunity_export_router
from app.routers import public as public_router
from app.routers import shared_opportunity as shared_opportunity_router
from app.routers import watch as watch_router
from app.search_config import get_search_config
from app.search_templates import get_conclusion_templates
from app.services import public_search as search_service
from app.services.auth import AuthError
from app.services.reference_invalidation import reference_invalidation_loop
from app.tasks_config import get_tasks_config
from app.vocab_admin_config import get_vocab_admin_config
from app.watch_config import get_watch_config

logger = logging.getLogger("demand_radar")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """启动搜索日志定时落库任务；停机时取消任务并把缓冲里剩余的日志写完（尽力而为）。"""
    flush_task = asyncio.create_task(search_service.search_log_flush_loop())
    reference_task = asyncio.create_task(reference_invalidation_loop())
    try:
        yield
    finally:
        reference_task.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await reference_task
        except Exception as exc:  # noqa: BLE001 - 订阅任务异常不阻断停机
            logger.warning("reference invalidation loop exited with error: %s", type(exc).__name__)
        flush_task.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await flush_task
        except Exception as exc:  # noqa: BLE001 - 后台任务异常不阻断停机
            logger.warning("search log flush loop exited with error: %s", type(exc).__name__)
        try:
            await search_service.flush_search_log_buffer()
        except Exception as exc:  # noqa: BLE001 - 停机收尾不阻断退出
            logger.warning("flush search log buffer on shutdown failed: %s", type(exc).__name__)


app = FastAPI(
    title="需求雷达 Demand Radar", version="0.1.0", docs_url="/api/docs", lifespan=_lifespan
)
app.include_router(public_router.router, prefix="/api")
app.include_router(auth_router.router, prefix="/api")
app.include_router(favorites_router.router, prefix="/api")
app.include_router(feedback_router.router, prefix="/api")
app.include_router(watch_router.router, prefix="/api")
app.include_router(watch_router.admin_router, prefix="/api")
app.include_router(live_probe_router.router, prefix="/api")
app.include_router(on_demand_router.router, prefix="/api")
app.include_router(opportunity_router.router, prefix="/api")
app.include_router(opportunity_export_router.router, prefix="/api")
app.include_router(opportunity_export_router.share_router, prefix="/api")
app.include_router(opportunity_export_router.config_router, prefix="/api")
app.include_router(shared_opportunity_router.router, prefix="/api")
app.include_router(admin_evidence_tags_router.router, prefix="/api")
app.include_router(admin_feedback_router.router, prefix="/api")
app.include_router(admin_clusters_router.router, prefix="/api")
app.include_router(admin_vocab_router.themes_router, prefix="/api")
app.include_router(admin_vocab_router.intent_router, prefix="/api")
app.include_router(admin_tasks_router.router, prefix="/api")
app.include_router(admin_catalog_router.router, prefix="/api")
app.include_router(admin_logs_router.router, prefix="/api")


def _is_admin_path(path: str) -> bool:
    """判断请求路径是否属于后台前缀（/api/admin 或 /api/admin/...）。"""
    return path == "/api/admin" or path.startswith("/api/admin/")


@app.middleware("http")
async def guard_admin_routes(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """后台统一角色校验：/api/admin/* 必须带有效管理员登录态，否则 401/403 并写审计日志。

    角色与启用状态以数据库为准（每个后台请求查一次用户），不采信令牌里的角色声明，
    也不在任何后台业务函数里重复校验（design §8）。游客 401；非管理员/停用 403。
    """
    if not _is_admin_path(request.url.path):
        return await call_next(request)
    trace_id = get_trace_id(request)
    cfg = get_auth_config()
    settings = get_settings()
    access_token = request.cookies.get(cfg.access_cookie_name)
    claims = None
    if access_token:
        try:
            claims = decode_access_token(access_token, secret=settings.jwt_secret)
        except TokenInvalidError:
            claims = None
    if claims is None:
        write_audit_event(
            "admin_access_denied",
            result="denied",
            reason="unauthenticated",
            method=request.method,
            path=request.url.path,
            trace_id=trace_id,
            config=cfg,
        )
        return error_response(request, 401, "unauthorized", "请先登录")
    user: AppUser | None
    try:
        async with get_session_factory()() as session:
            user = await session.get(AppUser, claims.user_id)
    except Exception as exc:  # noqa: BLE001 - 数据库故障不返回裸 500；写审计后按服务不可用处理
        logger.warning(
            "admin guard user lookup failed trace_id=%s err=%s", trace_id, type(exc).__name__
        )
        write_audit_event(
            "admin_access_denied",
            result="error",
            user_id=claims.user_id,
            role=None,
            reason="guard_unavailable",
            method=request.method,
            path=request.url.path,
            trace_id=trace_id,
            config=cfg,
        )
        return error_response(request, 503, "service_unavailable", "服务暂时不可用，请稍后重试")
    if user is None:
        write_audit_event(
            "admin_access_denied",
            result="denied",
            user_id=claims.user_id,
            role=None,
            reason="user_missing",
            method=request.method,
            path=request.url.path,
            trace_id=trace_id,
            config=cfg,
        )
        return error_response(request, 401, "unauthorized", "请先登录")
    if not user.is_active or user.role != "admin":
        write_audit_event(
            "admin_access_denied",
            result="denied",
            user_id=claims.user_id,
            role=user.role,
            reason="account_disabled" if not user.is_active else "not_admin",
            method=request.method,
            path=request.url.path,
            trace_id=trace_id,
            config=cfg,
        )
        return error_response(request, 403, "forbidden", "当前用户不能访问此处")
    request.state.admin_user_id = int(user.id)
    return await call_next(request)


@app.middleware("http")
async def attach_trace_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """为每个请求生成或透传 X-Trace-Id，写入 request.state 供错误体使用。"""
    trace_id = request.headers.get("X-Trace-Id") or uuid4().hex
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Trace-Id"] = trace_id
    # 认证接口响应一律禁止缓存（含 /api/auth/me 与错误体），避免共享缓存保存登录态/用户信息
    path = request.url.path
    if (
        path == "/api/auth"
        or path.startswith("/api/auth/")
        or path == "/api/favorites"
        or path.startswith("/api/favorites/")
        or path == "/api/feedback"
        or path.startswith("/api/feedback/")
        or path == "/api/watch-keywords"
        or path.startswith("/api/watch-keywords/")
        or path == "/api/live-probe"
        or path == "/api/on-demand-jobs"
        or path.startswith("/api/on-demand-jobs/")
        or path.startswith("/api/shares/")
        or path.startswith("/api/shared/opportunities/")
        or path.startswith("/api/export/")
        or (
            path.startswith("/api/opportunities/")
            and (path.endswith("/exports") or path.endswith("/shares"))
        )
        or path == "/api/admin"
        or path.startswith("/api/admin/")
    ):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(AuthError)
async def auth_error_handler(request: Request, exc: AuthError) -> JSONResponse:
    """鉴权业务异常统一成 {code, message, trace_id}（依赖注入抛出的 401/403 也走这里）。"""
    return error_response(
        request, exc.status_code, exc.code, exc.message, headers=exc.headers or None
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, _exc: RequestValidationError) -> JSONResponse:
    """参数校验失败：422 统一错误体，不暴露内部 schema 细节。"""
    return error_response(request, 422, "invalid_request", "请求参数不合法")


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """HTTP 异常统一错误体；保留 404/405/422 等状态码与可读中文提示。"""
    if exc.status_code == 404:
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail else ""
        message = detail if detail and detail != "Not Found" else "接口不存在"
        code, message = "not_found", message
    elif exc.status_code == 405:
        code, message = "method_not_allowed", "请求方法不允许"
    elif exc.status_code == 422:
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail else "请求参数不合法"
        code, message = "invalid_request", detail
    else:
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail else "请求失败"
        code, message = "http_error", detail
    return error_response(request, exc.status_code, code, message, headers=exc.headers or None)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """未预期异常：记录类型与 trace_id，返回通用 500，不暴露堆栈/SQL/连接串。"""
    logger.error("unhandled error trace_id=%s type=%s", get_trace_id(request), type(exc).__name__)
    return error_response(request, 500, "internal_error", "服务暂时不可用，请稍后重试")


@app.get("/livez")
async def livez() -> dict[str, str]:
    """进程存活。容器 healthcheck 用它，避免数据库抖动导致 api 被反复重启。"""
    return {"status": "ok"}


@app.get("/healthz")
async def healthz() -> JSONResponse:
    """依赖探活。任一依赖不可用返回 503，并逐项说明状态。"""
    detail, all_ok = await health.collect_health()
    payload = {"status": "ok" if all_ok else "degraded", **detail}
    return JSONResponse(status_code=200 if all_ok else 503, content=payload)


def _bootstrap() -> None:
    """启动前校验配置；缺键直接退出并点名（GWT-2）。"""
    settings = get_settings()
    get_cluster_angles_config()
    get_auth_config()
    get_feedback_config()
    get_vocab_admin_config()
    get_tasks_config()
    get_daily_config()
    get_catalog_config()
    get_demand_probe_config()
    get_watch_config()
    get_live_probe_config()
    get_on_demand_config()
    get_opportunity_config()
    get_export_config()
    install_access_log_redaction()
    get_evidence_tags_config()
    get_search_config()
    get_conclusion_templates()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    logger.info("config ok, env=%s", settings.app_env)


_bootstrap()
