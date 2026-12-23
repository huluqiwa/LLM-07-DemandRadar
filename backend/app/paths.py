"""项目内静态配置目录定位。

宿主机：`<repo>/config/`；容器内：compose 把宿主 `./config` 只读挂到 `/config`。
查找顺序：环境变量 `CONFIG_DIR` → 仓库根 `config/` → `/config`。
"""

from __future__ import annotations

import os
from pathlib import Path

#: 仓库根目录（backend/app/paths.py -> backend -> repo）。
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    """返回当前生效的 config 目录。"""
    env_dir = os.environ.get("CONFIG_DIR")
    if env_dir:
        return Path(env_dir)
    repo_dir = PROJECT_ROOT / "config"
    if repo_dir.exists():
        return repo_dir
    container_dir = Path("/config")
    if container_dir.exists():
        return container_dir
    return repo_dir


def find_config_file(name: str) -> Path:
    """返回 config 目录下的某个文件路径（不检查存在性，由调用方直接读取报错）。"""
    return config_dir() / name
