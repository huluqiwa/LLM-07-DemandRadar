"""搜索意图打分：归一化、产品/品类/评价词信号与意图判定（纯函数，不访问数据库）。

所有词条与产品名、品类名由调用方从数据库读出后传入；本模块不保存任何中文词条字面量。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from app.search_config import SearchConfig

INTENT_PRODUCT: Literal["product"] = "product"
INTENT_VERIFY: Literal["verify_hypothesis"] = "verify_hypothesis"
INTENT_EXPLORE: Literal["explore"] = "explore"

_SEPARATOR_RE = re.compile(r"[\s\-_/\\.,，。、·|:：;；+]+")


def normalize_query(raw: str) -> str:
    """归一化查询文本：NFKC、转小写、去首尾空白并将连续空白压成单空格。"""
    text = unicodedata.normalize("NFKC", raw).casefold()
    return " ".join(text.split())


def compact_query(normalized: str) -> str:
    """把归一化文本压成紧凑串，去掉空白与常见分隔符。"""
    return _SEPARATOR_RE.sub("", normalized)


def _compact_key(raw: str) -> str:
    """把数据库里的名称/别名转成与紧凑查询同一口径的键。"""
    return compact_query(normalize_query(raw))


def _round_score(value: float) -> float:
    """把分数限制在 0..1 并保留四位小数，避免浮点尾数影响并列判定。"""
    return round(min(1.0, max(0.0, value)), 4)


@dataclass(frozen=True, slots=True)
class ProductKey:
    """一个产品的匹配键集合（名称、英文名与别名）。"""

    product_id: int
    keys: tuple[str, ...]
    is_active: bool = True
    display_name: str = ""


@dataclass(frozen=True, slots=True)
class CategoryCandidate:
    """一个品类的名称与别名集合。"""

    category_id: int
    names: tuple[str, ...]
    code: str = ""
    display_name: str = ""


@dataclass(frozen=True, slots=True)
class EvaluativeTerm:
    """一条启用的评价性词条。"""

    term: str
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class ThemeKeyword:
    """一个启用主题的关键词集合与优先级。"""

    theme_id: int
    keywords: tuple[str, ...]
    priority: int = 0
    code: str = ""
    display_name: str = ""


@dataclass(frozen=True, slots=True)
class IntentEvaluation:
    """一次意图识别的完整结果。"""

    intent: str
    confidence: float
    source: str
    product_id: int | None
    category_id: int | None
    theme_id: int | None
    matched_terms: tuple[str, ...]
    scores: dict[str, float]


def _score_products(
    compact: str,
    products: list[ProductKey],
    cfg: SearchConfig,
) -> tuple[float, int | None]:
    """计算产品信号分与命中的产品 ID。"""
    prepared: list[tuple[ProductKey, list[str]]] = []
    for product in products:
        keys: list[str] = []
        for raw_key in product.keys:
            if not isinstance(raw_key, str):
                continue
            key = _compact_key(raw_key)
            if key:
                keys.append(key)
        prepared.append((product, keys))

    candidates: list[tuple[float, int, int, bool, int]] = []
    # 结构：(score, matched_len, product_id, is_active, product_id)

    for product, keys in prepared:
        best_for_product: tuple[float, int] | None = None
        for key in keys:
            if compact == key:
                cand = (cfg.product_exact, len(key))
            elif len(key) >= 2 and key in compact:
                cand = (cfg.product_contains, len(key))
            else:
                continue
            if (
                best_for_product is None
                or cand[0] > best_for_product[0]
                or (cand[0] == best_for_product[0] and cand[1] > best_for_product[1])
            ):
                best_for_product = cand
        if best_for_product is not None:
            score, matched_len = best_for_product
            candidates.append(
                (score, matched_len, product.product_id, product.is_active, product.product_id)
            )

    if len(compact) >= 2:
        prefix_products: dict[int, ProductKey] = {}
        for product, keys in prepared:
            if any(key.startswith(compact) for key in keys):
                prefix_products.setdefault(product.product_id, product)
        if len(prefix_products) == 1:
            product = next(iter(prefix_products.values()))
            candidates.append(
                (
                    cfg.product_unique_prefix,
                    len(compact),
                    product.product_id,
                    product.is_active,
                    product.product_id,
                )
            )

    if not candidates:
        return 0.0, None
    # 高分优先；同分时 active 优先、命中键更长优先、id 升序。
    candidates.sort(key=lambda item: (-item[0], not item[3], -item[1], item[4]))
    best = candidates[0]
    return _round_score(best[0]), best[2]


def _score_categories(
    compact: str,
    categories: list[CategoryCandidate],
    cfg: SearchConfig,
) -> tuple[float, int | None]:
    """计算品类信号分与命中的品类 ID。"""
    candidates: list[tuple[float, int, int]] = []
    # 结构：(score, matched_len, category_id)

    for category in categories:
        best_for_category: tuple[float, int] | None = None
        for raw_name in category.names:
            if not isinstance(raw_name, str):
                continue
            name = _compact_key(raw_name)
            if not name:
                continue
            if compact == name:
                cand = (cfg.category_exact, len(name))
            elif len(name) >= 2 and name in compact:
                cand = (cfg.category_contains, len(name))
            elif len(compact) >= 2 and compact in name:
                cand = (cfg.category_contains, len(compact))
            else:
                continue
            if (
                best_for_category is None
                or cand[0] > best_for_category[0]
                or (cand[0] == best_for_category[0] and cand[1] > best_for_category[1])
            ):
                best_for_category = cand
        if best_for_category is not None:
            score, matched_len = best_for_category
            candidates.append((score, matched_len, category.category_id))

    if not candidates:
        return 0.0, None
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    best = candidates[0]
    return _round_score(best[0]), best[2]


def _score_evaluative(
    compact: str,
    terms: list[EvaluativeTerm],
    cfg: SearchConfig,
) -> tuple[float, tuple[str, ...]]:
    """计算评价性信号分与命中的词条集合。"""
    matched: list[tuple[str, float]] = []
    seen: set[str] = set()
    for term in terms:
        normalized = _compact_key(term.term)
        if len(normalized) < 2 or normalized in seen:
            continue
        if normalized in compact:
            seen.add(normalized)
            matched.append((normalized, float(term.weight)))
    if not matched:
        return 0.0, ()
    max_weight = max(weight for _, weight in matched)
    score = _round_score(cfg.evaluative_base * max_weight)
    return score, tuple(sorted(term for term, _ in matched))


def _map_theme(matched_terms: tuple[str, ...], themes: list[ThemeKeyword]) -> int | None:
    """把命中的评价词映射到主题：关键词精确相等，按 priority 降序、theme_id 升序取首个。"""
    if not matched_terms:
        return None
    term_set = set(matched_terms)
    hits: list[tuple[int, int]] = []
    for theme in themes:
        keywords = {str(item).strip().lower() for item in theme.keywords if str(item).strip()}
        if term_set & keywords:
            hits.append((-theme.priority, theme.theme_id))
    if not hits:
        return None
    hits.sort()
    return hits[0][1]


def evaluate_intent(
    raw_query: str,
    *,
    products: list[ProductKey],
    categories: list[CategoryCandidate],
    evaluative_terms: list[EvaluativeTerm],
    themes: list[ThemeKeyword],
    config: SearchConfig,
) -> IntentEvaluation:
    """按配置打分并判定意图。

    参数:
        raw_query: 原始查询文本。
        products: 产品匹配键集合。
        categories: 品类候选集合。
        evaluative_terms: 启用的评价性词条。
        themes: 启用主题及其关键词。
        config: 搜索静态配置。
    返回:
        IntentEvaluation：意图、置信度、来源与命中 ID。
    """
    normalized = normalize_query(raw_query)
    compact = compact_query(normalized)

    product_score, product_id = _score_products(compact, products, config)
    category_score, category_id = _score_categories(compact, categories, config)
    evaluative_score, matched_terms = _score_evaluative(compact, evaluative_terms, config)
    theme_id = _map_theme(matched_terms, themes)

    length_score = config.length_signal if len(compact) > config.verify_length_threshold else 0.0
    verify_score = max(evaluative_score, length_score)
    if evaluative_score > 0.0 and category_score > 0.0:
        verify_score = verify_score + config.category_verify_bonus
    verify_score = _round_score(verify_score)
    explore_score = _round_score(category_score)

    scores = {
        INTENT_PRODUCT: _round_score(product_score),
        INTENT_VERIFY: verify_score,
        INTENT_EXPLORE: explore_score,
    }
    top_score = max(scores.values())

    if top_score < config.min_score:
        return IntentEvaluation(
            intent=INTENT_VERIFY,
            confidence=_round_score(top_score),
            source="fallback",
            product_id=product_id,
            category_id=category_id,
            theme_id=theme_id,
            matched_terms=matched_terms,
            scores=scores,
        )

    winner = next(name for name in config.tie_priority if scores[name] == top_score)
    return IntentEvaluation(
        intent=winner,
        confidence=_round_score(top_score),
        source="scored",
        product_id=product_id if winner == INTENT_PRODUCT else None,
        category_id=category_id,
        theme_id=theme_id,
        matched_terms=matched_terms,
        scores=scores,
    )
