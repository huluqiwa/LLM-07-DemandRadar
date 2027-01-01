"""DR-048 需求探针配置：`config/demand_probe.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

SourceMode = Literal["baidu_jsonp", "json_360", "sogou_jsonp", "json_bilibili"]


class DemandSourceConfig(BaseModel):
    """一个公开联想源。"""

    label: str = Field(min_length=1, max_length=20)
    enabled: bool = True
    mode: SourceMode
    encoding: str = Field(default="utf-8", min_length=1, max_length=20)
    endpoint: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> DemandSourceConfig:
        if "{seed}" not in self.endpoint:
            raise ValueError("demand_probe.sources.endpoint 必须包含 {seed}")
        try:
            "x".encode(self.encoding)
        except LookupError as exc:
            raise ValueError(f"未知 encoding: {self.encoding}") from exc
        return self


class DemandProbeConfig(BaseModel):
    """需求探针完整配置。"""

    enabled: bool = True
    task_source: str = Field(default="demand_probe", min_length=1, max_length=50)
    templates: list[str] = Field(min_length=1, max_length=20)
    strip_prefixes: list[str] = Field(default_factory=list, max_length=50)
    sources: dict[str, DemandSourceConfig] = Field(min_length=1, max_length=4)
    max_results_per_source: int = Field(ge=1, le=20)
    request_timeout_seconds: float = Field(gt=0, le=60)
    max_retries: int = Field(ge=0, le=5)
    backoff_base_seconds: float = Field(ge=0, le=10)
    backoff_max_seconds: float = Field(gt=0, le=60)
    request_interval_seconds: float = Field(ge=0, le=10)
    window_days: int = Field(ge=1, le=90)
    min_term_chars: int = Field(ge=1, le=20)
    max_term_chars: int = Field(ge=5, le=120)
    max_raw_chars: int = Field(default=200, ge=20, le=1000)
    max_examples: int = Field(ge=1, le=20)
    related_match_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    blocklist_patterns: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _validate(self) -> DemandProbeConfig:
        if self.min_term_chars >= self.max_term_chars:
            raise ValueError("min_term_chars 必须小于 max_term_chars")
        cleaned = [template.strip() for template in self.templates if template.strip()]
        if len(cleaned) != len(self.templates):
            raise ValueError("templates 不能包含空字符串")
        self.templates = cleaned
        prefixes = [prefix.strip() for prefix in self.strip_prefixes if prefix.strip()]
        if len(prefixes) != len(self.strip_prefixes):
            raise ValueError("strip_prefixes 不能包含空字符串")
        self.strip_prefixes = prefixes
        for pattern in self.blocklist_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"非法 blocklist 正则: {pattern}") from exc
        return self


def load_demand_probe_config(path: Path | None = None) -> DemandProbeConfig:
    """读取并校验 `demand_probe.yaml`。"""
    cfg_path = path or find_config_file("demand_probe.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return DemandProbeConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_demand_probe_config() -> DemandProbeConfig:
    """进程级缓存读取需求探针配置（改文件后重启生效）。"""
    return load_demand_probe_config()
