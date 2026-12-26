"""需求卡页「可切入角度」模板配置：读取 `config/cluster_angles.yaml` 并做形状校验。

按主题编码配置 1-2 条方向提示；主题为空时回退到 `default`，未配置的主题返回空数组。
配置不合法（非映射、缺 default、条目为空或超过 2 条）直接抛错，不带病运行。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.api_config import get_api_config
from app.paths import find_config_file

_MAX_ANGLES_PER_GROUP = 2


class ClusterAnglesConfig(BaseModel):
    """角度模板的强类型视图：`default` 必填，其余键为相对主题的提示列表。"""

    default: list[str]
    themes: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _parse_mapping(cls, data: Any) -> dict[str, Any]:
        """把顶层映射拆为主体列表与按主题编码的映射，并校验条目形状。"""
        if not isinstance(data, dict):
            raise ValueError("角度配置必须为映射")
        if "default" not in data:
            raise ValueError("角度配置缺少 default")
        if "themes" in data and set(data.keys()) <= {"default", "themes"}:
            raw_themes = data["themes"]
            if not isinstance(raw_themes, dict):
                raise ValueError("themes 必须为映射")
            return {
                "default": cls._validate_entries(data["default"]),
                "themes": {
                    str(key): cls._validate_entries(value) for key, value in raw_themes.items()
                },
            }
        themes: dict[str, list[str]] = {}
        for raw_key, raw_value in data.items():
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise ValueError("角度配置的主题键必须为非空字符串")
            entries = cls._validate_entries(raw_value)
            if raw_key == "default":
                continue
            themes[raw_key] = entries
        return {"default": cls._validate_entries(data["default"]), "themes": themes}

    @staticmethod
    def _validate_entries(raw: Any) -> list[str]:
        """校验单个主题下的提示条目：0-2 条非空字符串。"""
        if not isinstance(raw, list):
            raise ValueError("角度条目必须为列表")
        if len(raw) > _MAX_ANGLES_PER_GROUP:
            raise ValueError("同一主题最多配置 2 条角度提示")
        entries: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("角度条目必须为非空字符串")
            entries.append(item.strip())
        return entries


def load_cluster_angles_config(path: Path | None = None) -> ClusterAnglesConfig:
    """读取并校验角度模板文件。

    参数:
        path: 显式路径（测试用）；缺省按 `config/api.yaml` 的 `cluster_angle_config_file` 定位。
    异常:
        FileNotFoundError / ValueError: 文件缺失或配置不合法。
    """
    cfg_path = path or find_config_file(get_api_config().cluster_angle_config_file)
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    try:
        return ClusterAnglesConfig.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"角度配置不合法：{exc}") from exc


@lru_cache(maxsize=1)
def get_cluster_angles_config() -> ClusterAnglesConfig:
    """进程级缓存读取角度模板（改文件后重启生效）。"""
    return load_cluster_angles_config()


def resolve_theme_angles(theme_code: str | None, config: ClusterAnglesConfig) -> list[str]:
    """按主题编码取角度提示；主题为空用 default 兜底，未配置的主题返回空数组。"""
    if not theme_code or not theme_code.strip():
        return list(config.default)
    if theme_code in config.themes:
        return list(config.themes[theme_code])
    return []
