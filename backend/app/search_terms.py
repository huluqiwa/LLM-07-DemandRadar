"""意图词表种子文件加载与校验（`config/intent_terms.seed.yaml`）。

仅 CLI 灌库时读取；运行期只读数据库 `intent_term` 表。
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from app.paths import find_config_file

TERM_EVALUATIVE = "evaluative"
TERM_CATEGORY = "category"


def normalize_term(value: str) -> str:
    """词条归一化：NFKC、去首尾空白、转小写；中间空白压成单空格。"""
    text = unicodedata.normalize("NFKC", value).strip().lower()
    return " ".join(text.split())


class SeedEvaluativeTerm(BaseModel):
    """种子里的评价性词条。

    参数:
        term: 词条文本。
        weight: 词条权重，0 < weight <= 1。
    """

    term: str = Field(min_length=1, max_length=60)
    weight: float = Field(default=1.0, gt=0.0, le=1.0)

    @field_validator("term")
    @classmethod
    def _normalize_term(cls, value: str) -> str:
        """归一化词条并拒绝空白词。"""
        normalized = normalize_term(value)
        if not normalized:
            raise ValueError("term 不能为空")
        return normalized


class SeedCategoryAlias(BaseModel):
    """种子里的品类别名。

    参数:
        term: 别名文本。
        category_code: 对应 `category.code`。
    """

    term: str = Field(min_length=1, max_length=60)
    category_code: str = Field(min_length=1, max_length=60)

    @field_validator("term")
    @classmethod
    def _normalize_term(cls, value: str) -> str:
        """归一化别名并拒绝空白词。"""
        normalized = normalize_term(value)
        if not normalized:
            raise ValueError("term 不能为空")
        return normalized

    @field_validator("category_code")
    @classmethod
    def _normalize_code(cls, value: str) -> str:
        """品类编码去首尾空白并转小写。"""
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("category_code 不能为空")
        return normalized


class IntentTermsSeed(BaseModel):
    """意图词表种子的强类型视图。"""

    evaluative: list[SeedEvaluativeTerm] = Field(min_length=1)
    category_aliases: list[SeedCategoryAlias] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_duplicate_terms(self) -> IntentTermsSeed:
        """同类词条不得重复，避免灌库时出现歧义。"""
        evaluative_terms = [item.term for item in self.evaluative]
        if len(evaluative_terms) != len(set(evaluative_terms)):
            raise ValueError("evaluative 中存在重复词条")
        alias_terms = [item.term for item in self.category_aliases]
        if len(alias_terms) != len(set(alias_terms)):
            raise ValueError("category_aliases 中存在重复词条")
        return self


def load_intent_terms_seed(path: Path | None = None) -> IntentTermsSeed:
    """读取并校验种子文件。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 文件缺失或内容不合法。
    """
    seed_path = path or find_config_file("intent_terms.seed.yaml")
    raw = yaml.safe_load(seed_path.read_text(encoding="utf-8"))
    return IntentTermsSeed.model_validate(raw)


@lru_cache(maxsize=1)
def get_intent_terms_seed() -> IntentTermsSeed:
    """进程级缓存读取种子词表。"""
    return load_intent_terms_seed()
