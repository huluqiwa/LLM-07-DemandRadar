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
from app.cluster_angles import get_cluster_angles_config
from app.config import get_settings
from app.routers import public as public_router
from app.search_config import get_search_config
from app.search_templates import get_conclusion_templates
from app.services import public_search as search_service

logger = logging.getLogger("demand_radar")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """启动搜索日志定时落库任务；停机时取消任务并把缓冲里剩余的日志写完（尽力而为）。"""
    flush_task = asyncio.create_task(search_service.search_log_flush_loop())
    try:
        yield
    finally:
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


@app.middleware("http")
async def attach_trace_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """为每个请求生成或透传 X-Trace-Id，写入 request.state 供错误体使用。"""
    trace_id = request.headers.get("X-Trace-Id") or uuid4().hex
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Trace-Id"] = trace_id
    return response


def _trace_id(request: Request) -> str:
    """取请求级 trace_id；中间件未覆盖时兜底生成。"""
    return str(getattr(request.state, "trace_id", uuid4().hex))


def _error_response(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    """统一错误响应体：{code, message, trace_id} + 响应头 X-Trace-Id。"""
    trace_id = _trace_id(request)
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "trace_id": trace_id},
        headers={"X-Trace-Id": trace_id},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, _exc: RequestValidationError) -> JSONResponse:
    """参数校验失败：422 统一错误体，不暴露内部 schema 细节。"""
    return _error_response(request, 422, "invalid_request", "请求参数不合法")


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
    return _error_response(request, exc.status_code, code, message)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """未预期异常：记录类型与 trace_id，返回通用 500，不暴露堆栈/SQL/连接串。"""
    logger.error("unhandled error trace_id=%s type=%s", _trace_id(request), type(exc).__name__)
    return _error_response(request, 500, "internal_error", "服务暂时不可用，请稍后重试")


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
    get_search_config()
    get_conclusion_templates()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    logger.info("config ok, env=%s", settings.app_env)


_bootstrap()
