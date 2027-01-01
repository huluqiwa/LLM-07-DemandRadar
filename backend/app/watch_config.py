"""DR-049 监控词配置：`config/watch.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.demand_probe_config import get_demand_probe_config
from app.paths import find_config_file


class WatchConfig(BaseModel):
    """监控词完整配置。"""

    enabled: bool = True
    max_keywords_per_user: int = Field(default=5, ge=1, le=20)
    keyword_min_chars: int = Field(default=2, ge=1, le=10)
    keyword_max_chars: int = Field(default=30, ge=5, le=50)
    max_active_keywords: int = Field(default=500, ge=1, le=10_000)
    daily_max_per_user: int = Field(default=10, ge=1, le=100)
    request_interval_seconds: float = Field(default=0.3, ge=0, le=10)
    request_timeout_seconds: float = Field(default=5, gt=0, le=60)
    max_retries: int = Field(default=1, ge=0, le=5)
    max_results_per_source: int = Field(default=10, ge=1, le=20)
    sources: list[str] = Field(min_length=1, max_length=4)
    blocklist_patterns: list[str] = Field(default_factory=list, max_length=100)
    pii_patterns: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _validate(self) -> WatchConfig:
        if self.keyword_min_chars >= self.keyword_max_chars:
            raise ValueError("keyword_min_chars 必须小于 keyword_max_chars")
        known_sources = set(get_demand_probe_config().sources)
        missing = [source for source in self.sources if source not in known_sources]
        if missing:
            raise ValueError(f"watch.sources 引用了未知来源: {', '.join(missing)}")
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("watch.sources 不能重复")
        for label, patterns in (
            ("blocklist_patterns", self.blocklist_patterns),
            ("pii_patterns", self.pii_patterns),
        ):
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise ValueError(f"非法 watch {label} 正则: {pattern}") from exc
        return self


def load_watch_config(path: Path | None = None) -> WatchConfig:
    """读取并校验 `watch.yaml`。"""
    cfg_path = path or find_config_file("watch.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return WatchConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_watch_config() -> WatchConfig:
    """进程级缓存读取监控词配置（改文件后重启生效）。"""
    return load_watch_config()
