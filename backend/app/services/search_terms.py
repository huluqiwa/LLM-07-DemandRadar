"""意图词表灌库服务：把种子文件幂等写入 `intent_term`。

只插入缺失的 `(term_type, term)`；已存在的行保持原样，不覆盖库中已改的 weight/is_active。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category
from app.models.search import IntentTerm
from app.search_terms import (
    TERM_CATEGORY,
    TERM_EVALUATIVE,
    IntentTermsSeed,
    load_intent_terms_seed,
)


@dataclass(frozen=True, slots=True)
class SeedTermsSummary:
    """一次灌库的结果计数。"""

    inserted_evaluative: int
    inserted_category: int
    skipped_existing: int


async def seed_intent_terms(
    session: AsyncSession,
    *,
    seed: IntentTermsSeed | None = None,
    path: Path | None = None,
) -> SeedTermsSummary:
    """把种子词表幂等写入数据库。

    参数:
        session: 数据库会话。
        seed: 已加载的种子；默认按 `path`/配置目录读取文件。
        path: 显式种子文件路径（测试用）。
    返回:
        本次插入与已存在跳过的计数。
    异常:
        ValueError: 别名指向的品类编码在库中无对应记录。
    """
    data = seed or load_intent_terms_seed(path)
    category_rows = (await session.execute(select(Category.id, Category.code))).all()
    category_by_code = {str(code): int(cid) for cid, code in category_rows}

    missing_codes = sorted(
        {
            alias.category_code
            for alias in data.category_aliases
            if alias.category_code not in category_by_code
        }
    )
    if missing_codes:
        raise ValueError("以下品类编码无对应记录: " + ", ".join(missing_codes))

    existing_rows = (await session.execute(select(IntentTerm.term_type, IntentTerm.term))).all()
    existing = {(str(term_type), str(term)) for term_type, term in existing_rows}

    inserted_evaluative = 0
    inserted_category = 0
    skipped = 0

    for item in data.evaluative:
        key = (TERM_EVALUATIVE, item.term)
        if key in existing:
            skipped += 1
            continue
        session.add(
            IntentTerm(
                term=item.term,
                term_type=TERM_EVALUATIVE,
                category_id=None,
                weight=item.weight,
                is_active=True,
            )
        )
        existing.add(key)
        inserted_evaluative += 1

    for alias in data.category_aliases:
        key = (TERM_CATEGORY, alias.term)
        if key in existing:
            skipped += 1
            continue
        session.add(
            IntentTerm(
                term=alias.term,
                term_type=TERM_CATEGORY,
                category_id=category_by_code[alias.category_code],
                weight=1.0,
                is_active=True,
            )
        )
        existing.add(key)
        inserted_category += 1

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    return SeedTermsSummary(
        inserted_evaluative=inserted_evaluative,
        inserted_category=inserted_category,
        skipped_existing=skipped,
    )
