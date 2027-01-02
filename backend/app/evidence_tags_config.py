"""DR-053 结构化需求标签配置：`config/evidence_tags.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file, find_prompt_file

_TAG_TYPES = (
    "jtbd",
    "trigger",
    "workaround",
    "switching_intent",
    "requested_feature",
    "willingness_to_pay",
    "segment",
)


class EvidenceTagsConfig(BaseModel):
    """结构化标签完整配置。"""

    enabled: bool = True
    batch_size: int = Field(default=8, ge=1, le=20)
    max_tags_per_evidence: int = Field(default=5, ge=1, le=10)
    max_value_chars: int = Field(default=120, ge=10, le=120)
    max_quote_chars: int = Field(default=60, ge=10, le=60)
    max_evidence_chars: int = Field(default=60, ge=10, le=60)
    prompt_file: str = Field(default="evidence_tags.md", min_length=1)
    trace_path: str = Field(default="logs/evidence_tags_trace.jsonl", min_length=1)
    tag_types: list[str] = Field(default_factory=lambda: list(_TAG_TYPES))
    rule_patterns: dict[str, list[str]] = Field(default_factory=dict)
    pii_patterns: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _validate(self) -> EvidenceTagsConfig:
        if tuple(self.tag_types) != _TAG_TYPES:
            raise ValueError("evidence_tags.tag_types 必须为固定 7 类且顺序一致")
        for tag_type, patterns in self.rule_patterns.items():
            if tag_type not in _TAG_TYPES:
                raise ValueError(f"evidence_tags.rule_patterns 含未知类型: {tag_type}")
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise ValueError(f"非法 evidence_tags 规则正则: {pattern}") from exc
        for pattern in self.pii_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"非法 evidence_tags PII 正则: {pattern}") from exc
        return self


def load_evidence_tags_config(path: Path | None = None) -> EvidenceTagsConfig:
    """读取并校验 `evidence_tags.yaml`。"""
    cfg_path = path or find_config_file("evidence_tags.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg = EvidenceTagsConfig.model_validate(raw or {})
    prompt_path = find_prompt_file(cfg.prompt_file)
    if not prompt_path.is_file():
        raise ValueError(f"evidence_tags 提示词文件不存在: {cfg.prompt_file}")
    return cfg


@lru_cache(maxsize=1)
def get_evidence_tags_config() -> EvidenceTagsConfig:
    """进程级缓存读取标签配置（改文件后重启生效）。"""
    return load_evidence_tags_config()
