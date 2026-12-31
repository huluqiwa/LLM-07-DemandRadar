"""簇生成（DR-022）的静态配置：从项目 `config/cluster.yaml` 读取（改后重启生效）。

文件定位见 `app.paths.find_config_file`：仓库根 `config/`（宿主机）或 `/config`（容器内只读挂载）。
配置缺文件 / 缺字段直接抛错，不静默用空值（与 `.env` 必需键同一原则）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.paths import find_config_file


class ClusterConfig(BaseModel):
    """归簇与一句话定义候选的参数（`config/cluster.yaml` 的强类型视图）。"""

    similarity_threshold: float = Field(ge=0.0, le=1.0)
    one_liner_min_evidence: int = Field(ge=1, le=10000)
    one_liner_min_products: int = Field(ge=1, le=10000)
    one_liner_max_evidence: int = Field(ge=1, le=8)
    one_liner_max_input_chars: int = Field(ge=1, le=10000)
    one_liner_max_chars: int = Field(ge=1, le=500)
    llm_max_retries: int = Field(ge=0, le=5)
    llm_http_max_retries: int = Field(ge=0, le=10)
    llm_http_backoff_base_seconds: float = Field(ge=0.0, le=60.0)
    llm_http_backoff_max_seconds: float = Field(gt=0.0, le=300.0)
    llm_trace_path: str = Field(min_length=1)
    publish_min_evidence: int = Field(ge=1, le=10000)
    publish_min_products: int = Field(ge=1, le=10000)
    publish_batch_max: int = Field(ge=1, le=1000)
    counter_evidence_max_chars: int = Field(ge=1, le=2000)
    # DR-043 后台审核工作台：列表分页、字段编辑上限
    admin_list_default_page_size: int = Field(default=20, ge=1, le=200)
    admin_list_max_page_size: int = Field(default=100, ge=1, le=500)
    admin_title_max_chars: int = Field(default=80, ge=1, le=200)
    admin_one_liner_max_chars: int = Field(default=60, ge=1, le=500)
    admin_tags_max_items: int = Field(default=10, ge=1, le=50)
    admin_tag_max_chars: int = Field(default=30, ge=1, le=100)


def load_cluster_config(path: Path | None = None) -> ClusterConfig:
    """读取并校验 `cluster.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 规则定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("cluster.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return ClusterConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_cluster_config() -> ClusterConfig:
    """进程级缓存读取簇生成配置。"""
    return load_cluster_config()
