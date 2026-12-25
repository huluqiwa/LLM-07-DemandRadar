"""主题种子词表的静态配置：从项目 `config/themes.seed.yaml` 读取（DR-021）。

只用于首次把初始主题词表灌进数据库（与 `config/products.seed.yaml` 同理）；
运行期以数据库 `theme` 表为唯一真相，任何归类逻辑都不回读本文件。
配置缺文件 / 缺字段 / 非法内容直接抛错，不静默用空值。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.paths import find_config_file


class ThemeSeedItem(BaseModel):
    """种子词表里的一条主题。`parent_code` 为可选父级（同文件里的 code）。"""

    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    parent_code: str | None = None
    keywords: list[str] = Field(default_factory=list)
    regex_patterns: list[str] = Field(default_factory=list)
    priority: int = 0


class ThemeSeedConfig(BaseModel):
    """`config/themes.seed.yaml` 的强类型视图。"""

    themes: list[ThemeSeedItem] = Field(min_length=1)


def load_theme_seed(path: Path | None = None) -> ThemeSeedConfig:
    """读取并校验主题种子词表。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 规则定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("themes.seed.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return ThemeSeedConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_theme_seed() -> ThemeSeedConfig:
    """进程级缓存读取主题种子词表（仅 CLI seed 使用）。"""
    return load_theme_seed()
