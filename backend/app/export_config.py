"""DR-054 证据包导出/分享配置：`config/export.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

_PREFIX_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


class ExportConfig(BaseModel):
    """导出/分享完整配置。"""

    enabled: bool = True
    share_ttl_days: int = Field(default=30, ge=1, le=365)
    share_min_ttl_days: int = Field(default=1, ge=1, le=365)
    share_max_ttl_days: int = Field(default=90, ge=1, le=365)
    share_option_days: list[int] = Field(
        default_factory=lambda: [7, 30, 90], min_length=1, max_length=10
    )
    share_max_per_cluster: int = Field(default=20, ge=1, le=200)
    token_bytes: int = Field(default=32, ge=16, le=64)
    filename_prefix: str = Field(default="demand-radar", min_length=1, max_length=40)

    @model_validator(mode="after")
    def _validate(self) -> ExportConfig:
        if not (self.share_min_ttl_days <= self.share_ttl_days <= self.share_max_ttl_days):
            raise ValueError("export.share_ttl_days 必须在 min/max 之间")
        if len(set(self.share_option_days)) != len(self.share_option_days):
            raise ValueError("export.share_option_days 不能重复")
        if any(
            day < self.share_min_ttl_days or day > self.share_max_ttl_days
            for day in self.share_option_days
        ):
            raise ValueError("export.share_option_days 必须在 min/max 之间")
        if not _PREFIX_RE.match(self.filename_prefix):
            raise ValueError("export.filename_prefix 只允许字母数字 . _ -")
        return self


def load_export_config(path: Path | None = None) -> ExportConfig:
    """读取并校验 `export.yaml`。"""
    cfg_path = path or find_config_file("export.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return ExportConfig.model_validate(raw or {})


@lru_cache(maxsize=1)
def get_export_config() -> ExportConfig:
    """进程级缓存读取导出/分享配置（改文件后重启生效）。"""
    return load_export_config()
