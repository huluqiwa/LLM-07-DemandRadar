"""DR-023 指标计算与每日快照的真库集成测试。

覆盖 GWT-1 ~ GWT-5：产品×主题缺口分、样本不足标记、信号/趋势/加权、同日 upsert、
纯 SQL 复算与无模型调用；另含发布排序查询与 CLI。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.catalog import Category, Evidence, Product
from app.models.metrics import Snapshot
from app.models.tasks import TaskRun
from app.models.theme import Cluster, ClusterEvidence, Theme
from app.pipeline.metrics import (
    assign_gap_grade,
    compute_cluster_gap,
    compute_gap_components,
)
from app.pipeline.metrics_config import get_metrics_config
from app.repositories.clusters import list_published_clusters
from app.services.metrics import TASK_METRICS_SNAPSHOT, compute_metrics

D = date(2026, 12, 22)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE snapshot, cluster_version, cluster_evidence, cluster, "
                    "theme_candidate, raw_review, evidence, product, category, theme, "
                    "task_state, task_run RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def session(migrated_db: str):
    """每个用例一个干净库 + 独立会话。"""
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            yield s
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


async def _add_category(session: AsyncSession, code: str = "accounting") -> Category:
    category = Category(code=code, name="记账")
    session.add(category)
    await session.flush()
    return category


async def _add_product(
    session: AsyncSession, track_id: int, category_id: int | None, name: str = "测试产品"
) -> Product:
    product = Product(itunes_track_id=track_id, name=name, category_id=category_id)
    session.add(product)
    await session.flush()
    return product


async def _add_theme(session: AsyncSession, code: str = "ads_wall") -> Theme:
    theme = Theme(
        code=code, name="开屏广告与会员墙", keywords=["广告"], priority=90, is_active=True
    )
    session.add(theme)
    await session.flush()
    return theme


async def _add_evidence(
    session: AsyncSession,
    product_id: int,
    ref: str,
    *,
    rating: int | None = 1,
    review_date: date = D,
    theme_id: int | None = None,
) -> Evidence:
    ev = Evidence(
        product_id=product_id,
        source="appstore_review",
        channel="app_store",
        source_ref=ref,
        source_url=f"https://example.com/{ref}",
        body=f"评论正文 {ref}",
        summary_60=f"摘要 {ref}",
        rating=rating,
        review_date=review_date,
        theme_id=theme_id,
        dedup_hash=hashlib.sha256(ref.encode()).hexdigest(),
        env="live",
    )
    session.add(ev)
    await session.flush()
    return ev


async def _add_cluster(
    session: AsyncSession,
    *,
    title: str,
    status: str,
    category_id: int,
    theme_id: int,
    evidences: list[Evidence],
    updated_at: datetime | None = None,
    gap_score: Decimal | None = None,
) -> Cluster:
    cluster = Cluster(
        title=title,
        category_id=category_id,
        theme_id=theme_id,
        status=status,
        version=0,
        evidence_count=len(evidences),
        product_count=len({int(e.product_id) for e in evidences}),
        coverage_start=min((e.review_date for e in evidences), default=None),
        coverage_end=max((e.review_date for e in evidences), default=None),
        gap_score=gap_score,
    )
    if updated_at is not None:
        cluster.updated_at = updated_at
    session.add(cluster)
    await session.flush()
    session.add_all(
        [ClusterEvidence(cluster_id=int(cluster.id), evidence_id=int(e.id)) for e in evidences]
    )
    await session.flush()
    return cluster


async def _snapshots(session: AsyncSession) -> list[Snapshot]:
    return list((await session.execute(select(Snapshot).order_by(Snapshot.id))).scalars().all())


async def test_gwt1_product_theme_gap_score_in_snapshot(session: AsyncSession) -> None:
    """GWT-1：近 30 日 100 条差评、主题 t 占 20 条、最后一条当天 -> gap_score≈8.81。"""
    category = await _add_category(session)
    product = await _add_product(session, 9001, int(category.id))
    theme = await _add_theme(session)
    # 20 条主题 t 差评：1 条在 D（距今天 0 天），19 条在 D-5；80 条未归类差评在 D-20。
    await _add_evidence(session, int(product.id), "t-last", review_date=D, theme_id=int(theme.id))
    for i in range(19):
        await _add_evidence(
            session,
            int(product.id),
            f"t-{i}",
            review_date=D - timedelta(days=5),
            theme_id=int(theme.id),
        )
    for i in range(80):
        await _add_evidence(
            session,
            int(product.id),
            f"other-{i}",
            review_date=D - timedelta(days=20),
            theme_id=None,
        )
    await session.commit()

    summary = await compute_metrics(session)
    assert summary.status == "success"
    assert summary.data_cutoff == D and summary.snapshot_date == D
    assert summary.snapshots_upserted == 2  # global + product（无簇）
    assert summary.product_snapshots == 1 and summary.global_snapshots == 1

    rows = await _snapshots(session)
    product_snap = next(r for r in rows if r.scope == "product")
    metrics = product_snap.metrics
    assert metrics["data_cutoff"] == "2026-12-22"
    assert metrics["evidence_count_30d"] == 100
    assert metrics["negative_count_30d"] == 100
    assert metrics["sample_sufficient"] is True
    assert metrics["coverage_start"] == "2026-12-02"
    assert metrics["coverage_end"] == "2026-12-22"
    assert len(metrics["themes"]) == 1
    t = metrics["themes"][0]
    assert t["theme_id"] == int(theme.id) and t["cnt_30d"] == 20
    assert t["theme_share"] == pytest.approx(0.2)
    assert t["volume"] == pytest.approx(0.440740, abs=1e-5)
    assert t["freshness"] == pytest.approx(1.0)
    assert t["gap_raw"] == pytest.approx(0.088148, abs=1e-5)
    assert t["gap_score"] == pytest.approx(8.81, abs=0.01)
    assert t["gap_grade"] == "观察"
    assert t["days_since_last"] == 0

    global_snap = next(r for r in rows if r.scope == "global")
    assert global_snap.scope_id is None
    assert global_snap.metrics["negative_count_30d"] == 100
    assert global_snap.metrics["product_count"] == 1


async def test_gwt2_sample_insufficient_flag(session: AsyncSession) -> None:
    """GWT-2：近 30 日仅 12 条证据 -> sample_sufficient=false，汇总计入样本不足数。"""
    category = await _add_category(session)
    product = await _add_product(session, 9002, int(category.id))
    theme = await _add_theme(session)
    for i in range(12):
        await _add_evidence(
            session,
            int(product.id),
            f"few-{i}",
            review_date=D - timedelta(days=i % 5),
            theme_id=int(theme.id),
        )
    await session.commit()

    summary = await compute_metrics(session)
    assert summary.snapshots_upserted == 2
    rows = await _snapshots(session)
    product_metrics = next(r.metrics for r in rows if r.scope == "product")
    assert product_metrics["evidence_count_30d"] == 12
    assert product_metrics["sample_sufficient"] is False
    assert product_metrics["themes"][0]["gap_score"] > 0  # 不足样本仍算出参考分，但被标记
    assert product_metrics["themes"][0]["gap_grade"] is not None

    global_metrics = next(r.metrics for r in rows if r.scope == "global")
    assert global_metrics["sample_insufficient_products"] == 1


async def test_cluster_metrics_signal_gap_trend_and_visibility(session: AsyncSession) -> None:
    """簇级：GWT-3 信号 A/B/C、加权缺口分、趋势下滑、归档跳过、草稿前台不可见。"""
    cfg = get_metrics_config()
    category = await _add_category(session)
    theme = await _add_theme(session)

    p1 = await _add_product(session, 9101, int(category.id), "p1")
    p2 = await _add_product(session, 9102, int(category.id), "p2")
    p3 = await _add_product(session, 9103, int(category.id), "p3")
    p4 = await _add_product(session, 9104, int(category.id), "p4")
    p5 = await _add_product(session, 9105, int(category.id), "p5")
    p6 = await _add_product(session, 9106, int(category.id), "p6")
    p7 = await _add_product(session, 9107, int(category.id), "p7")

    ev_p1 = [
        await _add_evidence(session, int(p1.id), f"p1-{i}", review_date=dt, theme_id=int(theme.id))
        for i, dt in enumerate(
            [
                D,
                D,
                D - timedelta(days=10),
                D - timedelta(days=10),
                D - timedelta(days=11),
                D - timedelta(days=11),
            ]
        )
    ]
    ev_p2 = [
        await _add_evidence(
            session,
            int(p2.id),
            f"p2-{i}",
            review_date=D - timedelta(days=1),
            theme_id=int(theme.id),
        )
        for i in range(2)
    ]
    ev_p3 = [
        await _add_evidence(
            session,
            int(p3.id),
            f"p3-{i}",
            review_date=D - timedelta(days=10),
            theme_id=int(theme.id),
        )
        for i in range(2)
    ]
    c1 = await _add_cluster(
        session,
        title="A 档草稿簇",
        status="draft",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=ev_p1 + ev_p2 + ev_p3,
    )

    ev_p4 = [
        await _add_evidence(
            session,
            int(p4.id),
            f"p4-{i}",
            review_date=D - timedelta(days=1),
            theme_id=int(theme.id),
        )
        for i in range(4)
    ]
    ev_p5 = [
        await _add_evidence(
            session,
            int(p5.id),
            f"p5-{i}",
            review_date=D - timedelta(days=1),
            theme_id=int(theme.id),
        )
        for i in range(4)
    ]
    c2 = await _add_cluster(
        session,
        title="B 档已发布簇",
        status="published",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=ev_p4 + ev_p5,
        gap_score=Decimal("55.00"),
    )
    # 已发布簇的数字在发布时冻结：给所有数值列预置与“现场重算”不同的哨兵值，
    # 计算后必须逐列原样保留
    c2.signal_level = "A"
    c2.trend = "up"
    c2.evidence_count = 999
    c2.product_count = 9
    c2.coverage_start = date(2020, 1, 1)
    c2.coverage_end = date(2020, 1, 2)

    ev_p6 = [
        await _add_evidence(
            session,
            int(p6.id),
            f"p6-{i}",
            review_date=D - timedelta(days=1),
            theme_id=int(theme.id),
        )
        for i in range(4)
    ]
    c3 = await _add_cluster(
        session,
        title="C 档草稿簇",
        status="draft",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=ev_p6,
    )

    ev_p7 = [
        await _add_evidence(
            session,
            int(p7.id),
            f"p7-{i}",
            review_date=D - timedelta(days=1),
            theme_id=int(theme.id),
        )
        for i in range(3)
    ]
    c4 = await _add_cluster(
        session,
        title="已归档簇",
        status="archived",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=ev_p7,
    )
    await session.commit()

    summary = await compute_metrics(session)
    assert summary.status == "success"
    assert summary.draft_clusters == 2 and summary.published_clusters == 1
    # 只改写草稿簇并只为草稿簇写簇级快照（c1 / c3）；已发布簇 c2 不再被每日任务改写（D17-P4）
    assert summary.skipped_archived == 1 and summary.cluster_snapshots == 2
    assert summary.product_snapshots == 7 and summary.global_snapshots == 1
    assert summary.snapshots_upserted == 1 + 7 + 2
    assert sum(summary.grade_counts.values()) == 2

    ids = [int(c1.id), int(c2.id), int(c3.id), int(c4.id)]
    clusters = {
        int(c.id): c
        for c in (await session.execute(select(Cluster).where(Cluster.id.in_(ids)))).scalars().all()
    }
    assert clusters[int(c1.id)].signal_level == "A"
    # 已发布簇 c2 的数字保持发布时冻结的值，不被现场重算覆盖（逐列哨兵值）
    assert clusters[int(c2.id)].signal_level == "A"
    assert clusters[int(c2.id)].gap_score == Decimal("55.00")
    assert clusters[int(c2.id)].trend == "up"
    assert clusters[int(c2.id)].evidence_count == 999
    assert clusters[int(c2.id)].product_count == 9
    assert clusters[int(c2.id)].coverage_start == date(2020, 1, 1)
    assert clusters[int(c2.id)].coverage_end == date(2020, 1, 2)
    assert clusters[int(c3.id)].signal_level == "C"
    assert clusters[int(c4.id)].signal_level is None  # 归档簇未被计算
    assert clusters[int(c4.id)].gap_score is None
    assert clusters[int(c1.id)].trend == "down"

    # 加权缺口分期望值由纯函数同口径计算
    g1 = compute_gap_components(6, 6, 0, cfg).gap_score
    g2 = compute_gap_components(2, 2, 1, cfg).gap_score
    g3 = compute_gap_components(2, 2, 10, cfg).gap_score
    expected_c1 = compute_cluster_gap([(g1, 6), (g2, 2), (g3, 2)])
    assert expected_c1 is not None
    assert clusters[int(c1.id)].gap_score == Decimal(str(expected_c1))
    assert clusters[int(c1.id)].evidence_count == 10
    assert clusters[int(c1.id)].product_count == 3

    rows = await _snapshots(session)
    cluster_rows = {int(r.scope_id): r for r in rows if r.scope == "cluster"}
    assert set(cluster_rows) == {int(c1.id), int(c3.id)}
    assert int(c4.id) not in cluster_rows
    # 分档统计与最高分也只统计草稿簇
    draft_grades = {
        assign_gap_grade(cluster_rows[int(c1.id)].metrics["gap_score"], cfg.grade_thresholds),
        assign_gap_grade(cluster_rows[int(c3.id)].metrics["gap_score"], cfg.grade_thresholds),
    }
    assert {name for name, count in summary.grade_counts.items() if count} == draft_grades
    assert summary.max_gap_score == pytest.approx(
        max(
            cluster_rows[int(c1.id)].metrics["gap_score"],
            cluster_rows[int(c3.id)].metrics["gap_score"],
        )
    )
    m1 = cluster_rows[int(c1.id)].metrics
    assert m1["gap_score"] == pytest.approx(expected_c1)
    assert m1["gap_grade"] == assign_gap_grade(expected_c1, cfg.grade_thresholds)
    assert m1["signal_level"] == "A"
    assert m1["trend"] == "down"
    assert m1["recent_7d"] == 4 and m1["previous_7d"] == 6
    assert m1["trend_change_rate"] == pytest.approx(-1 / 3)
    assert len(m1["products"]) == 3
    assert m1["coverage_start"] == "2026-12-11" and m1["coverage_end"] == "2026-12-22"

    # 前台只读入口只返回已发布的 c2（读的是发布时冻结的列，与需求卡快照同源）；草稿与归档不可见
    published = await list_published_clusters(session)
    assert [int(c.id) for c in published] == [int(c2.id)]
    assert published[0].signal_level == "A"
    assert published[0].trend == "up"
    assert published[0].evidence_count == 999


async def test_gwt4_same_day_rerun_upserts_without_duplicates(session: AsyncSession) -> None:
    """GWT-4：同日重跑 upsert，不产生重复行（含 global 的 NULL scope_id），值更新为最新。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    product = await _add_product(session, 9201, int(category.id))
    ev1 = await _add_evidence(
        session, int(product.id), "up-1", review_date=D, theme_id=int(theme.id)
    )
    cluster = await _add_cluster(
        session,
        title="upsert 测试簇",
        status="draft",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=[ev1],
    )
    await session.commit()

    first = await compute_metrics(session)
    assert first.snapshots_upserted == 3  # global + product + cluster
    assert len(await _snapshots(session)) == 3

    ev2 = await _add_evidence(
        session, int(product.id), "up-2", review_date=D, theme_id=int(theme.id)
    )
    session.add(ClusterEvidence(cluster_id=int(cluster.id), evidence_id=int(ev2.id)))
    await session.commit()

    second = await compute_metrics(session)
    assert second.snapshots_upserted == 3
    rows = await _snapshots(session)
    assert len(rows) == 3
    assert sum(1 for r in rows if r.scope == "global") == 1
    assert sum(1 for r in rows if r.scope == "product") == 1
    assert sum(1 for r in rows if r.scope == "cluster") == 1

    prod_metrics = next(r.metrics for r in rows if r.scope == "product")
    assert prod_metrics["evidence_count_30d"] == 2
    assert prod_metrics["negative_count_30d"] == 2
    cluster_metrics = next(r.metrics for r in rows if r.scope == "cluster")
    assert cluster_metrics["evidence_count"] == 2

    runs = (
        (
            await session.execute(
                select(TaskRun)
                .where(TaskRun.task_name == TASK_METRICS_SNAPSHOT)
                .order_by(TaskRun.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 2 and all(r.status == "success" for r in runs)
    assert runs[0].added_count == 3 and runs[1].added_count == 3


async def test_gwt5_pure_sql_recheck_matches_and_no_llm_calls(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GWT-5：纯 SQL 复算与服务写入逐项一致；流程不调用模型、不写 LLM 日志。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    import app.llm as llm_module

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("指标计算不允许调用大模型")

    monkeypatch.setattr(llm_module, "create_llm_client", _boom)

    category = await _add_category(session)
    theme = await _add_theme(session)
    p1 = await _add_product(session, 9301, int(category.id), "sql-p1")
    p2 = await _add_product(session, 9302, int(category.id), "sql-p2")
    evs = []
    for i in range(3):
        evs.append(
            await _add_evidence(
                session, int(p1.id), f"sql-p1-{i}", review_date=D, theme_id=int(theme.id)
            )
        )
    for i in range(2):
        evs.append(
            await _add_evidence(
                session, int(p2.id), f"sql-p2-{i}", review_date=D, theme_id=int(theme.id)
            )
        )
    cluster = await _add_cluster(
        session,
        title="SQL 复算簇",
        status="draft",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=evs,
    )
    # 再放一个已发布簇：每日任务与复算 SQL 都不应再碰已发布簇
    p3 = await _add_product(session, 9303, int(category.id), "sql-p3")
    pub_ev = await _add_evidence(
        session, int(p3.id), "sql-pub-0", review_date=D, theme_id=int(theme.id)
    )
    published_cluster = await _add_cluster(
        session,
        title="SQL 复算已发布簇",
        status="published",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=[pub_ev],
    )
    await session.commit()

    await compute_metrics(session)

    rows = await _snapshots(session)
    expected: dict[tuple[str, int, int], Decimal] = {}
    for snap in rows:
        if snap.scope == "product":
            for t in snap.metrics["themes"]:
                expected[("product", int(snap.scope_id), int(t["theme_id"]))] = Decimal(
                    str(t["gap_score"])
                )
        elif snap.scope == "cluster" and snap.metrics["gap_score"] is not None:
            expected[("cluster", int(snap.scope_id), int(snap.metrics["theme_id"]))] = Decimal(
                str(snap.metrics["gap_score"])
            )

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "recheck_metrics.sql"
    sql = script_path.read_text(encoding="utf-8")
    result = (await session.execute(text(sql))).all()
    actual = {(str(r[0]), int(r[1]), int(r[2])): Decimal(str(r[3])) for r in result}
    assert actual == expected
    assert actual[("cluster", int(cluster.id), int(theme.id))] == Decimal("18.40")
    assert ("cluster", int(published_cluster.id), int(theme.id)) not in actual
    assert not (tmp_path / "logs" / "llm_calls.jsonl").exists()
    # SQL 复算结果与 cluster 表写回值一致
    cluster_id = int(cluster.id)
    saved = await session.get(Cluster, cluster_id)
    assert saved is not None and saved.gap_score == Decimal("18.40")


async def test_published_cluster_order_and_draft_exclusion(session: AsyncSession) -> None:
    """首页排序：gap_score desc → evidence_count desc → updated_at desc；只 retained published。"""
    base = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    category = await _add_category(session)
    theme = await _add_theme(session)

    def mk(title: str, status: str, gap: str, ev_count: int, offset_min: int) -> Cluster:
        return Cluster(
            title=title,
            category_id=int(category.id),
            theme_id=int(theme.id),
            status=status,
            version=0,
            gap_score=Decimal(gap),
            evidence_count=ev_count,
            product_count=1,
            updated_at=base + timedelta(minutes=offset_min),
        )

    c_low = mk("低分", "published", "50.00", 100, 0)
    c_high_old = mk("高分少证据", "published", "70.00", 5, 0)
    c_high_many_old = mk("高分多证据旧", "published", "70.00", 10, 0)
    c_high_many_new = mk("高分多证据新", "published", "70.00", 10, 5)
    c_draft = mk("草稿高分", "draft", "99.00", 999, 10)
    c_archived = mk("归档高分", "archived", "99.00", 999, 10)
    session.add_all([c_low, c_high_old, c_high_many_old, c_high_many_new, c_draft, c_archived])
    await session.commit()

    ordered = await list_published_clusters(session)
    assert [c.title for c in ordered] == [
        "高分多证据新",
        "高分多证据旧",
        "高分少证据",
        "低分",
    ]
    assert all(c.status == "published" for c in ordered)


async def test_empty_db_is_success_noop(session: AsyncSession) -> None:
    """空库：任务成功、不写快照、不报错。"""
    summary = await compute_metrics(session)
    assert summary.status == "success"
    assert summary.data_cutoff is None and summary.snapshot_date is None
    assert summary.snapshots_upserted == 0
    assert await _snapshots(session) == []
    run = (
        await session.execute(select(TaskRun).where(TaskRun.task_name == TASK_METRICS_SNAPSHOT))
    ).scalar_one()
    assert run.status == "success" and run.added_count == 0


async def test_failure_rolls_back_and_marks_task_failed(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """计算中途异常：回滚不写快照/cluster 更新，task_run 标 failed。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    product = await _add_product(session, 9501, int(category.id))
    ev = await _add_evidence(
        session, int(product.id), "fail-1", review_date=D, theme_id=int(theme.id)
    )
    cluster = await _add_cluster(
        session,
        title="失败回滚簇",
        status="draft",
        category_id=int(category.id),
        theme_id=int(theme.id),
        evidences=[ev],
    )
    cluster_id = int(cluster.id)
    await session.commit()

    import app.services.metrics as metrics_service

    async def _boom(_session: AsyncSession) -> list[int]:
        raise RuntimeError("模拟聚合失败")

    monkeypatch.setattr(metrics_service, "list_product_ids", _boom)
    with pytest.raises(RuntimeError, match="模拟聚合失败"):
        await compute_metrics(session)

    assert await _snapshots(session) == []
    saved = await session.get(Cluster, cluster_id)
    assert saved is not None and saved.gap_score is None and saved.signal_level is None
    runs = (
        (
            await session.execute(
                select(TaskRun)
                .where(TaskRun.task_name == TASK_METRICS_SNAPSHOT)
                .order_by(TaskRun.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 1 and runs[0].status == "failed"
    assert runs[0].error_message is not None and "模拟聚合失败" in runs[0].error_message


def test_cli_metrics_compute(migrated_db: str, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI：metrics compute --json 输出摘要并退出 0；异常退出 1。"""
    from app import cli
    from app.config import get_settings
    from app.db import get_session_factory, reset_engine

    get_settings.cache_clear()
    reset_engine()
    asyncio.run(_truncate(migrated_db))

    async def _prepare() -> None:
        async with get_session_factory()() as s:
            category = await _add_category(s)
            product = await _add_product(s, 9401, int(category.id))
            await _add_evidence(s, int(product.id), "cli-1", review_date=D)
            await s.commit()

    asyncio.run(_prepare())
    reset_engine()

    assert cli.main(["metrics", "compute", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "success"
    assert payload["snapshot_date"] == "2026-12-22"
    assert payload["snapshots_upserted"] == 2
    assert payload["product_snapshots"] == 1 and payload["global_snapshots"] == 1
    assert payload["grade_counts"] == {"极高": 0, "高": 0, "中": 0, "低": 0, "观察": 0}

    async def _boom(session: object) -> None:
        raise RuntimeError("模拟计算失败")

    original = cli.compute_metrics
    cli.compute_metrics = _boom  # type: ignore[assignment]
    try:
        assert cli.main(["metrics", "compute"]) == 1
        assert "模拟计算失败" in capsys.readouterr().err
    finally:
        cli.compute_metrics = original  # type: ignore[assignment]

    reset_engine()
    asyncio.run(_truncate(migrated_db))
