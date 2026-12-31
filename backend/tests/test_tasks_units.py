"""DR-045 任务监控/补跑/更新日志纯函数与配置单元测试。"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.services.backfill import BackfillInputError, parse_backfill_date
from app.services.notifications import dispatch_task_alert
from app.services.task_monitor import compute_fail_streak, duration_ms, truncate_error
from app.services.update_log import UpdateLogInputError, parse_log_date
from app.tasks_config import TasksConfig, get_tasks_config


def test_tasks_config_defaults_and_validation() -> None:
    """配置默认值来自 config/tasks.yaml；重复 key/非法 rerun/区间错误拒绝。"""
    cfg = get_tasks_config()
    assert cfg.alert_fail_streak == 3
    assert cfg.recent_runs_limit == 20
    assert cfg.update_log_history_limit == 30
    assert cfg.update_log_max_limit == 100
    assert cfg.backfill_stale_minutes == 60
    keys = [task.key for task in cfg.monitor_tasks]
    assert "appstore_collect" in keys
    appstore = cfg.task_by_key("appstore_collect")
    assert appstore is not None and appstore.rerun_enabled is True
    assert appstore.source == "appstore_review"
    assert cfg.task_by_key("missing") is None

    raw = cfg.model_dump()
    raw["monitor_tasks"] = [raw["monitor_tasks"][0], raw["monitor_tasks"][0]]
    with pytest.raises(ValidationError):
        TasksConfig.model_validate(raw)
    raw = cfg.model_dump()
    raw["monitor_tasks"] = [
        {
            "key": "bad_rerun",
            "source": "embedding",
            "task_name": "embed_pending",
            "label": "bad",
            "kind": "collector",
            "rerun_enabled": True,
        }
    ]
    with pytest.raises(ValidationError):
        TasksConfig.model_validate(raw)
    raw = cfg.model_dump()
    raw["update_log_history_limit"] = 200
    raw["update_log_max_limit"] = 100
    with pytest.raises(ValidationError):
        TasksConfig.model_validate(raw)


def test_parse_backfill_date_and_log_date() -> None:
    """日期严格 YYYY-MM-DD，拒绝未来日期与非法格式。"""
    today = date(2026, 12, 31)
    assert parse_backfill_date("2026-12-20", today=today) == date(2026, 12, 20)
    assert parse_backfill_date("2026-12-31", today=today) == today
    for bad in ("2026-12-32", "2026/12/20", "20261220", "2027-01-01", "", "2026-1-1"):
        with pytest.raises(BackfillInputError):
            parse_backfill_date(bad, today=today)

    assert parse_log_date(None, today=today) == today
    assert parse_log_date("2026-12-30", today=today) == date(2026, 12, 30)
    for bad in ("2026-13-01", "2027-01-01", "x"):
        with pytest.raises(UpdateLogInputError):
            parse_log_date(bad, today=today)


def test_fail_streak_duration_and_error_truncation() -> None:
    """连续失败口径：failed/degraded 计数，partial/running 中性，success 清零。"""
    assert compute_fail_streak([]) == 0
    assert compute_fail_streak(["failed", "failed", "failed"]) == 3
    assert compute_fail_streak(["degraded", "failed", "success", "failed"]) == 2
    assert compute_fail_streak(["failed", "partial", "degraded"]) == 2
    assert compute_fail_streak(["running", "failed", "running"]) == 1
    started = datetime(2026, 12, 31, 3, 0, tzinfo=UTC)
    assert duration_ms(started, started + timedelta(seconds=2, milliseconds=500)) == 2500
    assert duration_ms(started, None) is None
    assert duration_ms(started, started - timedelta(seconds=1)) == 0
    assert truncate_error(None) is None
    assert truncate_error("") is None
    assert truncate_error("x" * 600) == "x" * 500


def test_dispatch_task_alert_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    """通知接口预留：当前只写结构化 warning 日志。"""
    with caplog.at_level(logging.WARNING, logger="demand_radar.notifications"):
        dispatch_task_alert(
            source="appstore_review",
            task_name="collect_appstore_reviews",
            fail_streak=3,
            last_run_id=42,
        )
    assert "task_source_alert source=appstore_review" in caplog.text
    assert "fail_streak=3" in caplog.text
    assert "last_run_id=42" in caplog.text


def test_bootstrap_loads_tasks_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 启动前会加载校验 config/tasks.yaml。"""
    from app import main as main_module

    calls: list[str] = []
    monkeypatch.setattr(main_module, "get_tasks_config", lambda: calls.append("tasks"))
    main_module._bootstrap()
    assert calls == ["tasks"]
