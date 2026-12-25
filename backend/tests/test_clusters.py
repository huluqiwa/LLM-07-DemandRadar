"""DR-022 需求簇生成、合并/拆分与一句话定义候选的真库集成测试。

覆盖 GWT-1 ~ GWT-5、幂等、跳过计数、合并/拆分校验、前台不可见锁定、CLI 与业务场景。
外部模型一律注入假实现；数据库用 `demand_radar_test`（每用例清空）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.catalog import Category, Evidence, Product, RawReview
from app.models.tasks import TaskRun
from app.models.theme import Cluster, ClusterEvidence, Theme
from app.repositories.clusters import list_published_clusters
from app.services.clusters import (
    generate_clusters,
    generate_one_liners,
    list_clusters,
    merge_clusters,
    split_cluster,
)


def _vec(similarity_to_base: float = 1.0, axis: int = 1) -> list[float]:
    """构造 1024 维向量：与 base=[1,0,...] 的余弦相似度 = similarity_to_base。"""
    vec = [0.0] * 1024
    vec[0] = similarity_to_base
    vec[axis] = math.sqrt(max(0.0, 1.0 - similarity_to_base**2))
    return vec


BASE_VEC = _vec(1.0)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster, cluster_evidence, cluster_version, product, category, "
                    "theme, theme_candidate, raw_review, evidence, task_state, task_run "
                    "RESTART IDENTITY CASCADE"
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


async def _add_category(
    session: AsyncSession, code: str = "accounting", name: str = "记账"
) -> Category:
    category = Category(code=code, name=name)
    session.add(category)
    await session.flush()
    return category


async def _add_product(
    session: AsyncSession,
    track_id: int,
    category_id: int | None,
    name: str = "测试产品",
) -> Product:
    product = Product(itunes_track_id=track_id, name=name, category_id=category_id)
    session.add(product)
    await session.flush()
    return product


async def _add_theme(
    session: AsyncSession,
    code: str = "ads_wall",
    name: str = "开屏广告与会员墙",
    keywords: tuple[str, ...] = ("广告",),
) -> Theme:
    theme = Theme(code=code, name=name, keywords=list(keywords), priority=90, is_active=True)
    session.add(theme)
    await session.flush()
    return theme


async def _add_evidence(
    session: AsyncSession,
    product_id: int,
    *,
    source_ref: str,
    summary: str = "开屏广告太多，体验很差",
    rating: int = 1,
    review_date: date = date(2026, 12, 20),
    theme_id: int | None = None,
    embedding: list[float] | None = None,
) -> Evidence:
    ev = Evidence(
        product_id=product_id,
        source="appstore_review",
        channel="app_store",
        source_ref=source_ref,
        source_url=f"https://example.com/{source_ref}",
        body=f"评论正文 {source_ref}",
        summary_60=summary,
        rating=rating,
        review_date=review_date,
        theme_id=theme_id,
        embedding=embedding,
        dedup_hash=hashlib.sha256(source_ref.encode()).hexdigest(),
        env="live",
    )
    session.add(ev)
    await session.flush()
    return ev


def _raw_entry(review_id: str, content: str) -> dict:
    return {
        "id": {"label": review_id},
        "content": {"label": content},
        "updated": {"label": "2026-12-11T22:30:00-07:00"},
        "im:rating": {"label": "1"},
        "im:version": {"label": "5.2.6"},
        "author": {"uri": {"label": f"https://itunes.apple.com/cn/reviews/id{review_id}"}},
    }


class FakeLLM:
    """可脚本化假模型：返回给定字符串或抛给定异常，并记录收到的 prompt。"""

    def __init__(self, responses: Sequence[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []
        self.closed = False

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        self.calls.append({"messages": messages, "model": model, "temperature": temperature})
        if not self._responses:
            raise AssertionError("FakeLLM 收到了超出预期的调用")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    async def aclose(self) -> None:
        self.closed = True


async def _seed_one_cluster(
    session: AsyncSession,
    *,
    evidence_count: int = 5,
    product_count: int = 3,
    category_id: int,
    theme_id: int,
    start_track: int = 1000,
    vector: list[float] | None = None,
) -> list[Evidence]:
    products: list[Product] = []
    for index in range(product_count):
        products.append(
            await _add_product(session, start_track + index, category_id, f"产品{index}")
        )
    evidences: list[Evidence] = []
    for index in range(evidence_count):
        evidences.append(
            await _add_evidence(
                session,
                int(products[index % product_count].id),
                source_ref=f"one-{start_track}-{index}",
                summary=f"开屏广告太频繁第{index}条",
                review_date=date(2026, 12, 1 + index),
                theme_id=theme_id,
                embedding=vector or BASE_VEC,
            )
        )
    await session.commit()
    return evidences


# ------------------------------------------------------------------ GWT-1 / GWT-2


async def test_gwt1_same_vector_different_categories_not_merged(session) -> None:
    """GWT-1：两条证据向量完全相同（相似度 1.0），但分属不同品类 → 不合并。"""
    cat_a = await _add_category(session, "accounting", "记账")
    cat_b = await _add_category(session, "fitness_diet", "健身饮食")
    p_a = await _add_product(session, 1, int(cat_a.id))
    p_b = await _add_product(session, 2, int(cat_b.id))
    theme = await _add_theme(session)
    e_a = await _add_evidence(
        session, int(p_a.id), source_ref="a", theme_id=int(theme.id), embedding=BASE_VEC
    )
    e_b = await _add_evidence(
        session, int(p_b.id), source_ref="b", theme_id=int(theme.id), embedding=BASE_VEC
    )
    await session.commit()

    summary = await generate_clusters(session)

    assert summary.created_clusters == 2 and summary.assigned_evidence == 2
    clusters = (await session.execute(select(Cluster).order_by(Cluster.id))).scalars().all()
    assert len(clusters) == 2
    membership = {}
    for cluster in clusters:
        ids = list(
            (
                await session.execute(
                    select(ClusterEvidence.evidence_id).where(
                        ClusterEvidence.cluster_id == cluster.id
                    )
                )
            )
            .scalars()
            .all()
        )
        membership[cluster.category_id] = ids
    assert membership[int(cat_a.id)] == [int(e_a.id)]
    assert membership[int(cat_b.id)] == [int(e_b.id)]


async def test_gwt2_same_category_theme_similarity_090_merged(session) -> None:
    """GWT-2：同品类同主题、相似度 0.9 → 同一草稿簇，cluster_evidence 2 条，统计正确。"""
    category = await _add_category(session)
    product = await _add_product(session, 100, int(category.id))
    theme = await _add_theme(session)
    ev1 = await _add_evidence(
        session,
        int(product.id),
        source_ref="e1",
        summary="开屏广告太频繁",
        review_date=date(2026, 12, 1),
        theme_id=int(theme.id),
        embedding=BASE_VEC,
    )
    ev2 = await _add_evidence(
        session,
        int(product.id),
        source_ref="e2",
        summary="每次打开都有广告",
        review_date=date(2026, 12, 5),
        theme_id=int(theme.id),
        embedding=_vec(0.9, axis=2),
    )
    await session.commit()

    summary = await generate_clusters(session)

    assert summary.created_clusters == 1 and summary.assigned_evidence == 2
    cluster = (await session.execute(select(Cluster))).scalars().one()
    assert cluster.status == "draft" and cluster.version == 0
    assert cluster.theme_id == theme.id and cluster.category_id == category.id
    assert cluster.evidence_count == 2 and cluster.product_count == 1
    assert cluster.coverage_start == date(2026, 12, 1)
    assert cluster.coverage_end == date(2026, 12, 5)
    assert cluster.title == "开屏广告与会员墙｜记账｜开屏广告太频繁"
    assert cluster.one_liner is None
    members = list(
        (
            await session.execute(
                select(ClusterEvidence.evidence_id).order_by(ClusterEvidence.evidence_id)
            )
        )
        .scalars()
        .all()
    )
    assert members == [int(ev1.id), int(ev2.id)]
    run = (await session.execute(select(TaskRun))).scalars().one()
    assert run.task_name == "cluster_generate" and run.status == "success"
    assert run.source == "cluster_engine" and run.added_count == 1
    detail = json.loads(run.error_message or "{}")
    assert detail["created_clusters"] == 1 and detail["assigned_evidence"] == 2


# ------------------------------------------------------------------ GWT-3 / 幂等 / 跳过


async def test_gwt3_draft_cluster_never_visible_from_published_query(session) -> None:
    """GWT-3：新簇一律 draft；前台只读查询只返回 published（草稿/归档均查不到）。"""
    category = await _add_category(session)
    product = await _add_product(session, 100, int(category.id))
    theme = await _add_theme(session)
    await _add_evidence(
        session, int(product.id), source_ref="e1", theme_id=int(theme.id), embedding=BASE_VEC
    )
    await session.commit()

    await generate_clusters(session)

    draft = (await session.execute(select(Cluster))).scalars().one()
    assert draft.status == "draft"
    assert await list_published_clusters(session) == []

    draft.status = "published"
    await session.commit()
    published = await list_published_clusters(session)
    assert [int(c.id) for c in published] == [int(draft.id)]

    draft.status = "archived"
    await session.commit()
    assert await list_published_clusters(session) == []


async def test_generate_is_incremental_idempotent_and_counts_skips(session) -> None:
    """重跑 generate 不重复建簇；无主题/无向量/无品类分别计数并跳过。"""
    category = await _add_category(session)
    product = await _add_product(session, 100, int(category.id))
    uncategorized_product = await _add_product(session, 101, None, "无品类产品")
    theme = await _add_theme(session)
    ok = await _add_evidence(
        session, int(product.id), source_ref="ok", theme_id=int(theme.id), embedding=BASE_VEC
    )
    await _add_evidence(session, int(product.id), source_ref="no-theme", embedding=BASE_VEC)
    await _add_evidence(session, int(product.id), source_ref="no-vec", theme_id=int(theme.id))
    await _add_evidence(
        session,
        int(uncategorized_product.id),
        source_ref="no-cat",
        theme_id=int(theme.id),
        embedding=BASE_VEC,
    )
    await session.commit()

    first = await generate_clusters(session)
    assert first.status == "success"
    assert first.scanned == 4 and first.eligible == 1
    assert first.skipped_no_theme == 1 and first.skipped_no_embedding == 1
    assert first.skipped_no_category == 1
    assert first.created_clusters == 1 and first.assigned_evidence == 1
    assert first.groups == 1

    second = await generate_clusters(session)
    assert second.created_clusters == 0 and second.assigned_evidence == 0
    assert second.eligible == 0 and second.already_clustered == 1
    assert (await session.execute(select(func.count()).select_from(Cluster))).scalar_one() == 1
    ce = (await session.execute(select(ClusterEvidence))).scalars().all()
    assert [int(row.evidence_id) for row in ce] == [int(ok.id)]


async def test_generate_rolls_back_and_marks_task_failed_on_error(session, monkeypatch) -> None:
    """归簇中途异常：整批回滚、不建簇，task_run 标 failed 并上抛。"""
    category = await _add_category(session)
    product = await _add_product(session, 100, int(category.id))
    theme = await _add_theme(session)
    await _add_evidence(
        session, int(product.id), source_ref="e1", theme_id=int(theme.id), embedding=BASE_VEC
    )
    await session.commit()

    from app.services import clusters as clusters_module

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(clusters_module, "fetch_pair_edges", _boom)
    with pytest.raises(RuntimeError, match="boom"):
        await generate_clusters(session)

    assert (await session.execute(select(func.count()).select_from(Cluster))).scalar_one() == 0
    run = (await session.execute(select(TaskRun))).scalars().one()
    assert run.task_name == "cluster_generate" and run.status == "failed"
    assert "boom" in (run.error_message or "")


# ------------------------------------------------------------------ GWT-4 合并 / 拆分


async def test_gwt4_merge_same_group_draft_clusters(session) -> None:
    """GWT-4：合并草稿簇 → source 归档、证据并入 target、target version+1、统计重算。"""
    category = await _add_category(session)
    p1 = await _add_product(session, 100, int(category.id), "产品A")
    p2 = await _add_product(session, 101, int(category.id), "产品B")
    theme = await _add_theme(session)
    e1 = await _add_evidence(
        session,
        int(p1.id),
        source_ref="e1",
        summary="开屏广告太频繁",
        review_date=date(2026, 12, 1),
        theme_id=int(theme.id),
        embedding=_vec(1.0),
    )
    # 与 e1 正交（相似度 0）→ 先各自成簇，模拟运营手工合并。
    e2 = await _add_evidence(
        session,
        int(p2.id),
        source_ref="e2",
        summary="会员墙挡住功能",
        review_date=date(2026, 12, 8),
        theme_id=int(theme.id),
        embedding=_vec(0.0, axis=2),
    )
    await session.commit()
    await generate_clusters(session)
    clusters = list((await session.execute(select(Cluster).order_by(Cluster.id))).scalars().all())
    assert len(clusters) == 2
    source, target = clusters[0], clusters[1]
    source_id, target_id = int(source.id), int(target.id)
    target.one_liner = "旧的一句话"
    await session.commit()

    summary = await merge_clusters(session, source_id, target_id)

    assert summary.source_status == "archived"
    assert summary.target_status == "draft" and summary.target_version == 1
    assert summary.target_evidence_count == 2 and summary.target_product_count == 2
    assert summary.moved_evidence == 1 and summary.deduplicated_evidence == 0
    await session.refresh(source)
    await session.refresh(target)
    assert source.status == "archived" and source.evidence_count == 0
    assert target.status == "draft" and target.version == 1
    assert target.evidence_count == 2 and target.product_count == 2
    assert target.coverage_start == date(2026, 12, 1)
    assert target.coverage_end == date(2026, 12, 8)
    assert target.one_liner is None  # 成员变化后旧候选作废
    assert target.title == "开屏广告与会员墙｜记账｜开屏广告太频繁"
    ce = list(
        (
            await session.execute(
                select(ClusterEvidence.cluster_id, ClusterEvidence.evidence_id).order_by(
                    ClusterEvidence.evidence_id
                )
            )
        ).all()
    )
    assert ce == [(target_id, int(e1.id)), (target_id, int(e2.id))]

    with pytest.raises(ValueError, match="草稿"):
        await merge_clusters(session, source_id, target_id)


async def test_merge_rejects_different_theme_category_and_missing(session) -> None:
    """跨主题/跨品类/不存在/同 ID 合并均报错，不产生数据变更。"""
    cat_a = await _add_category(session, "accounting", "记账")
    cat_b = await _add_category(session, "fitness_diet", "健身饮食")
    p_a = await _add_product(session, 1, int(cat_a.id))
    p_b = await _add_product(session, 2, int(cat_b.id))
    theme_ads = await _add_theme(session, "ads_wall", "开屏广告")
    theme_ui = await _add_theme(session, "ui_ux", "界面易用")
    c1 = Cluster(title="t1", category_id=int(cat_a.id), theme_id=int(theme_ads.id), status="draft")
    c2 = Cluster(title="t2", category_id=int(cat_a.id), theme_id=int(theme_ui.id), status="draft")
    c3 = Cluster(title="t3", category_id=int(cat_b.id), theme_id=int(theme_ads.id), status="draft")
    session.add_all([c1, c2, c3])
    await session.flush()
    # 两个簇各放一条证据，确认失败后归属不变
    e1 = await _add_evidence(
        session, int(p_a.id), source_ref="e1", theme_id=int(theme_ads.id), embedding=BASE_VEC
    )
    e2 = await _add_evidence(
        session, int(p_b.id), source_ref="e2", theme_id=int(theme_ads.id), embedding=BASE_VEC
    )
    session.add_all(
        [
            ClusterEvidence(cluster_id=int(c1.id), evidence_id=int(e1.id)),
            ClusterEvidence(cluster_id=int(c3.id), evidence_id=int(e2.id)),
        ]
    )
    await session.commit()
    c1_id, c2_id, c3_id, e1_id = int(c1.id), int(c2.id), int(c3.id), int(e1.id)

    with pytest.raises(ValueError, match="同品类、同主题"):
        await merge_clusters(session, c1_id, c2_id)
    with pytest.raises(ValueError, match="同品类、同主题"):
        await merge_clusters(session, c1_id, c3_id)
    with pytest.raises(ValueError, match="不能相同"):
        await merge_clusters(session, c1_id, c1_id)
    with pytest.raises(LookupError):
        await merge_clusters(session, 99999, c1_id)
    c1 = await session.get(Cluster, c1_id)
    c3 = await session.get(Cluster, c3_id)
    assert c1 is not None and c3 is not None
    assert c1.version == 0 and c3.status == "draft" and c3.version == 0
    target_members = list(
        (
            await session.execute(
                select(ClusterEvidence.evidence_id).where(ClusterEvidence.cluster_id == c1_id)
            )
        )
        .scalars()
        .all()
    )
    assert target_members == [e1_id]


async def test_split_cluster_moves_subset_new_draft_and_recomputes(session) -> None:
    """拆分：新草稿簇承接子集；原簇 version+1、统计重算、旧 one_liner 清空；非法输入报错。"""
    category = await _add_category(session)
    p1 = await _add_product(session, 100, int(category.id), "产品A")
    p2 = await _add_product(session, 101, int(category.id), "产品B")
    theme = await _add_theme(session)
    evs = []
    for index in range(3):
        evs.append(
            await _add_evidence(
                session,
                int((p1 if index < 2 else p2).id),
                source_ref=f"e{index}",
                summary=f"第{index}条广告抱怨",
                review_date=date(2026, 12, 1 + index),
                theme_id=int(theme.id),
                embedding=BASE_VEC,
            )
        )
    await session.commit()
    await generate_clusters(session)
    original = (await session.execute(select(Cluster))).scalars().one()
    original_id = int(original.id)
    original.one_liner = "旧的候选"
    await session.commit()

    summary = await split_cluster(session, original_id, [int(evs[2].id)])

    assert summary.cluster_version == 1 and summary.new_cluster_version == 0
    assert summary.moved_evidence == 1 and summary.remaining_evidence == 2
    assert summary.cluster_status == "draft"
    await session.refresh(original)
    new_cluster = await session.get(Cluster, summary.new_cluster_id)
    assert new_cluster is not None
    assert new_cluster.status == "draft" and new_cluster.version == 0
    assert new_cluster.category_id == original.category_id
    assert new_cluster.theme_id == original.theme_id
    assert new_cluster.evidence_count == 1 and new_cluster.product_count == 1
    assert new_cluster.coverage_start == date(2026, 12, 3)
    assert new_cluster.one_liner is None
    assert original.version == 1 and original.evidence_count == 2
    assert original.product_count == 1 and original.one_liner is None
    assert original.coverage_end == date(2026, 12, 2)
    original_members = list(
        (
            await session.execute(
                select(ClusterEvidence.evidence_id)
                .where(ClusterEvidence.cluster_id == original_id)
                .order_by(ClusterEvidence.evidence_id)
            )
        )
        .scalars()
        .all()
    )
    new_members = list(
        (
            await session.execute(
                select(ClusterEvidence.evidence_id).where(
                    ClusterEvidence.cluster_id == summary.new_cluster_id
                )
            )
        )
        .scalars()
        .all()
    )
    assert original_members == [int(evs[0].id), int(evs[1].id)]
    assert new_members == [int(evs[2].id)]


async def test_split_rejects_invalid_requests(session) -> None:
    """拆分非法请求：空集/非成员/全量/非草稿/不存在，均报错且不改动原簇。"""
    category = await _add_category(session)
    product = await _add_product(session, 100, int(category.id))
    theme = await _add_theme(session)
    e1 = await _add_evidence(
        session, int(product.id), source_ref="e1", theme_id=int(theme.id), embedding=BASE_VEC
    )
    e2 = await _add_evidence(
        session, int(product.id), source_ref="e2", theme_id=int(theme.id), embedding=BASE_VEC
    )
    await session.commit()
    await generate_clusters(session)
    cluster = (await session.execute(select(Cluster))).scalars().one()
    cluster_id, e1_id, e2_id = int(cluster.id), int(e1.id), int(e2.id)

    with pytest.raises(ValueError, match="不能为空"):
        await split_cluster(session, cluster_id, [])
    with pytest.raises(ValueError, match="不属于该簇"):
        await split_cluster(session, cluster_id, [999999])
    with pytest.raises(ValueError, match="真子集"):
        await split_cluster(session, cluster_id, [e1_id, e2_id])
    with pytest.raises(LookupError):
        await split_cluster(session, 99999, [e1_id])

    cluster = await session.get(Cluster, cluster_id)
    assert cluster is not None
    cluster.status = "published"
    await session.commit()
    with pytest.raises(ValueError, match="草稿"):
        await split_cluster(session, cluster_id, [e1_id])
    await session.refresh(cluster)
    assert cluster.version == 0 and cluster.evidence_count == 2


# ------------------------------------------------------------------ GWT-5 一句话候选


async def test_gwt5_fake_citation_retried_once_then_left_null(session, tmp_path: Path) -> None:
    """GWT-5：模型两次都引用不存在的证据 ID → one_liner 保持 NULL、重试 1 次、日志留证。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    evidences = await _seed_one_cluster(
        session, category_id=int(category.id), theme_id=int(theme.id)
    )
    await generate_clusters(session)
    cluster = (await session.execute(select(Cluster))).scalars().one()
    # 另一个簇里的真实证据 ID（存在于 evidence 表，但不是本簇成员）
    other_product = await _add_product(session, 9999, int(category.id), "别的产品")
    other_theme = await _add_theme(session, "other", "其他主题")
    other_ev = await _add_evidence(
        session,
        int(other_product.id),
        source_ref="other",
        theme_id=int(other_theme.id),
        embedding=BASE_VEC,
    )
    await session.commit()

    bad_output = json.dumps(
        {"one_liner": "伪造引用", "evidence_ids": [int(other_ev.id)]}, ensure_ascii=False
    )
    fake = FakeLLM([bad_output, bad_output])
    trace = tmp_path / "llm_calls.jsonl"

    summary = await generate_one_liners(session, llm=fake, trace_path=trace)

    assert summary.status == "degraded"
    assert summary.selected == 1 and summary.generated == 0 and summary.failed == 1
    assert summary.attempts == 2 and summary.validation_failures == 2 and summary.llm_errors == 0
    assert len(fake.calls) == 2
    assert fake.calls[0]["temperature"] == 0.2
    await session.refresh(cluster)
    assert cluster.one_liner is None
    run = (
        (await session.execute(select(TaskRun).where(TaskRun.task_name == "cluster_one_liners")))
        .scalars()
        .one()
    )
    assert run.status == "degraded" and run.added_count == 0 and run.source == "llm"
    detail = json.loads(run.error_message or "{}")
    assert detail == {
        "selected": 1,
        "generated": 0,
        "failed": 1,
        "attempts": 2,
        "validation_failures": 2,
        "llm_errors": 0,
    }
    lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert [entry["attempt"] for entry in lines] == [1, 2]
    assert all(entry["citation_ok"] is False for entry in lines)
    assert all(entry["error"] == "validation:citation_not_member" for entry in lines)
    assert all(entry["cluster_id"] == int(cluster.id) for entry in lines)
    assert all("test-key" not in json.dumps(entry) for entry in lines)
    assert len(evidences) == 5


async def test_gwt5_first_invalid_second_valid_writes_one_liner(session, tmp_path: Path) -> None:
    """第一次引用不存在的 ID，第二次引用真实成员 → 写入有效候选，尝试次数 2。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    evidences = await _seed_one_cluster(
        session, category_id=int(category.id), theme_id=int(theme.id)
    )
    await generate_clusters(session)
    cluster = (await session.execute(select(Cluster))).scalars().one()

    first_bad = json.dumps({"one_liner": "第一次乱引", "evidence_ids": [99999999]})
    valid_ids = [int(evidences[0].id), int(evidences[1].id)]
    second_good = (
        "```json\n"
        + json.dumps(
            {"one_liner": "开屏广告过于频繁，用户希望减少干扰", "evidence_ids": valid_ids},
            ensure_ascii=False,
        )
        + "\n```"
    )
    fake = FakeLLM([first_bad, second_good])
    trace = tmp_path / "llm_calls.jsonl"

    summary = await generate_one_liners(session, llm=fake, trace_path=trace)

    assert summary.status == "success"
    assert summary.generated == 1 and summary.failed == 0
    assert summary.attempts == 2 and summary.validation_failures == 1
    await session.refresh(cluster)
    assert cluster.one_liner == "开屏广告过于频繁，用户希望减少干扰"
    lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [entry["citation_ok"] for entry in lines] == [False, True]
    assert lines[0]["error"] == "validation:citation_not_member"
    assert lines[1]["error"] is None
    prompt_text = fake.calls[0]["messages"][0]["content"]
    assert f"[E{int(evidences[0].id)}]" in prompt_text
    assert "评论正文" not in prompt_text  # 只送 summary_60，不送正文
    assert len([line for line in prompt_text.splitlines() if line.startswith("[E")]) == 5


async def test_one_liner_only_for_eligible_clusters_and_prompt_caps_8(
    session, tmp_path: Path
) -> None:
    """低于 5 证据或 3 产品的簇不调用模型；达标簇最多送 8 条摘要。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    # 小簇：4 证据、4 产品 → 不达标（证据数不足）
    small = await _seed_one_cluster(
        session,
        evidence_count=4,
        product_count=4,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=2000,
        vector=_vec(1.0),
    )
    await generate_clusters(session)
    fake_empty = FakeLLM([])
    summary0 = await generate_one_liners(
        session, llm=fake_empty, trace_path=tmp_path / "empty.jsonl"
    )
    assert summary0.selected == 0 and summary0.status == "success"
    assert fake_empty.calls == []

    # 大簇：10 证据、4 产品，用不同主题避免和小簇混在一起
    big_theme = await _add_theme(session, "pricing_vip", "收费与会员")
    big = await _seed_one_cluster(
        session,
        evidence_count=10,
        product_count=4,
        category_id=int(category.id),
        theme_id=int(big_theme.id),
        start_track=3000,
        vector=_vec(0.99),
    )
    await generate_clusters(session)
    big_cluster = (
        (await session.execute(select(Cluster).where(Cluster.theme_id == big_theme.id)))
        .scalars()
        .one()
    )
    valid = json.dumps(
        {"one_liner": "收费规则不透明，用户担心被自动扣费", "evidence_ids": [int(big[0].id)]},
        ensure_ascii=False,
    )
    fake = FakeLLM([valid])
    trace = tmp_path / "cap.jsonl"
    summary = await generate_one_liners(session, llm=fake, trace_path=trace)

    assert summary.selected == 1 and summary.generated == 1
    prompt_text = fake.calls[0]["messages"][0]["content"]
    evidence_lines = [line for line in prompt_text.splitlines() if line.startswith("[E")]
    assert len(evidence_lines) == 8
    sent_ids = [int(line.split("]")[0][2:]) for line in evidence_lines]
    assert sent_ids == sorted(int(ev.id) for ev in big)[:8]
    await session.refresh(big_cluster)
    assert big_cluster.one_liner == "收费规则不透明，用户担心被自动扣费"
    assert len(small) == 4


async def test_one_liner_llm_error_leaves_null_and_does_not_crash(session, tmp_path: Path) -> None:
    """LLM 不可用（抛 LLMError）：不崩、one_liner 留 NULL、task_run degraded 统计失败。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    await _seed_one_cluster(session, category_id=int(category.id), theme_id=int(theme.id))
    await generate_clusters(session)
    cluster = (await session.execute(select(Cluster))).scalars().one()

    from app.llm import LLMError

    fake = FakeLLM([LLMError("upstream 503"), "never used"])
    trace = tmp_path / "error.jsonl"
    summary = await generate_one_liners(session, llm=fake, trace_path=trace)

    assert summary.status == "degraded" and summary.failed == 1
    assert summary.attempts == 1 and summary.llm_errors == 1
    assert len(fake.calls) == 1
    await session.refresh(cluster)
    assert cluster.one_liner is None
    lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["citation_ok"] is False and lines[0]["error"].startswith("llm_error:LLMError")


async def test_one_liner_html_output_rejected(session, tmp_path: Path) -> None:
    """模型输出含 HTML/脚本 → 护栏拒绝，重试后仍失败保持 NULL。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    evidence = await _seed_one_cluster(
        session, category_id=int(category.id), theme_id=int(theme.id)
    )
    await generate_clusters(session)
    cluster = (await session.execute(select(Cluster))).scalars().one()
    bad = json.dumps(
        {
            "one_liner": "<script>alert(1)</script>",
            "evidence_ids": [int(evidence[0].id)],
        }
    )
    fake = FakeLLM([bad, bad])
    summary = await generate_one_liners(session, llm=fake, trace_path=tmp_path / "html.jsonl")
    assert summary.failed == 1 and summary.validation_failures == 2
    await session.refresh(cluster)
    assert cluster.one_liner is None
    lines = [
        json.loads(line)
        for line in (tmp_path / "html.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all(line["error"] == "validation:forbidden_content" for line in lines)


# ------------------------------------------------------------------ 业务场景（真实链路）


async def test_business_scenario_normalize_classify_cluster_merge_hidden(session) -> None:
    """端到端业务链路：raw_review → normalize → classify → 给定向量 → 归簇 → 合并 → 前台不可见。"""
    from app.services.evidence import normalize_pending
    from app.services.themes import classify_pending

    category = await _add_category(session)
    p1 = await _add_product(session, 1483024444, int(category.id), "记账A")
    p2 = await _add_product(session, 1483024445, int(category.id), "记账B")
    theme = await _add_theme(session, "ads_wall", "开屏广告与会员墙", ("广告",))
    session.add_all(
        [
            RawReview(
                product_id=int(p1.id),
                source_ref="r1",
                payload=_raw_entry("r1", "每次打开都是广告弹窗"),
            ),
            RawReview(
                product_id=int(p1.id), source_ref="r2", payload=_raw_entry("r2", "开屏广告太多了")
            ),
            RawReview(
                product_id=int(p2.id), source_ref="r3", payload=_raw_entry("r3", "会员墙加广告很烦")
            ),
        ]
    )
    await session.commit()

    norm = await normalize_pending(session)
    assert norm.status == "success" and norm.created == 3
    cls = await classify_pending(session)
    assert cls.status == "success" and cls.matched == 3

    evs = list((await session.execute(select(Evidence).order_by(Evidence.id))).scalars().all())
    assert all(int(ev.theme_id or 0) == int(theme.id) for ev in evs)
    # 给定向量：前两条与锚点 e0 相似度 1，第三条与 e0 正交 → 先成两个簇，模拟运营合并。
    evs[0].embedding = _vec(1.0)
    evs[1].embedding = _vec(1.0)
    evs[2].embedding = _vec(0.0, axis=3)
    await session.commit()

    gen = await generate_clusters(session)
    assert gen.created_clusters == 2 and gen.assigned_evidence == 3
    clusters = list((await session.execute(select(Cluster).order_by(Cluster.id))).scalars().all())
    assert len(clusters) == 2
    assert await list_published_clusters(session) == []

    merge_summary = await merge_clusters(session, int(clusters[1].id), int(clusters[0].id))
    assert merge_summary.target_version == 1 and merge_summary.target_evidence_count == 3
    views = await list_clusters(session, status="draft")
    assert len(views) == 1  # 只剩保留方草稿簇（v1），被合并簇已归档
    assert {v.status for v in views} == {"draft"}
    all_views = await list_clusters(session)
    assert {v.status for v in all_views} == {"draft", "archived"}
    draft_view = next(v for v in all_views if v.status == "draft")
    assert (
        draft_view.version == 1 and draft_view.evidence_count == 3 and draft_view.one_liner is None
    )
    assert await list_published_clusters(session) == []


# ------------------------------------------------------------------ CLI


def test_cli_clusters_generate_list_split_merge_one_liners(
    migrated_db: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """CLI：generate / list --json / split / merge / one-liners 正常退出码与业务结果。"""
    from app import cli
    from app.config import get_settings
    from app.db import get_session_factory, reset_engine

    get_settings.cache_clear()
    reset_engine()
    asyncio.run(_truncate(migrated_db))

    async def _prepare() -> list[int]:
        async with get_session_factory()() as s:
            category = await _add_category(s)
            theme = await _add_theme(s)
            evs = await _seed_one_cluster(
                s,
                evidence_count=5,
                product_count=3,
                category_id=int(category.id),
                theme_id=int(theme.id),
            )
            return [int(ev.id) for ev in evs]

    ev_ids = asyncio.run(_prepare())
    reset_engine()

    assert cli.main(["clusters", "generate"]) == 0
    gen_out = json.loads(capsys.readouterr().out)
    assert gen_out["created_clusters"] == 1 and gen_out["assigned_evidence"] == 5

    assert cli.main(["clusters", "list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1
    assert listed[0]["status"] == "draft" and listed[0]["evidence_count"] == 5
    cluster_id = int(listed[0]["id"])

    assert cli.main(["clusters", "split", str(cluster_id), "--evidence", str(ev_ids[-1])]) == 0
    split_out = json.loads(capsys.readouterr().out)
    assert split_out["cluster_version"] == 1 and split_out["moved_evidence"] == 1
    new_cluster_id = int(split_out["new_cluster_id"])

    # 非法拆分：非成员 / 业务错误返回码 2
    assert cli.main(["clusters", "split", str(cluster_id), "--evidence", "999999"]) == 2
    capsys.readouterr()

    assert cli.main(["clusters", "merge", str(new_cluster_id), str(cluster_id)]) == 0
    merge_out = json.loads(capsys.readouterr().out)
    assert merge_out["target_version"] == 2 and merge_out["target_evidence_count"] == 5
    assert cli.main(["clusters", "merge", str(new_cluster_id), str(cluster_id)]) == 2
    capsys.readouterr()

    captured_prompts: list[str] = []

    class _CLIFakeLLM(FakeLLM):
        async def chat(self, messages, *, model=None, temperature=None):
            captured_prompts.append(messages[0]["content"])
            return json.dumps(
                {"one_liner": "开屏广告频繁，用户希望减少干扰", "evidence_ids": [ev_ids[0]]},
                ensure_ascii=False,
            )

    fake = _CLIFakeLLM([])
    monkeypatch.setattr(cli, "create_cluster_llm", lambda: fake)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    assert cli.main(["clusters", "one-liners"]) == 0
    one_out = json.loads(capsys.readouterr().out)
    assert one_out["generated"] == 1 and one_out["status"] == "success"
    assert len(captured_prompts) == 1
    assert fake.closed is True
    assert (tmp_path / "logs" / "llm_calls.jsonl").exists()

    assert cli.main(["clusters", "list", "--json"]) == 0
    final = json.loads(capsys.readouterr().out)
    target = next(v for v in final if v["id"] == cluster_id)
    assert target["one_liner"] == "开屏广告频繁，用户希望减少干扰"

    reset_engine()
    asyncio.run(_truncate(migrated_db))
