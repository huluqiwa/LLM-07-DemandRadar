"""本地 bge-m3（TEI）嵌入客户端（DR-013）。

接口：`POST {BGE_M3_ENDPOINT}/embed`，body `{"inputs": [...], "truncate": true}`，
返回 `[[float; 1024], ...]`（L2 归一化由服务端完成）。
重试条件与采集器一致：超时 / 连接错误 / HTTP 429 / 5xx；其他 4xx 直接失败。
任何异常（重试耗尽、返回条数或维度不符）统一抛 `EmbeddingError`——调用方据此把任务标 degraded，
绝不用零向量或随机向量占位（说明书 A.2 第 3 条）。
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Protocol

import httpx

from app.config import get_settings
from app.pipeline.config import get_evidence_config

logger = logging.getLogger(__name__)

#: bge-m3 句向量维度（A3）。
DIMENSION = 1024

#: TEI `--max-client-batch-size=8`：单次请求批上限，超过启动即报错。
MAX_BATCH_SIZE = 8

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class EmbeddingError(RuntimeError):
    """嵌入服务不可用或返回不合规（重试耗尽 / 非 200 / 条数或维度不符）。"""


class Embedder(Protocol):
    """嵌入器协议：测试用假实现替换真实客户端。"""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """把一批文本（条数 ≤ 批上限）转成等长向量列表。"""
        ...


class EmbeddingClient:
    """TEI `POST /embed` 客户端。`client` 可注入（测试用 MockTransport）。"""

    def __init__(
        self,
        *,
        endpoint: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 1.0,
        backoff_max_seconds: float = 10.0,
        batch_size: int = MAX_BATCH_SIZE,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """初始化客户端。

        参数:
            endpoint: 嵌入服务基地址（来自 `.env` 的 `BGE_M3_ENDPOINT`）。
            timeout_seconds: 单次请求超时（秒）。
            max_retries: 可重试失败后的最大重试次数（总尝试 = 1 + max_retries）。
            backoff_base_seconds: 首次重试前等待秒数，之后翻倍。
            backoff_max_seconds: 单次等待上限。
            batch_size: 单次请求最多文本条数，必须 1..8。
            client: 可注入的 httpx 客户端；未传则内部自建并负责关闭。
        异常:
            ValueError: endpoint 为空，或 batch_size 不在 1..8。
        """
        if not endpoint.strip():
            raise ValueError("BGE_M3_ENDPOINT 不能为空")
        if not 1 <= batch_size <= MAX_BATCH_SIZE:
            raise ValueError(f"嵌入批大小必须在 1..{MAX_BATCH_SIZE} 之间，收到 {batch_size}")
        self._endpoint = endpoint.rstrip("/")
        self._max_retries = max_retries
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds
        self._batch_size = batch_size
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))

    async def aclose(self) -> None:
        """释放自建的 HTTP 客户端；注入的客户端由调用方管理。"""
        if self._owns_client:
            await self._client.aclose()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """把一批文本转成向量。

        参数:
            texts: 文本列表；长度不得超过构造时的 `batch_size`。
        返回:
            与输入等长的向量列表，每个向量 1024 维。
        异常:
            ValueError: 输入条数超过批上限。
            EmbeddingError: 服务不可用（重试耗尽 / 非 200 / 返回不合规）。
        """
        if not texts:
            return []
        if len(texts) > self._batch_size:
            raise ValueError(f"单批最多 {self._batch_size} 条，收到 {len(texts)}")
        url = f"{self._endpoint}/embed"
        body: dict[str, Any] = {"inputs": texts, "truncate": True}
        attempts = self._max_retries + 1
        delay = self._backoff_base
        last_error = "unknown"
        for attempt in range(1, attempts + 1):
            try:
                resp = await self._client.post(url, json=body)
            except httpx.TimeoutException:
                last_error = f"timeout: {url}"
            except httpx.HTTPError as exc:
                last_error = f"http error: {exc}"
            else:
                if resp.status_code == 200:
                    return self._parse_vectors(resp, expected=len(texts))
                if resp.status_code not in _RETRYABLE_STATUS:
                    raise EmbeddingError(f"embedding service returned {resp.status_code}: {url}")
                last_error = f"status {resp.status_code}: {url}"
            if attempt < attempts:
                logger.warning(
                    "embedding request failed (attempt %d/%d): %s; retry in %.1fs",
                    attempt,
                    attempts,
                    last_error,
                    delay,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._backoff_max)
        raise EmbeddingError(f"embedding retries exhausted ({attempts} attempts): {last_error}")

    @staticmethod
    def _parse_vectors(resp: httpx.Response, *, expected: int) -> list[list[float]]:
        """校验并转换响应 JSON：条数一致、每条 1024 维、数值有限。"""
        try:
            data = resp.json()
        except ValueError as exc:
            raise EmbeddingError("embedding service returned invalid json") from exc
        if not isinstance(data, list) or len(data) != expected:
            got = len(data) if isinstance(data, list) else type(data).__name__
            raise EmbeddingError(f"embedding count mismatch: expected {expected}, got {got}")
        vectors: list[list[float]] = []
        for index, raw_vec in enumerate(data):
            if not isinstance(raw_vec, list) or len(raw_vec) != DIMENSION:
                size = len(raw_vec) if isinstance(raw_vec, list) else type(raw_vec).__name__
                raise EmbeddingError(
                    f"embedding dimension mismatch at #{index}: expected {DIMENSION}, got {size}"
                )
            if not all(
                isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
                for v in raw_vec
            ):
                raise EmbeddingError(f"embedding contains non-finite value at #{index}")
            vectors.append([float(v) for v in raw_vec])
        return vectors


def create_embedding_client() -> EmbeddingClient:
    """按 `.env`（连接/超时/批大小）与 `config/evidence.yaml`（重试）构造默认客户端。"""
    settings = get_settings()
    cfg = get_evidence_config()
    return EmbeddingClient(
        endpoint=settings.bge_m3_endpoint,
        timeout_seconds=float(settings.bge_m3_timeout_seconds),
        max_retries=cfg.embed_max_retries,
        backoff_base_seconds=cfg.embed_backoff_base_seconds,
        backoff_max_seconds=cfg.embed_backoff_max_seconds,
        batch_size=settings.bge_m3_batch_size,
    )
