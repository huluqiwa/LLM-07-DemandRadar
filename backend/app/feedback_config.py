"""收藏与反馈的静态配置：读取 `config/feedback.yaml` 并做取值校验。

缺文件、缺字段或取值越界直接抛错，不带病启动（与 auth_config / search_config 同风格）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class FeedbackConfig(BaseModel):
    """`config/feedback.yaml` 的强类型视图。"""

    feedback_min_chars: int = Field(ge=1, le=500)
    feedback_max_chars: int = Field(ge=1, le=2000)
    idempotency_key_min: int = Field(ge=1, le=128)
    idempotency_key_max: int = Field(ge=1, le=256)
    admin_list_default_limit: int = Field(ge=1, le=100)
    admin_list_max_limit: int = Field(ge=1, le=500)

    @model_validator(mode="after")
    def _validate_pairs(self) -> FeedbackConfig:
        """跨字段约束：最小长度不得大于最大长度，分页默认值不得大于上限。"""
        if self.feedback_min_chars > self.feedback_max_chars:
            raise ValueError("feedback_min_chars 不能大于 feedback_max_chars")
        if self.idempotency_key_min > self.idempotency_key_max:
            raise ValueError("idempotency_key_min 不能大于 idempotency_key_max")
        if self.admin_list_default_limit > self.admin_list_max_limit:
            raise ValueError("admin_list_default_limit 不能大于 admin_list_max_limit")
        return self


def load_feedback_config(path: Path | None = None) -> FeedbackConfig:
    """读取并校验 `feedback.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 文件或取值不合法。
    """
    cfg_path = path or find_config_file("feedback.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return FeedbackConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_feedback_config() -> FeedbackConfig:
    """进程级缓存读取收藏/反馈配置（改文件后重启生效）。"""
    return load_feedback_config()
