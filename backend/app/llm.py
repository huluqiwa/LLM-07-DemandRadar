"""离线大模型客户端（A2 供应商中立；仅批处理使用，不在线调用）。

- 只实现 OpenAI 兼容协议：`POST {LLM_BASE_URL}/chat/completions`；
- API Key / Base URL / 模型名 / 温度 / 超时全部来自 `.env` 的 `LLM_*`，代码不写死供应商与模型；
- 失败（超时 / 连接错误 / HTTP 429 / 5xx）指数退避重试，非法 4xx 不重试；
- 统一抛 `LLMError`，由调用方决定降级（一句话定义候选留空，不阻塞归簇）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import httpx

from app.config import Settings, get_settings
from app.pipeline.cluster_config import ClusterConfig, get_cluster_config

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class LLMError(RuntimeError):
    """大模型服务不可用或响应不合规（重试耗尽 / 非 200 / 响应结构异常）。"""


@runtime_checkable
class LLMClient(Protocol):
    """模型客户端协议：测试用假实现注入，生产用 OpenAI 兼容客户端。"""

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        """发送对话消息并返回助手文本回复。"""
        ...

    async def aclose(self) -> None:
        """释放底层连接资源。"""
        ...


class OpenAICompatibleClient:
    """OpenAI 兼容 `POST /chat/completions` 客户端（可注入 httpx 客户端供测试）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        default_model: str,
        default_temperature: float = 0.2,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 1.0,
        backoff_max_seconds: float = 8.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """初始化客户端（参数全部由调用方从 `.env` / `config/cluster.yaml` 传入）。

        异常:
            ValueError: API Key、Base URL 或默认模型为空。
        """
        if not api_key.strip():
            raise ValueError("LLM_API_KEY 不能为空")
        if not base_url.strip():
            raise ValueError("LLM_BASE_URL 不能为空")
        if not default_model.strip():
            raise ValueError("LLM_MODEL_FAST 不能为空")
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._default_model = default_model.strip()
        self._default_temperature = default_temperature
        self._max_retries = max_retries
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))

    async def aclose(self) -> None:
        """释放自建 HTTP 客户端；注入的客户端由调用方管理。"""
        if self._owns_client:
            await self._client.aclose()

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        """发送对话请求并返回助手文本。

        参数:
            messages: OpenAI 风格的对话消息列表（role/content）。
            model: 模型名；默认 `.env` 的 `LLM_MODEL_FAST`。
            temperature: 采样温度；默认 `.env` 的 `LLM_TEMPERATURE`（全项目固定 0.2）。
        异常:
            LLMError: 请求失败（重试耗尽 / 非 200 / 响应 JSON 不符）。
        """
        url = f"{self._base_url}/chat/completions"
        body: dict[str, Any] = {
            "model": model or self._default_model,
            "messages": messages,
            "temperature": (
                self._default_temperature if temperature is None else float(temperature)
            ),
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}
        attempts = self._max_retries + 1
        delay = self._backoff_base
        last_error = "unknown"
        for attempt in range(1, attempts + 1):
            try:
                resp = await self._client.post(url, json=body, headers=headers)
            except httpx.TimeoutException:
                last_error = f"timeout: {url}"
            except httpx.HTTPError as exc:
                last_error = f"http error: {exc}"
            else:
                if resp.status_code == 200:
                    return self._parse_content(resp)
                if resp.status_code not in _RETRYABLE_STATUS:
                    raise LLMError(f"llm service returned {resp.status_code}: {url}")
                last_error = f"status {resp.status_code}: {url}"
            if attempt < attempts:
                logger.warning(
                    "llm request failed (attempt %d/%d): %s; retry in %.1fs",
                    attempt,
                    attempts,
                    last_error,
                    delay,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._backoff_max)
        raise LLMError(f"llm retries exhausted ({attempts} attempts): {last_error}")

    @staticmethod
    def _parse_content(resp: httpx.Response) -> str:
        """从响应 JSON 中取 `choices[0].message.content`，结构不符抛 LLMError。"""
        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError("llm service returned invalid json") from exc
        if not isinstance(data, dict):
            raise LLMError("llm service returned non-object json")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError("llm response missing choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise LLMError("llm response choice is not object")
        message = first.get("message")
        if not isinstance(message, dict):
            raise LLMError("llm response missing message")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("llm response has empty content")
        return content


def create_llm_client(
    settings: Settings | None = None,
    config: ClusterConfig | None = None,
) -> LLMClient:
    """按 `.env` 的 `LLM_*` 与 `config/cluster.yaml` 的重试参数构造默认客户端。"""
    cfg_settings = settings or get_settings()
    cfg = config or get_cluster_config()
    return OpenAICompatibleClient(
        api_key=cfg_settings.llm_api_key,
        base_url=cfg_settings.llm_base_url,
        default_model=cfg_settings.llm_model_fast,
        default_temperature=cfg_settings.llm_temperature,
        timeout_seconds=float(cfg_settings.llm_timeout_seconds),
        max_retries=cfg.llm_http_max_retries,
        backoff_base_seconds=cfg.llm_http_backoff_base_seconds,
        backoff_max_seconds=cfg.llm_http_backoff_max_seconds,
    )


def append_trace_line(path: Path, record: Mapping[str, object]) -> None:
    """向 JSON Lines 观测日志追加一行（仅追加；日志失败不影响主流程）。

    参数:
        path: JSONL 文件路径；父目录不存在时自动创建。
        record: 可 JSON 序列化的观测字段（不得包含 API Key 等秘密）。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(dict(record), ensure_ascii=False, default=str)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        logger.warning("failed to append llm trace to %s: %s", path, exc)
