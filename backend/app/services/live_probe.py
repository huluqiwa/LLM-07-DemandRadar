"""DR-050 实时联想：查询校验与四源并行采集（不写库）。"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass

from app.collector.base import FetchError
from app.collector.demand_sources import DemandSuggestSource, HttpDemandSource
from app.demand_probe_config import get_demand_probe_config
from app.live_probe_config import LiveProbeConfig
from app.text_validation import has_unsafe_chars

_URL_PATTERN = re.compile(r"(?i)(?:https?://|www\.|://)")
_SPACE_PATTERN = re.compile(r"\s+")


class LiveProbeInputError(ValueError):
    """实时联想查询不合法。"""


@dataclass(frozen=True, slots=True)
class LiveProbeResult:
    """一次实时联想结果。"""

    query: str
    sources: list[dict[str, object]]
    degraded: bool
    blocked: bool


def normalize_live_query(raw: str) -> str:
    """归一化查询：NFKC + 压缩空白。"""
    text = unicodedata.normalize("NFKC", raw).strip()
    return _SPACE_PATTERN.sub(" ", text)


def validate_live_query(raw: str, config: LiveProbeConfig) -> tuple[str, str]:
    """校验查询并返回 (展示词, 缓存键)；非法抛 LiveProbeInputError。"""
    text = normalize_live_query(raw)
    if not (config.query_min_chars <= len(text) <= config.query_max_chars):
        raise LiveProbeInputError(
            f"实时联想查询长度需在 {config.query_min_chars}–{config.query_max_chars} 字"
        )
    if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", text):
        raise LiveProbeInputError("查询至少包含一个文字或数字")
    if has_unsafe_chars(text) or _URL_PATTERN.search(text):
        raise LiveProbeInputError("查询包含非法字符或链接")
    lowered = text.casefold()
    if any(re.search(pattern, lowered) for pattern in config.pii_patterns):
        raise LiveProbeInputError("查询不能包含联系方式或证件号码")
    if any(re.search(pattern, lowered) for pattern in config.blocklist_patterns):
        raise LiveProbeInputError("该查询包含不允许的内容")
    return text, lowered


def _term_valid(term: str, config: LiveProbeConfig) -> bool:
    text = term.strip()
    if not (config.query_min_chars <= len(text) <= 60):
        return False
    if has_unsafe_chars(text) or _URL_PATTERN.search(text):
        return False
    if not re.search(r"[\u4e00-\u9fff]{2,}", text):
        return False
    lowered = text.casefold()
    return not any(
        re.search(pattern, lowered) for pattern in config.pii_patterns + config.blocklist_patterns
    )


def build_live_sources(config: LiveProbeConfig) -> list[DemandSuggestSource]:
    """复用 demand_probe 的端点配置，构造实时联想源。"""
    demand_cfg = get_demand_probe_config()
    sources: list[DemandSuggestSource] = []
    for key in config.sources:
        settings = demand_cfg.sources[key]
        if not settings.enabled:
            continue
        sources.append(
            HttpDemandSource(
                key=key,
                label=settings.label,
                settings=settings,
                max_results=config.max_results_per_source,
                max_retries=config.max_retries,
                timeout_seconds=config.per_source_timeout_seconds,
                backoff_base_seconds=demand_cfg.backoff_base_seconds,
                backoff_max_seconds=demand_cfg.backoff_max_seconds,
            )
        )
    return sources


async def probe_live(
    sources: list[DemandSuggestSource],
    *,
    client: object,
    query: str,
    config: LiveProbeConfig,
) -> LiveProbeResult:
    """并行调用各源；单源失败/超时不阻断，全部失败 degraded，429/403 blocked。"""
    if not sources:
        return LiveProbeResult(query=query, sources=[], degraded=True, blocked=False)
    tasks = [asyncio.create_task(source.fetch_seed(client, query)) for source in sources]
    done, pending = await asyncio.wait(tasks, timeout=config.total_timeout_seconds)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    results: list[dict[str, object]] = []
    blocked = False
    for source, task in zip(sources, tasks, strict=True):
        if task not in done or task.cancelled():
            continue
        try:
            terms = task.result()
        except FetchError as exc:
            if exc.status_code in (403, 429):
                blocked = True
            continue
        except Exception:  # noqa: BLE001 - 外部源异常不拖垮面板
            continue
        cleaned: list[str] = []
        for term in terms:
            if _term_valid(term, config) and term not in cleaned:
                cleaned.append(term)
            if len(cleaned) >= config.max_results_per_source:
                break
        if cleaned:
            results.append({"source": source.key, "label": source.label, "terms": cleaned})
    return LiveProbeResult(
        query=query,
        sources=results,
        degraded=not bool(results),
        blocked=blocked,
    )
