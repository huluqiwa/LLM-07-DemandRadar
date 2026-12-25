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


def prompts_dir() -> Path:
    """返回提示词模板目录：环境变量 `PROMPTS_DIR` → 仓库根 `prompts/` → 容器 `/prompts`。"""
    env_dir = os.environ.get("PROMPTS_DIR")
    if env_dir:
        return Path(env_dir)
    repo_dir = PROJECT_ROOT / "prompts"
    if repo_dir.exists():
        return repo_dir
    return Path("/prompts")


def find_prompt_file(name: str) -> Path:
    """返回提示词模板文件路径（不检查存在性，由调用方读取报错）。"""
    return prompts_dir() / name


def runtime_root() -> Path:
    """运行期写入目录（如 logs/）的根：环境变量 `APP_RUNTIME_DIR` → 仓库根 / 容器 `/app`。"""
    env_dir = os.environ.get("APP_RUNTIME_DIR")
    if env_dir:
        return Path(env_dir)
    if (PROJECT_ROOT / "backend").exists():
        return PROJECT_ROOT
    app_dir = Path("/app")
    if app_dir.is_dir():
        return app_dir
    return PROJECT_ROOT


def resolve_runtime_path(relative: str) -> Path:
    """把配置里的相对路径解析到 `runtime_root()` 下；绝对路径原样返回。"""
    path = Path(relative)
    return path if path.is_absolute() else runtime_root() / path
