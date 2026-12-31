"""主题词表与归类服务（DR-021）。

- `seed_themes`：把 `config/themes.seed.yaml` 的初始词表幂等灌入 `theme` 表（只插不改）；
- `list_themes`：读库里的词表（按 priority 降序、id 升序）；
- `classify_pending`：把待归类证据（`theme_classified_at IS NULL`）按库里的启用主题归类：
  命中写 `theme_id` / `theme_audit` / `theme_classified_at`；未命中保持 `theme_id=NULL`
  并写入 `theme_candidate` 候选池。每次运行现查 `theme` 表，无跨次缓存。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import case, null, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Evidence
from app.models.tasks import TaskRun
from app.models.theme import Theme, ThemeCandidate
from app.pipeline.theme_config import load_theme_seed
from app.pipeline.theme_match import (
    ThemeRule,
    build_audit,
    classify_text,
    compile_rules,
)

logger = logging.getLogger(__name__)

TASK_CLASSIFY = "classify_themes"
CLASSIFY_SOURCE = "theme_rules"


@dataclass(slots=True)
class SeedSummary:
    """一次 seed 的结果：新增与已存在的主题数。"""

    inserted: int
    existing: int


@dataclass(slots=True)
class ThemeView:
    """主题词表的只读视图（CLI 输出与后续后台共用）。"""

    id: int
    code: str
    name: str
    parent_id: int | None
    keywords: list[str]
    regex_patterns: list[str]
    priority: int
    is_active: bool


@dataclass(slots=True)
class ClassifySummary:
    """一次 classify_pending 的结果摘要（CLI 输出与测试断言共用）。"""

    task_run_id: int
    status: str
    scanned: int
    matched: int
    unmatched: int
    candidates_added: int
    candidates_resolved: int
    reclassify: bool


async def seed_themes(session: AsyncSession, path: Path | None = None) -> SeedSummary:
    """把初始主题词表幂等导入 `theme` 表：按 `code` 已存在则跳过（不覆盖既有修改）。

    参数:
        session: 异步数据库会话（函数结束时 commit）。
        path: 显式种子文件路径（测试用）；默认 `config/themes.seed.yaml`。
    返回:
        SeedSummary(inserted, existing)。
    异常:
        ValueError: 某条目的 `parent_code` 无法对应到已有主题。
    """
    cfg = load_theme_seed(path)
    existing_rows = (await session.execute(select(Theme))).scalars().all()
    by_code: dict[str, Theme] = {row.code: row for row in existing_rows}
    seed_codes = {item.code for item in cfg.themes}
    for item in cfg.themes:
        if item.parent_code is not None and item.parent_code not in seed_codes | set(by_code):
            raise ValueError(
                f"themes.seed.yaml: 主题 {item.code!r} 的 parent_code "
                f"{item.parent_code!r} 不存在"
            )

    inserted = 0
    existing = 0
    created: list[Theme] = []
    for item in cfg.themes:
        if item.code in by_code:
            existing += 1
            continue
        theme = Theme(
            code=item.code,
            name=item.name,
            keywords=list(item.keywords),
            regex_patterns=list(item.regex_patterns),
            priority=item.priority,
            is_active=True,
        )
        session.add(theme)
        by_code[item.code] = theme
        created.append(theme)
        inserted += 1
    await session.flush()

    created_codes = {t.code for t in created}
    for item in cfg.themes:
        if item.code in created_codes and item.parent_code is not None:
            by_code[item.code].parent_id = by_code[item.parent_code].id

    await session.commit()
    return SeedSummary(inserted=inserted, existing=existing)


async def list_themes(session: AsyncSession) -> list[ThemeView]:
    """列出全部主题（按 priority 降序、id 升序）。

    参数:
        session: 异步数据库会话。
    返回:
        ThemeView 列表。
    """
    rows = (
        (await session.execute(select(Theme).order_by(Theme.priority.desc(), Theme.id.asc())))
        .scalars()
        .all()
    )
    return [
        ThemeView(
            id=int(t.id),
            code=t.code,
            name=t.name,
            parent_id=int(t.parent_id) if t.parent_id is not None else None,
            keywords=list(t.keywords or []),
            regex_patterns=list(t.regex_patterns or []),
            priority=int(t.priority),
            is_active=bool(t.is_active),
        )
        for t in rows
    ]


def _rule_from_theme(theme: Theme) -> ThemeRule:
    """把 ORM 主题行映射为纯函数使用的 ThemeRule。"""
    return ThemeRule(
        id=int(theme.id),
        code=theme.code,
        priority=int(theme.priority),
        keywords=tuple(theme.keywords or ()),
        regex_patterns=tuple(theme.regex_patterns or ()),
        is_active=bool(theme.is_active),
    )


async def classify_pending(
    session: AsyncSession,
    *,
    limit: int | None = None,
    reclassify: bool = False,
    trace_id: str | None = None,
) -> ClassifySummary:
    """给证据打主题标签（命中写 theme_id；未命中进候选池）。

    待归类集合：`theme_classified_at IS NULL`（按 id 升序，可 `limit`）；
    `reclassify=True` 时无视标记全量重算（规则修改后使用）。
    每次调用现查 `theme` 表，修改词表后下一次调用即生效（无需重启）。
    整批在一个事务内；异常时回滚改动并把 `task_run` 标 `failed` 后原样抛出。

    参数:
        session: 异步数据库会话（结束时 commit）。
        limit: 本次最多处理多少条证据（None 表示不限）。
        reclassify: 是否全量重算已有归类结果的证据。
    返回:
        ClassifySummary。
    异常:
        Exception: 处理中被打断时先记 task_run 失败再上抛。
    """
    themes = (
        (
            await session.execute(
                select(Theme).where(Theme.is_active.is_(True)).order_by(Theme.id.asc())
            )
        )
        .scalars()
        .all()
    )
    compiled = compile_rules([_rule_from_theme(t) for t in themes])

    stmt = select(Evidence).order_by(Evidence.id.asc())
    if not reclassify:
        stmt = stmt.where(Evidence.theme_classified_at.is_(None))
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = list((await session.execute(stmt)).scalars().all())
    evidence_ids = [int(ev.id) for ev in rows]
    existing_candidate_ids: set[int] = set()
    if evidence_ids:
        existing_candidate_ids = {
            int(v)
            for v in (
                await session.execute(
                    select(ThemeCandidate.evidence_id).where(
                        ThemeCandidate.evidence_id.in_(evidence_ids)
                    )
                )
            )
            .scalars()
            .all()
        }

    run = TaskRun(
        task_name=TASK_CLASSIFY,
        source=CLASSIFY_SOURCE,
        trace_id=trace_id,
        status="running",
    )
    session.add(run)
    await session.commit()
    run_id = int(run.id)

    scanned = matched = unmatched = candidates_added = candidates_resolved = 0
    try:
        for ev in rows:
            scanned += 1
            result = classify_text(ev.body, compiled)
            now = datetime.now(UTC)
            ev.theme_audit = build_audit(result)
            ev.theme_classified_at = now

            if result.winner is not None:
                matched += 1
                winner_id = result.winner.theme_id
                ev.theme_id = winner_id
                # 只把运营尚未处理的 pending 候选标为 resolved；ignored（运营明确忽略）保持原状。
                resolved = await session.execute(
                    update(ThemeCandidate)
                    .where(
                        ThemeCandidate.evidence_id == int(ev.id),
                        ThemeCandidate.status == "pending",
                    )
                    .values(status="resolved", resolved_theme_id=winner_id, updated_at=now)
                )
                candidates_resolved += int(resolved.rowcount or 0)
            else:
                unmatched += 1
                ev.theme_id = None
                if int(ev.id) not in existing_candidate_ids:
                    candidates_added += 1
                snippet = (ev.summary_60 or ev.body or "")[:60]
                upsert = (
                    pg_insert(ThemeCandidate)
                    .values(
                        evidence_id=int(ev.id),
                        product_id=int(ev.product_id),
                        snippet=snippet,
                        status="pending",
                        created_at=now,
                        updated_at=now,
                    )
                    .on_conflict_do_update(
                        index_elements=["evidence_id"],
                        set_={
                            "snippet": snippet,
                            "updated_at": now,
                            # 仅当既有候选原本是 resolved（本轮不再命中）才回到 pending；
                            # pending 保持 pending、ignored 保持 ignored，不打扰运营的既有判断。
                            "status": case(
                                (ThemeCandidate.status == "resolved", "pending"),
                                else_=ThemeCandidate.status,
                            ),
                            "resolved_theme_id": case(
                                (ThemeCandidate.status == "resolved", null()),
                                else_=ThemeCandidate.resolved_theme_id,
                            ),
                        },
                    )
                )
                await session.execute(upsert)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.warning("classify_pending failed: %s", exc)
        failed_run = await session.get(TaskRun, run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(UTC)
            failed_run.added_count = matched
            failed_run.error_message = f"interrupted: {exc!r}"[:2000]
            await session.commit()
        raise

    finished_run = await session.get(TaskRun, run_id)
    if finished_run is not None:
        finished_run.status = "success"
        finished_run.finished_at = datetime.now(UTC)
        finished_run.added_count = matched
        finished_run.error_message = json.dumps(
            {
                "scanned": scanned,
                "matched": matched,
                "unmatched": unmatched,
                "candidates_added": candidates_added,
                "candidates_resolved": candidates_resolved,
                "reclassify": reclassify,
            },
            ensure_ascii=False,
        )
        await session.commit()

    return ClassifySummary(
        task_run_id=run_id,
        status="success",
        scanned=scanned,
        matched=matched,
        unmatched=unmatched,
        candidates_added=candidates_added,
        candidates_resolved=candidates_resolved,
        reclassify=reclassify,
    )
