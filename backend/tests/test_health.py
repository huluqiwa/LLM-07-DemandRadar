"""探活接口测试（对应 DR-001 GWT-1）。

业务结果正确性是这里的重点：三项依赖全好 → 200 且三项 ok；
任一坏 → 503 且只有坏的那项显示 error，好人不能被连坐。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import health
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个用例都从三项全 ok 起步，避免相互污染。"""

    async def ok() -> str:
        return "ok"

    for name in list(health.PROBES):
        monkeypatch.setitem(health.PROBES, name, ok)


def test_livez_always_ok() -> None:
    """存活探针不依赖任何外部服务。"""
    resp = client.get("/livez")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_healthz_all_ok_returns_200() -> None:
    """三项依赖都通时返回 200，字段齐全。"""
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] == body["redis"] == body["embedding"] == "ok"


def test_healthz_single_failure_returns_503_and_isolates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """嵌入服务挂掉时：整体 503，只有 embedding 显示 error，db/redis 仍 ok。"""

    async def boom() -> str:
        raise RuntimeError("embedding down")

    monkeypatch.setitem(health.PROBES, "embedding", boom)
    resp = client.get("/healthz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["embedding"] == "error"
    assert body["db"] == "ok"
    assert body["redis"] == "ok"
