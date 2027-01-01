"""指标计算与每日快照服务（DR-023）。

流程（单事务）：读数据截止日 → 聚合近 30 日产品/主题计数 → 纯函数算缺口分/分档/
信号/趋势 → 写回 cluster 表 → 按 `(scope, scope_id, snapshot_date)` upsert snapshot，
同日重跑不产生重复行。全程不调用任何大模型（AGENTS 3.6）。
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tasks import TaskRun
from app.pipeline.metrics import (
    assign_gap_grade,
    compute_cluster_gap,
    compute_gap_components,
    compute_signal_level,
    compute_trend,
)
from app.pipeline.metrics_config import MetricsConfig, get_metrics_config
from app.repositories.metrics import (
    ClusterMemberRow,
    ProductThemeRow,
    SnapshotRecord,
    count_archived_clusters,
    count_published_clusters,
    fetch_cluster_members,
    fetch_metrics_clusters,
    fetch_product_theme_rows,
    fetch_product_window_rows,
    get_data_cutoff,
    list_product_ids,
    upsert_snapshots,
)

logger = logging.getLogger(__name__)

TASK_METRICS_SNAPSHOT = "metrics_snapshot"
SOURCE_METRICS_ENGINE = "metrics_engine"
GRADE_LABELS = ("极高", "高", "中", "低", "观察")


@dataclass(slots=True)
class MetricsSummary:
    """一次 `compute_metrics` 的结果摘要（CLI 直接输出）。"""

    task_run_id: int
    status: str
    data_cutoff: date | None
    snapshot_date: date | None
    snapshots_upserted: int
    global_snapshots: int
    product_snapshots: int
    cluster_snapshots: int
    draft_clusters: int
    published_clusters: int
    skipped_archived: int
    max_gap_score: float | None
    grade_counts: dict[str, int] = field(default_factory=dict)


def _empty_grade_counts() -> dict[str, int]:
    """各缺口分档的簇数量（簇级 gap_score 分布）。"""
    return dict.fromkeys(GRADE_LABELS, 0)


async def _finish_task_run(
    session: AsyncSession,
    run_id: int,
    *,
    status: str,
    added_count: int,
    detail: dict[str, Any],
) -> None:
    """更新 task_run 状态并提交（成功或失败共用）。"""
    finished = await session.get(TaskRun, run_id)
    if finished is None:
        return
    finished.status = status
    finished.finished_at = datetime.now(UTC)
    finished.added_count = added_count
    finished.error_message = json.dumps(detail, ensure_ascii=False)[:2000]
    await session.commit()


def _build_product_snapshot(
    *,
    evidence_count_30d: int,
    negative_count_30d: int,
    sample_sufficient: bool,
    coverage_start: date | None,
    coverage_end: date | None,
    theme_rows: list[ProductThemeRow],
    cutoff: date,
    config: MetricsConfig,
) -> tuple[dict[str, Any], dict[int, float]]:
    """构造一个产品的快照 payload，并返回 `{theme_id: gap_score}` 供簇级加权使用。"""
    themes_payload: list[dict[str, Any]] = []
    gap_by_theme: dict[int, float] = {}
    for row in theme_rows:
        days_since_last = (cutoff - row.last_evidence_date).days
        comp = compute_gap_components(
            cnt_30d=row.cnt_30d,
            neg_30d=negative_count_30d,
            days_since_last=days_since_last,
            config=config,
        )
        grade = assign_gap_grade(comp.gap_score, config.grade_thresholds)
        gap_by_theme[int(row.theme_id)] = comp.gap_score
        themes_payload.append(
            {
                "theme_id": int(row.theme_id),
                "theme_code": row.theme_code,
                "theme_name": row.theme_name,
                "cnt_30d": row.cnt_30d,
                "neg_30d": negative_count_30d,
                "theme_share": comp.theme_share,
                "volume": comp.volume,
                "freshness": comp.freshness,
                "unresolved": comp.unresolved,
                "gap_raw": comp.gap_raw,
                "gap_score": comp.gap_score,
                "gap_grade": grade,
                "days_since_last": days_since_last,
                "last_evidence_date": row.last_evidence_date.isoformat(),
            }
        )
    payload: dict[str, Any] = {
        "schema_version": config.schema_version,
        "data_cutoff": cutoff.isoformat(),
        "evidence_count_30d": evidence_count_30d,
        "negative_count_30d": negative_count_30d,
        "sample_sufficient": sample_sufficient,
        "coverage_start": coverage_start.isoformat() if coverage_start else None,
        "coverage_end": coverage_end.isoformat() if coverage_end else None,
        "themes": themes_payload,
    }
    return payload, gap_by_theme


async def compute_metrics(
    session: AsyncSession,
    *,
    config: MetricsConfig | None = None,
    trace_id: str | None = None,
) -> MetricsSummary:
    """计算全部产品×主题与草稿簇的指标，写回草稿簇并 upsert 每日快照。

    已发布簇的数字在发布时冻结（cluster 列与 cluster_version 快照），每日任务不再改写；
    这样首页列表（读 cluster 列）与需求卡（读发布快照）始终一致（D17-P4）。

    参数:
        session: 异步会话（主流程单事务提交；异常回滚并将 task_run 标 failed）。
        config: 显式注入配置（测试用）；默认取 `config/metrics.yaml`。
    返回:
        MetricsSummary。
    异常:
        Exception: 处理失败时记 task_run=failed 后原样上抛。
    """
    cfg = config or get_metrics_config()
    run = TaskRun(
        task_name=TASK_METRICS_SNAPSHOT,
        source=SOURCE_METRICS_ENGINE,
        trace_id=trace_id,
        status="running",
    )
    session.add(run)
    await session.commit()
    run_id = int(run.id)

    try:
        cutoff = await get_data_cutoff(session)
        if cutoff is None:
            detail: dict[str, Any] = {
                "data_cutoff": None,
                "snapshots_upserted": 0,
                "reason": "empty",
            }
            await _finish_task_run(session, run_id, status="success", added_count=0, detail=detail)
            return MetricsSummary(
                task_run_id=run_id,
                status="success",
                data_cutoff=None,
                snapshot_date=None,
                snapshots_upserted=0,
                global_snapshots=0,
                product_snapshots=0,
                cluster_snapshots=0,
                draft_clusters=0,
                published_clusters=0,
                skipped_archived=0,
                max_gap_score=None,
                grade_counts=_empty_grade_counts(),
            )

        window_start = cutoff - timedelta(days=cfg.window_days - 1)
        recent_start = cutoff - timedelta(days=cfg.trend_window_days - 1)
        previous_end = cutoff - timedelta(days=cfg.trend_window_days)
        previous_start = cutoff - timedelta(days=2 * cfg.trend_window_days - 1)

        product_ids = await list_product_ids(session)
        window_rows = await fetch_product_window_rows(
            session,
            window_start=window_start,
            cutoff=cutoff,
            negative_max_rating=cfg.negative_max_rating,
        )
        window_by_product = {row.product_id: row for row in window_rows}
        theme_rows = await fetch_product_theme_rows(
            session,
            window_start=window_start,
            cutoff=cutoff,
            negative_max_rating=cfg.negative_max_rating,
        )
        themes_by_product: dict[int, list[ProductThemeRow]] = defaultdict(list)
        for row in theme_rows:
            themes_by_product[row.product_id].append(row)

        snapshot_records: list[SnapshotRecord] = []
        gap_lookup: dict[tuple[int, int], float] = {}
        evidence_total_30d = 0
        negative_total_30d = 0
        insufficient_products = 0

        for product_id in product_ids:
            win = window_by_product.get(product_id)
            total_30d = win.evidence_count_30d if win else 0
            neg_30d = win.negative_count_30d if win else 0
            sample_sufficient = total_30d >= cfg.min_sample_evidence
            evidence_total_30d += total_30d
            negative_total_30d += neg_30d
            if not sample_sufficient:
                insufficient_products += 1
            product_payload, product_gaps = _build_product_snapshot(
                evidence_count_30d=total_30d,
                negative_count_30d=neg_30d,
                sample_sufficient=sample_sufficient,
                coverage_start=win.coverage_start if win else None,
                coverage_end=win.coverage_end if win else None,
                theme_rows=themes_by_product.get(product_id, []),
                cutoff=cutoff,
                config=cfg,
            )
            for theme_id, score in product_gaps.items():
                gap_lookup[(product_id, theme_id)] = score
            snapshot_records.append(
                SnapshotRecord(
                    scope="product",
                    scope_id=product_id,
                    snapshot_date=cutoff,
                    metrics=product_payload,
                )
            )

        metrics_clusters = await fetch_metrics_clusters(session)
        member_rows = await fetch_cluster_members(session)
        members_by_cluster: dict[int, list[ClusterMemberRow]] = defaultdict(list)
        for member in member_rows:
            members_by_cluster[member.cluster_id].append(member)

        draft_clusters = len(metrics_clusters)
        published_clusters = await count_published_clusters(session)
        skipped_archived = await count_archived_clusters(session)

        global_payload: dict[str, Any] = {
            "schema_version": cfg.schema_version,
            "data_cutoff": cutoff.isoformat(),
            "evidence_count_30d": evidence_total_30d,
            "negative_count_30d": negative_total_30d,
            "product_count": len(product_ids),
            "sample_insufficient_products": insufficient_products,
            "draft_cluster_count": draft_clusters,
            "published_cluster_count": published_clusters,
        }
        snapshot_records.append(
            SnapshotRecord(
                scope="global",
                scope_id=None,
                snapshot_date=cutoff,
                metrics=global_payload,
            )
        )

        grade_counts = _empty_grade_counts()
        max_gap_score: float | None = None
        for cluster in metrics_clusters:
            members = members_by_cluster.get(cluster.id, [])
            evidence_count = len(members)
            weights = Counter(member.product_id for member in members)
            product_count = len(weights)
            coverage_start = min((m.review_date for m in members), default=None)
            coverage_end = max((m.review_date for m in members), default=None)

            product_scores: list[tuple[float, int]] = []
            products_payload: list[dict[str, Any]] = []
            if cluster.theme_id is not None:
                for pid in sorted(weights):
                    weight = weights[pid]
                    score = gap_lookup.get((pid, int(cluster.theme_id)), 0.0)
                    product_scores.append((score, weight))
                    products_payload.append(
                        {"product_id": pid, "gap_score": score, "evidence_count": weight}
                    )
                cluster_gap = compute_cluster_gap(product_scores)
            else:
                cluster_gap = None

            gap_grade = assign_gap_grade(cluster_gap, cfg.grade_thresholds)
            signal_level = compute_signal_level(evidence_count, product_count, cfg.signal)
            recent_count = sum(1 for m in members if recent_start <= m.review_date <= cutoff)
            previous_count = sum(
                1 for m in members if previous_start <= m.review_date <= previous_end
            )
            trend_calc = compute_trend(recent_count, previous_count, cfg)

            cluster.gap_score = Decimal(str(cluster_gap)) if cluster_gap is not None else None
            cluster.signal_level = signal_level
            cluster.trend = trend_calc.trend
            cluster.evidence_count = evidence_count
            cluster.product_count = product_count
            cluster.coverage_start = coverage_start
            cluster.coverage_end = coverage_end

            if gap_grade is not None and cluster_gap is not None:
                grade_counts[gap_grade] += 1
                if max_gap_score is None or cluster_gap > max_gap_score:
                    max_gap_score = cluster_gap

            cluster_payload: dict[str, Any] = {
                "schema_version": cfg.schema_version,
                "data_cutoff": cutoff.isoformat(),
                "gap_score": cluster_gap,
                "gap_grade": gap_grade,
                "signal_level": signal_level,
                "trend": trend_calc.trend,
                "recent_7d": recent_count,
                "previous_7d": previous_count,
                "trend_change_rate": trend_calc.change_rate,
                "evidence_count": evidence_count,
                "product_count": product_count,
                "coverage_start": coverage_start.isoformat() if coverage_start else None,
                "coverage_end": coverage_end.isoformat() if coverage_end else None,
                "theme_id": int(cluster.theme_id) if cluster.theme_id is not None else None,
                "products": products_payload,
            }
            snapshot_records.append(
                SnapshotRecord(
                    scope="cluster",
                    scope_id=int(cluster.id),
                    snapshot_date=cutoff,
                    metrics=cluster_payload,
                )
            )

        upserted = await upsert_snapshots(session, snapshot_records)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.warning("compute_metrics failed: %s", exc)
        failed_run = await session.get(TaskRun, run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(UTC)
            failed_run.error_message = f"interrupted: {exc!r}"[:2000]
            await session.commit()
        raise

    detail = {
        "data_cutoff": cutoff.isoformat(),
        "snapshots_upserted": upserted,
        "global_snapshots": 1,
        "product_snapshots": len(product_ids),
        "cluster_snapshots": len(metrics_clusters),
        "draft_clusters": draft_clusters,
        "published_clusters": published_clusters,
        "skipped_archived": skipped_archived,
        "max_gap_score": max_gap_score,
        "grade_counts": grade_counts,
    }
    await _finish_task_run(session, run_id, status="success", added_count=upserted, detail=detail)

    return MetricsSummary(
        task_run_id=run_id,
        status="success",
        data_cutoff=cutoff,
        snapshot_date=cutoff,
        snapshots_upserted=upserted,
        global_snapshots=1,
        product_snapshots=len(product_ids),
        cluster_snapshots=len(metrics_clusters),
        draft_clusters=draft_clusters,
        published_clusters=published_clusters,
        skipped_archived=skipped_archived,
        max_gap_score=max_gap_score,
        grade_counts=grade_counts,
    )
