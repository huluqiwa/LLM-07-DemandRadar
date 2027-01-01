"""DR-046 每日调度配置：读取 `config/daily.yaml` 并校验（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

EXPECTED_STEPS = (
    "refresh_products",
    "collect_reviews",
    "collect_suggest",
    "normalize_and_dedup",
    "embed_pending",
    "classify_themes",
    "cluster_and_metrics",
    "write_daily_log",
)

_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class DailyConfig(BaseModel):
    """`config/daily.yaml` 的强类型视图。"""

    enabled: bool = True
    run_time: str = Field(min_length=5, max_length=5)
    scheduler_tick_seconds: int = Field(ge=1, le=3600)
    worker_poll_seconds: int = Field(ge=1, le=3600)
    step_timeout_seconds: int = Field(ge=1, le=86400)
    claim_lease_seconds: int = Field(default=21600, ge=600, le=172800)
    max_daily_runtime_minutes: int = Field(ge=1, le=1440)
    product_refresh_batch_size: int = Field(ge=1, le=200)
    steps: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> DailyConfig:
        if not _TIME_PATTERN.fullmatch(self.run_time):
            raise ValueError("run_time 必须是 HH:MM（00:00–23:59）")
        if tuple(self.steps) != EXPECTED_STEPS:
            raise ValueError("steps 必须是固定八步且顺序为: " + " → ".join(EXPECTED_STEPS))
        if self.claim_lease_seconds <= self.step_timeout_seconds:
            raise ValueError(
                "claim_lease_seconds 必须大于 step_timeout_seconds，避免长步骤执行中租约过期"
            )
        if self.claim_lease_seconds <= (
            self.max_daily_runtime_minutes * 60 + self.step_timeout_seconds
        ):
            raise ValueError(
                "claim_lease_seconds 必须大于 max_daily_runtime_minutes + step_timeout_seconds"
            )
        return self


def load_daily_config(path: Path | None = None) -> DailyConfig:
    """读取并校验 `daily.yaml`。"""
    cfg_path = path or find_config_file("daily.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return DailyConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_daily_config() -> DailyConfig:
    """进程级缓存读取每日调度配置（改文件后重启生效）。"""
    return load_daily_config()
