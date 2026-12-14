"""FastAPI 入口。DR-001 阶段只提供存活与依赖探活两个接口。"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import health
from app.config import get_settings

logger = logging.getLogger("demand_radar")

app = FastAPI(title="需求雷达 Demand Radar", version="0.1.0", docs_url="/api/docs")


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
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    logger.info("config ok, env=%s", settings.app_env)


_bootstrap()
