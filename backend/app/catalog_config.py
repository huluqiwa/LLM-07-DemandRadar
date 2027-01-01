"""DR-047 采集目录配置：读取 `config/catalog.yaml` 并校验（缺失/非法不启动）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class CatalogConfig(BaseModel):
    """`config/catalog.yaml` 的强类型视图。"""

    search_limit: int = Field(ge=1, le=50)
    query_max_chars: int = Field(ge=1, le=100)
    search_cache_ttl_seconds: int = Field(ge=0, le=3600)
    probe_concurrency: int = Field(ge=1, le=10)
    probe_timeout_seconds: int = Field(default=8, ge=1, le=120)
    search_timeout_seconds: int = Field(default=20, ge=1, le=300)
    probe_cache_ttl_seconds: int = Field(ge=0, le=3600)
    sample_window_days: int = Field(ge=1, le=365)
    sparse_threshold: int = Field(ge=1, le=1000)
    backfill_stale_minutes: int = Field(ge=1, le=1440)
    list_page_size: int = Field(ge=1, le=200)
    list_max_page_size: int = Field(ge=1, le=500)
    alias_max_count: int = Field(ge=1, le=50)
    alias_max_chars: int = Field(ge=1, le=100)
    note_max_chars: int = Field(ge=1, le=2000)

    @model_validator(mode="after")
    def _validate(self) -> CatalogConfig:
        if self.list_page_size > self.list_max_page_size:
            raise ValueError("list_page_size 不能大于 list_max_page_size")
        return self


def load_catalog_config(path: Path | None = None) -> CatalogConfig:
    """读取并校验 `catalog.yaml`。"""
    cfg_path = path or find_config_file("catalog.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return CatalogConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_catalog_config() -> CatalogConfig:
    """进程级缓存读取采集目录配置（改文件后重启生效）。"""
    return load_catalog_config()
