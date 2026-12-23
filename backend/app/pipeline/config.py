"""证据管线的静态配置：从项目 `config/evidence.yaml` 读取（改后重启生效）。

文件定位见 `app.paths.find_config_file`：仓库根 `config/`（宿主机）或 `/config`（容器内只读挂载）。
配置缺文件 / 缺字段直接抛错，不静默用空值（与 `.env` 必需键同一原则）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.paths import find_config_file


class EvidenceConfig(BaseModel):
    """证据清洗与嵌入参数（`config/evidence.yaml` 的强类型视图）。"""

    body_max_chars: int = Field(gt=0, le=5000)
    summary_max_chars: int = Field(ge=10, le=200)
    embed_max_chars: int = Field(gt=0, le=5000)
    embed_max_retries: int = Field(ge=0, le=10)
    embed_backoff_base_seconds: float = Field(ge=0)
    embed_backoff_max_seconds: float = Field(gt=0)


def load_evidence_config(path: Path | None = None) -> EvidenceConfig:
    """读取并校验 `evidence.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 规则定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("evidence.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return EvidenceConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_evidence_config() -> EvidenceConfig:
    """进程级缓存读取证据管线配置。"""
    return load_evidence_config()
