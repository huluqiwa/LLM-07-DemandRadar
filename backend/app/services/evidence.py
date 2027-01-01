"""证据管线服务：raw_review → evidence（清洗去重入库）与待处理向量补齐（DR-013）。

两步分离是 GWT-3 / GWT-4 的落点：
- `normalize_pending`：纯规则把未加工的 `raw_review` 写成 `evidence`（`embedding` 先留 NULL）；
- `embed_pending`：只对 `embedding IS NULL` 的 evidence 分批调 bge-m3；
  嵌入不可用时保留证据、任务标 degraded 并报告待嵌入条数（"待处理队列"就是 `embedding IS NULL`）。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import APPSTORE_REVIEW_SOURCE
from app.config import get_settings
from app.embedding import MAX_BATCH_SIZE, Embedder, EmbeddingError
from app.models.catalog import Evidence, Product, RawReview
from app.models.tasks import TaskRun
from app.pipeline.config import EvidenceConfig, get_evidence_config
from app.pipeline.normalize import build_evidence_values
from app.repositories.evidence import insert_evidence

logger = logging.getLogger(__name__)

TASK_NORMALIZE = "normalize_evidence"
TASK_EMBED = "embed_pending"
EMBED_SOURCE = "embedding"


@dataclass(slots=True)
class NormalizeSummary:
    """一次 normalize 的结果摘要（CLI 输出与测试断言共用）。"""

    task_run_id: int
    status: str
    scanned: int
    created: int
    merged_duplicates: int
    skipped: int


@dataclass(slots=True)
class EmbedSummary:
    """一次 embed_pending 的结果摘要。`pending` 为本次结束后仍缺向量的条数。"""

    task_run_id: int
    status: str
    embedded: int
    pending: int
    batches_failed: int = 0


async def _normalize_raw_rows(
    session: AsyncSession,
    rows: list[Any],
    *,
    cfg: EvidenceConfig,
    tz: str,
    country: str,
) -> tuple[int, int, int, int]:
    """清洗去重一批 raw_review 行，返回 (scanned, created, merged, skipped)。"""
    scanned = created = merged = skipped = 0
    for raw, track_id in rows:
        scanned += 1
        env = str(getattr(raw, "env", "live") or "live")
        values = build_evidence_values(
            product_id=raw.product_id,
            track_id=int(track_id),
            source_ref=raw.source_ref,
            payload=raw.payload,
            tz_name=tz,
            country=country,
            body_max_chars=cfg.body_max_chars,
            summary_max_chars=cfg.summary_max_chars,
            env=env,
        )
        if values is None:
            skipped += 1
            logger.warning(
                "normalize skipped unusable raw_review: id=%s product_id=%s source_ref=%s",
                raw.id,
                raw.product_id,
                raw.source_ref,
            )
            continue
        _, is_new = await insert_evidence(session, **values)
        if is_new:
            created += 1
        else:
            merged += 1
    return scanned, created, merged, skipped


async def normalize_pending(
    session: AsyncSession,
    *,
    limits: EvidenceConfig | None = None,
    tz_name: str | None = None,
    country: str = "cn",
    limit: int | None = None,
    trace_id: str | None = None,
) -> NormalizeSummary:
    """把尚未加工的 `raw_review` 清洗、去重并写入 `evidence`（不调嵌入）。

    待加工集合：`raw_review` 中不存在同 `(product_id, source_ref)` 的 `evidence` 行。
    同一评论被多次抓取（`source_ref` 不同但产品/作者/日期/正文相同）由 `dedup_hash` 唯一约束合并，
    计入 `merged_duplicates`。evidence.env 透传 raw_review.env（live/backfill）。

    参数:
        session: 异步数据库会话（函数结束时 commit）。
        limits: 阈值覆盖（测试用）；默认读 `config/evidence.yaml`。
        tz_name: 业务时区名；默认取 `.env` 的 `TZ`。
        country: 商店国家码（source_url 回退用）。
        limit: 本次最多扫描多少条 raw_review（None 表示不限）。
    返回:
        NormalizeSummary。
    异常:
        Exception: 处理中被打断时先把 task_run 标 failed 再原样抛出。
    """
    cfg = limits or get_evidence_config()
    tz = tz_name or get_settings().tz
    already = exists(
        select(Evidence.id).where(
            Evidence.product_id == RawReview.product_id,
            Evidence.source_ref == RawReview.source_ref,
        )
    )
    stmt = (
        select(RawReview, Product.itunes_track_id)
        .join(Product, Product.id == RawReview.product_id)
        .where(~already)
        .order_by(RawReview.id)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = list((await session.execute(stmt)).all())

    run = TaskRun(
        task_name=TASK_NORMALIZE,
        source=APPSTORE_REVIEW_SOURCE,
        trace_id=trace_id,
        status="running",
    )
    session.add(run)
    await session.flush()
    run_id = run.id

    try:
        scanned, created, merged, skipped = await _normalize_raw_rows(
            session, rows, cfg=cfg, tz=tz, country=country
        )
    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.added_count = 0
        run.error_message = f"interrupted: {exc!r}"[:2000]
        await session.commit()
        raise

    run.status = "success"
    run.finished_at = datetime.now(UTC)
    run.added_count = created
    run.error_message = json.dumps(
        {"scanned": scanned, "created": created, "merged_duplicates": merged, "skipped": skipped},
        ensure_ascii=False,
    )
    await session.commit()

    return NormalizeSummary(
        task_run_id=run_id,
        status="success",
        scanned=scanned,
        created=created,
        merged_duplicates=merged,
        skipped=skipped,
    )


async def normalize_raw_ids(
    session: AsyncSession,
    raw_ids: Sequence[int],
    *,
    env: str = "live",
    limits: EvidenceConfig | None = None,
    tz_name: str | None = None,
    country: str = "cn",
) -> NormalizeSummary:
    """只归一化指定 env 的 raw_review 行（不创建额外 task_run）。

    采集目录单产品补采用 env='live'；DR-045 回填继续用 env='backfill' 包装。
    """
    if env not in ("live", "backfill"):
        raise ValueError("env 必须为 live 或 backfill")
    if not raw_ids:
        return NormalizeSummary(
            task_run_id=0, status="success", scanned=0, created=0, merged_duplicates=0, skipped=0
        )
    cfg = limits or get_evidence_config()
    tz = tz_name or get_settings().tz
    stmt = (
        select(RawReview, Product.itunes_track_id)
        .join(Product, Product.id == RawReview.product_id)
        .where(RawReview.id.in_(list(raw_ids)), RawReview.env == env)
        .order_by(RawReview.id)
    )
    rows = list((await session.execute(stmt)).all())
    scanned, created, merged, skipped = await _normalize_raw_rows(
        session, rows, cfg=cfg, tz=tz, country=country
    )
    await session.commit()
    return NormalizeSummary(
        task_run_id=0,
        status="success",
        scanned=scanned,
        created=created,
        merged_duplicates=merged,
        skipped=skipped,
    )


async def normalize_backfill_raw_ids(
    session: AsyncSession,
    raw_ids: Sequence[int],
    *,
    limits: EvidenceConfig | None = None,
    tz_name: str | None = None,
    country: str = "cn",
) -> NormalizeSummary:
    """只归一化指定 backfill raw_review 行（DR-045 兼容入口）。"""
    return await normalize_raw_ids(
        session,
        raw_ids,
        env="backfill",
        limits=limits,
        tz_name=tz_name,
        country=country,
    )


async def embed_pending(
    session: AsyncSession,
    embedder: Embedder,
    *,
    batch_size: int | None = None,
    max_chars: int | None = None,
    limit: int | None = None,
    trace_id: str | None = None,
) -> EmbedSummary:
    """为 `embedding IS NULL` 的 evidence 补向量；已有向量的行不会被选中。

    参数:
        session: 异步数据库会话（每批成功后 commit，部分完成也保留）。
        embedder: 实现了 `Embedder` 协议的嵌入器（真实客户端或测试假实现）。
        batch_size: 单批条数；默认取 `.env` 的 `BGE_M3_BATCH_SIZE`，必须 1..8。
        max_chars: 送入嵌入的正文截断；默认取 `config/evidence.yaml` 的 `embed_max_chars`。
        limit: 本次最多处理多少条待嵌入行（None 表示不限）。
    返回:
        EmbedSummary。服务不可用时 `status='degraded'`、`pending` 为剩余缺向量条数。
    异常:
        ValueError: 批大小越界。
        Exception: 非嵌入类异常（调用方 bug / 数据库错误）先标 failed 再原样抛出。
    """
    cfg = get_evidence_config()
    batch = batch_size if batch_size is not None else get_settings().bge_m3_batch_size
    if not 1 <= batch <= MAX_BATCH_SIZE:
        raise ValueError(f"嵌入批大小必须在 1..{MAX_BATCH_SIZE} 之间，收到 {batch}")
    text_limit = max_chars if max_chars is not None else cfg.embed_max_chars

    stmt = select(Evidence).where(Evidence.embedding.is_(None)).order_by(Evidence.id)
    if limit is not None:
        stmt = stmt.limit(limit)
    pending_rows = list((await session.execute(stmt)).scalars().all())

    run = TaskRun(task_name=TASK_EMBED, source=EMBED_SOURCE, trace_id=trace_id, status="running")
    session.add(run)
    await session.flush()
    run_id = run.id

    embedded = 0
    batches_failed = 0
    try:
        for start in range(0, len(pending_rows), batch):
            chunk = pending_rows[start : start + batch]
            texts = [row.body[:text_limit] for row in chunk]
            try:
                vectors = await embedder.embed(texts)
            except EmbeddingError as exc:
                batches_failed += 1
                logger.warning("embed_pending degraded: %s (remaining rows stay NULL)", exc)
                break
            if len(vectors) != len(chunk):
                raise EmbeddingError(
                    f"embedder returned {len(vectors)} vectors for {len(chunk)} texts"
                )
            for row, vector in zip(chunk, vectors, strict=True):
                row.embedding = list(vector)
            await session.commit()
            embedded += len(chunk)
    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.added_count = embedded
        run.error_message = f"interrupted: {exc!r}"[:2000]
        await session.commit()
        raise

    remaining = int(
        (
            await session.execute(
                select(func.count()).select_from(Evidence).where(Evidence.embedding.is_(None))
            )
        ).scalar_one()
    )
    status = "degraded" if batches_failed else "success"
    run.status = status
    run.finished_at = datetime.now(UTC)
    run.added_count = embedded
    run.error_message = (
        json.dumps({"pending_embedding": remaining}, ensure_ascii=False) if batches_failed else None
    )
    await session.commit()

    return EmbedSummary(
        task_run_id=run_id,
        status=status,
        embedded=embedded,
        pending=remaining,
        batches_failed=batches_failed,
    )
