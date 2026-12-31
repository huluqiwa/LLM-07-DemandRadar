"""统一错误响应体与请求级 trace_id 的小工具（供路由、中间件、异常处理器共用）。"""

from __future__ import annotations

from collections.abc import Mapping
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse


def get_trace_id(request: Request) -> str:
    """取请求级 trace_id；中间件未覆盖时兜底生成并写入 request.state。"""
    trace_id = getattr(request.state, "trace_id", None)
    if not trace_id:
        trace_id = uuid4().hex
        request.state.trace_id = trace_id
    return str(trace_id)


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    *,
    headers: Mapping[str, str] | None = None,
    extra: Mapping[str, object] | None = None,
) -> JSONResponse:
    """统一错误响应体：{code, message, trace_id} + 响应头 X-Trace-Id（可附加 Retry-After 等）。

    参数:
        request: 当前请求（读取/生成 trace_id）。
        status_code: HTTP 状态码。
        code: 机器可读错误码。
        message: 面向用户的中文提示（不得含内部细节/敏感信息）。
        headers: 额外响应头（如 Retry-After）。
    """
    trace_id = get_trace_id(request)
    response_headers = {"X-Trace-Id": trace_id}
    if headers:
        response_headers.update(headers)
    content: dict[str, object] = {"code": code, "message": message, "trace_id": trace_id}
    if extra:
        content.update(extra)
    return JSONResponse(
        status_code=status_code,
        content=content,
        headers=response_headers,
    )
