"""DR-050 实时联想配置：`config/live_probe.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.demand_probe_config import get_demand_probe_config
from app.paths import find_config_file


class LiveProbeConfig(BaseModel):
    """实时联想完整配置。"""

    enabled: bool = True
    query_min_chars: int = Field(default=2, ge=1, le=10)
    query_max_chars: int = Field(default=30, ge=5, le=50)
    max_results_per_source: int = Field(default=5, ge=1, le=10)
    total_timeout_seconds: float = Field(default=3, gt=0, le=15)
    per_source_timeout_seconds: float = Field(default=3, gt=0, le=15)
    max_retries: int = Field(default=0, ge=0, le=3)
    cache_ttl_seconds: int = Field(default=600, ge=0, le=3600)
    rate_limit_per_minute: int = Field(default=10, ge=1, le=120)
    rate_limit_per_hour: int = Field(default=30, ge=1, le=1000)
    circuit_breaker_seconds: int = Field(default=300, ge=0, le=3600)
    sources: list[str] = Field(min_length=1, max_length=4)
    blocklist_patterns: list[str] = Field(default_factory=list, max_length=100)
    pii_patterns: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _validate(self) -> LiveProbeConfig:
        if self.query_min_chars >= self.query_max_chars:
            raise ValueError("query_min_chars 必须小于 query_max_chars")
        known = set(get_demand_probe_config().sources)
        missing = [source for source in self.sources if source not in known]
        if missing:
            raise ValueError(f"live_probe.sources 引用了未知来源: {', '.join(missing)}")
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("live_probe.sources 不能重复")
        if self.total_timeout_seconds < self.per_source_timeout_seconds:
            raise ValueError("total_timeout_seconds 不能小于 per_source_timeout_seconds")
        for label, patterns in (
            ("blocklist_patterns", self.blocklist_patterns),
            ("pii_patterns", self.pii_patterns),
        ):
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise ValueError(f"非法 live_probe {label} 正则: {pattern}") from exc
        return self


def load_live_probe_config(path: Path | None = None) -> LiveProbeConfig:
    """读取并校验 `live_probe.yaml`。"""
    cfg_path = path or find_config_file("live_probe.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return LiveProbeConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_live_probe_config() -> LiveProbeConfig:
    """进程级缓存读取实时联想配置（改文件后重启生效）。"""
    return load_live_probe_config()
