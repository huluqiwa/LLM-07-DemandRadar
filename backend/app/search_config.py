"""搜索三分支的静态配置：读取 `config/search.yaml` 并做取值校验。

缺文件、缺字段或取值越界直接抛错，不带病启动。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

IntentName = Literal["product", "verify_hypothesis", "explore"]


class SearchConfig(BaseModel):
    """`config/search.yaml` 的强类型视图。"""

    max_query_chars: int = Field(ge=1, le=500)
    min_query_chars: int = Field(ge=1, le=500)

    min_score: float = Field(ge=0.0, le=1.0)
    tie_priority: list[IntentName]

    product_exact: float = Field(ge=0.0, le=1.0)
    product_contains: float = Field(ge=0.0, le=1.0)
    product_unique_prefix: float = Field(ge=0.0, le=1.0)

    category_exact: float = Field(ge=0.0, le=1.0)
    category_contains: float = Field(ge=0.0, le=1.0)

    evaluative_base: float = Field(ge=0.0, le=1.0)
    category_verify_bonus: float = Field(ge=0.0, le=1.0)
    length_signal: float = Field(ge=0.0, le=1.0)
    verify_length_threshold: int = Field(ge=1, le=200)

    window_days: int = Field(ge=1, le=365)

    trgm_threshold: float = Field(ge=0.0, le=1.0)
    top_k: int = Field(ge=1, le=500)
    result_cluster_limit: int = Field(ge=1, le=50)
    explore_cluster_limit: int = Field(ge=1, le=50)
    fallback_cluster_limit: int = Field(ge=1, le=50)
    closest_trgm_floor: float = Field(ge=0.0, le=1.0)
    hard_evidence_limit: int = Field(ge=1, le=20)
    product_option_limit: int = Field(ge=1, le=200)

    embedding_timeout_ms: int = Field(ge=1, le=10000)
    vector_top_evidence: int = Field(ge=1, le=500)

    recent_days: int = Field(ge=1, le=60)
    previous_days: int = Field(ge=1, le=60)
    theme_change_limit: int = Field(ge=1, le=50)

    # 参考表（产品/品类/意图词/主题 + 数据截止日）的进程内缓存秒数；0 表示不缓存
    reference_cache_ttl_seconds: float = Field(ge=0, le=3600)

    # 搜索日志后台批量落库（Hotfix C）：每批最多条数、定时/间隔刷新秒数、进程内缓冲上限、
    # 定时任务每次最多连续写的批数
    search_log_flush_batch: int = Field(ge=1, le=10_000)
    search_log_flush_interval_seconds: float = Field(gt=0, le=60)
    search_log_max_buffer: int = Field(ge=1, le=1_000_000)
    search_log_flush_max_batches_per_tick: int = Field(ge=1, le=100)

    # 游客纠错防刷：两级计数闸（全站总闸始终生效；按客户端闸默认关闭）
    correction_global_limit: int = Field(ge=1, le=100_000)
    correction_global_window_seconds: int = Field(ge=1, le=604_800)
    correction_per_client_enabled: bool
    correction_rate_limit: int = Field(ge=1, le=1000)
    correction_rate_window_seconds: int = Field(ge=1, le=86400)
    correction_trusted_proxy_hops: int = Field(ge=0, le=5)
    correction_content_max_chars: int = Field(ge=50, le=2000)

    @model_validator(mode="after")
    def _validate_query_bounds(self) -> SearchConfig:
        """最小长度不得大于最大长度。"""
        if self.min_query_chars > self.max_query_chars:
            raise ValueError("min_query_chars 不能大于 max_query_chars")
        return self

    @model_validator(mode="after")
    def _validate_tie_priority(self) -> SearchConfig:
        """并列优先级必须恰好包含三种意图且不重复。"""
        expected = {"product", "verify_hypothesis", "explore"}
        if len(self.tie_priority) != 3 or set(self.tie_priority) != expected:
            raise ValueError("tie_priority 必须恰好包含三种意图且不重复")
        return self


def load_search_config(path: Path | None = None) -> SearchConfig:
    """读取并校验 `search.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 文件或取值不合法。
    """
    cfg_path = path or find_config_file("search.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return SearchConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_search_config() -> SearchConfig:
    """进程级缓存读取搜索配置（改文件后重启生效）。"""
    return load_search_config()
