"""测试环境准备。

CI 与本地单测都不依赖真实 `.env`：这里先注入一套假的必需配置，
保证 `app.config.get_settings()` 可被调用；真实的 `.env` 只在容器内生效。
"""

from __future__ import annotations

import os

_FAKE_ENV = {
    "LLM_API_KEY": "test-key",
    "LLM_BASE_URL": "http://llm.invalid/v1",
    "LLM_MODEL_FAST": "fast",
    "LLM_MODEL_STRONG": "strong",
    "BGE_M3_ENDPOINT": "http://embedding.invalid",
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "x" * 32,
}

for _k, _v in _FAKE_ENV.items():
    os.environ.setdefault(_k, _v)
