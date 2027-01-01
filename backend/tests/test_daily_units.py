"""DR-046 每日调度配置/解析/步骤拼接纯函数单元测试。"""

from __future__ import annotations

import json
from argparse import Namespace
from datetime import date

import pytest

from app import cli
from app.collector.config import SuggestSettings
from app.collector.suggest import parse_suggest_response
from app.daily_config import EXPECTED_STEPS, DailyConfig, get_daily_config
from app.models.tasks import TaskRun
from app.services.daily_pipeline import DailyRunSummary, _final_status, _merged_steps
from app.services.task_monitor import daily_run_error


def test_daily_config_defaults_and_validation() -> None:
    """配置默认八步；非法时间/步骤顺序拒绝。"""
    cfg = get_daily_config()
    assert cfg.enabled is True
    assert cfg.run_time == "03:00"
    assert tuple(cfg.steps) == EXPECTED_STEPS
    raw = cfg.model_dump()
    raw["run_time"] = "3:00"
    try:
        DailyConfig.model_validate(raw)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("非法 run_time 应被拒绝")
    raw = cfg.model_dump()
    raw["steps"] = list(reversed(cfg.steps))
    try:
        DailyConfig.model_validate(raw)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("步骤顺序错误应被拒绝")


def test_suggest_response_parser() -> None:
    """联想接口兼容 g[].q 与 s[]，去重并截断。"""
    assert parse_suggest_response(
        {"g": [{"q": "记账 广告"}, {"q": "记账 广告"}, {"q": "记账 会员"}]}, limit=10
    ) == ["记账 广告", "记账 会员"]
    assert parse_suggest_response({"s": ["甲", "乙", "甲"]}, limit=1) == ["甲"]
    assert parse_suggest_response(None, limit=10) == []
    assert parse_suggest_response({"g": [{"q": "  "}]}, limit=10) == []


def test_step_merge_and_final_status() -> None:
    """同名步骤替换、顺序保持；failed 优先，partial 次之。"""
    previous = [
        {"name": "refresh_products", "status": "success"},
        {"name": "collect_reviews", "status": "partial"},
    ]
    merged = _merged_steps(previous, {"name": "refresh_products", "status": "failed"})
    assert [step["name"] for step in merged] == ["refresh_products", "collect_reviews"]
    assert merged[0]["status"] == "failed"
    assert _final_status([{"status": "success"}]) == "success"
    assert _final_status([{"status": "success"}, {"status": "degraded"}]) == "partial"
    assert _final_status([{"status": "partial"}, {"status": "failed"}]) == "failed"


def test_daily_run_error_summary() -> None:
    """父 JSON 不整段当错误：成功隐藏，失败只给首个失败步骤。"""
    ok = TaskRun(
        task_name="daily_collect",
        status="success",
        error_message=json.dumps(
            {
                "steps": [{"name": "refresh_products", "status": "success"}],
                "fatal_error": "旧的失败",
            }
        ),
    )
    assert daily_run_error(ok) is None
    failed = TaskRun(
        task_name="daily_collect",
        status="failed",
        error_message=json.dumps(
            {
                "steps": [
                    {"name": "collect_reviews", "status": "success"},
                    {"name": "collect_suggest", "status": "failed", "error": "timeout"},
                ]
            }
        ),
    )
    assert daily_run_error(failed) == "步骤 collect_suggest 失败: timeout"
    fatal = TaskRun(
        task_name="daily_collect",
        status="failed",
        error_message=json.dumps({"fatal_error": "worker_error: boom"}),
    )
    assert daily_run_error(fatal) == "worker_error: boom"


def test_suggest_settings_requires_seed_placeholder() -> None:
    """联想端点必须带 {seed}，否则启动/读取配置时直接失败。"""
    raw = {
        "endpoint": "https://example.invalid/suggest?wd={seed}",
        "timeout_seconds": 5,
        "max_retries": 2,
        "backoff_base_seconds": 0.5,
        "backoff_max_seconds": 5,
        "request_interval_seconds": 0.2,
        "max_seeds": 10,
        "max_results_per_seed": 5,
        "max_consecutive_failures": 3,
        "user_agent": "test",
    }
    assert SuggestSettings.model_validate(raw).max_consecutive_failures == 3
    raw["endpoint"] = "https://example.invalid/suggest?wd=fixed"
    try:
        SuggestSettings.model_validate(raw)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("缺少 {seed} 的端点应被拒绝")


class _FakeSessionCM:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *exc: object) -> bool:
        return False


async def _run_cli_daily(
    monkeypatch: pytest.MonkeyPatch, *, steps: str | None, status: str = "success"
) -> tuple[int, list[str] | None]:
    """用假 session / 假 service 执行 CLI daily run，返回退出码与传入步骤。"""
    captured: dict[str, list[str] | None] = {}

    async def _fake_run(session, target_date, *, only_steps=None, **kwargs):  # noqa: ANN001
        captured["steps"] = only_steps
        return DailyRunSummary(
            parent_id=1,
            business_date=date(2026, 12, 31),
            status=status,
            steps=[],
        )

    monkeypatch.setattr(cli, "get_session_factory", lambda: _FakeSessionCM)
    monkeypatch.setattr(
        "app.services.daily_pipeline.run_daily_manual",
        _fake_run,
    )
    code = await cli._cmd_daily(Namespace(daily_command="run", date="2026-12-31", steps=steps))
    return code, captured.get("steps")


async def test_cli_daily_rejects_unknown_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI --steps 先校验步骤名，未知步骤直接退出码 2，不执行流水线。"""
    monkeypatch.setattr(cli, "get_session_factory", lambda: _FakeSessionCM)
    code = await cli._cmd_daily(
        Namespace(daily_command="run", date="2026-12-31", steps="refresh_products,bogus")
    )
    assert code == 2


async def test_cli_daily_dedupes_steps_and_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI 去重保序；failed 退出码 1，success/running 退出码 0。"""
    code, steps = await _run_cli_daily(
        monkeypatch, steps="refresh_products, collect_reviews,refresh_products"
    )
    assert code == 0
    assert steps == ["refresh_products", "collect_reviews"]
    code, _ = await _run_cli_daily(monkeypatch, steps=None, status="failed")
    assert code == 1
    code, _ = await _run_cli_daily(monkeypatch, steps=None, status="running")
    assert code == 0


async def test_cli_daily_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI status 有父任务返回 0，无父任务返回 1。"""
    monkeypatch.setattr(cli, "get_session_factory", lambda: _FakeSessionCM)

    async def _found(session, target_date):  # noqa: ANN001
        return {"parent_id": 1, "status": "success", "steps": []}

    async def _missing(session, target_date):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.services.daily_pipeline.load_daily_status", _found)
    code = await cli._cmd_daily(Namespace(daily_command="status", date="2026-12-31", steps=None))
    assert code == 0
    monkeypatch.setattr("app.services.daily_pipeline.load_daily_status", _missing)
    code = await cli._cmd_daily(Namespace(daily_command="status", date="2026-12-31", steps=None))
    assert code == 1
