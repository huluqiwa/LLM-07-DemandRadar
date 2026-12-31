"""DR-044 后台词表配置：读取 `config/vocab_admin.yaml` 并校验取值（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class VocabAdminConfig(BaseModel):
    """`config/vocab_admin.yaml` 的强类型视图。"""

    dryrun_evidence_limit: int = Field(ge=1, le=10000)
    dryrun_query_limit: int = Field(ge=1, le=10000)
    dryrun_sample_limit: int = Field(ge=0, le=200)
    dryrun_timeout_seconds: float = Field(gt=0.0, le=30.0)
    dryrun_theme_total_keywords_max: int = Field(ge=1, le=20000)
    dryrun_theme_total_regex_max: int = Field(ge=0, le=2000)
    dryrun_intent_terms_max: int = Field(ge=1, le=5000)
    theme_code_pattern: str = Field(min_length=1, max_length=200)
    theme_keywords_max: int = Field(ge=1, le=2000)
    theme_keyword_max_chars: int = Field(ge=1, le=200)
    theme_regex_max: int = Field(ge=0, le=200)
    theme_regex_max_chars: int = Field(ge=1, le=1000)
    theme_name_max_chars: int = Field(ge=1, le=100)
    theme_parent_max_depth: int = Field(ge=1, le=20)
    theme_priority_min: int = Field(ge=0, le=10000)
    theme_priority_max: int = Field(ge=0, le=10000)
    intent_term_max_chars: int = Field(ge=1, le=100)
    intent_weight_min: float = Field(gt=0.0, le=1.0)
    intent_weight_max: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_ranges(self) -> VocabAdminConfig:
        if self.theme_priority_min > self.theme_priority_max:
            raise ValueError("theme_priority_min 不能大于 theme_priority_max")
        if self.intent_weight_min > self.intent_weight_max:
            raise ValueError("intent_weight_min 不能大于 intent_weight_max")
        try:
            re.compile(self.theme_code_pattern)
        except re.error as exc:
            raise ValueError("theme_code_pattern 不是合法正则") from exc
        return self


def load_vocab_admin_config(path: Path | None = None) -> VocabAdminConfig:
    """读取并校验 `vocab_admin.yaml`。"""
    cfg_path = path or find_config_file("vocab_admin.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return VocabAdminConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_vocab_admin_config() -> VocabAdminConfig:
    """进程级缓存读取后台词表配置（改文件后重启生效）。"""
    return load_vocab_admin_config()
