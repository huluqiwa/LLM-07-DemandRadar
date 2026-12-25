"""M2 收口审核工具（最小发布 + 反证填写）的真库集成与 CLI 测试。

覆盖 AC-1 ~ AC-7、操作人引导、跨链路业务场景（合并 → 指标 → 反证 → 发布 → 前台查询）、
无模型调用与凭据不外泄断言。测试库为 `demand_radar_test`，每用例前后清空。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path

import bcrypt
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.models.catalog import Category, Evidence, Product
from app.models.tasks import TaskRun
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import AppUser
from app.pipeline.cluster_config import load_cluster_config
from app.repositories.clusters import list_published_clusters
from app.services.cluster_review import (
    TASK_COUNTER_EVIDENCE,
    ClusterReviewError,
    OperatorConfigError,
    publish_clusters,
    resolve_operator_admin,
    set_counter_evidence,
)
from app.services.clusters import merge_clusters
from app.services.metrics import compute_metrics

EMAIL = "ops@example.com"
SECRET = "Strong-Init-Pass-123!"
D = date(2026, 12, 22)


def _settings(*, email: str = EMAIL, password: str = SECRET) -> Settings:
    """构造独立测试配置，不读取仓库 .env。"""
    return Settings(_env_file=None, admin_email=email, admin_init_password=password)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, product, category, theme, task_state, task_run, "
                    "snapshot, app_user RESTART IDENTITY CASCADE"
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


async def _add_category(session: AsyncSession) -> Category:
    category = Category(code="accounting", name="记账")
    session.add(category)
    await session.flush()
    return category


async def _add_theme(session: AsyncSession) -> Theme:
    theme = Theme(
        code="ads_wall", name="开屏广告与会员墙", keywords=["广告"], priority=90, is_active=True
    )
    session.add(theme)
    await session.flush()
    return theme


async def _seed_cluster(
    session: AsyncSession,
    *,
    category_id: int,
    theme_id: int,
    start_track: int,
    prefix: str,
    evidence_count: int = 5,
    product_count: int = 3,
    status: str = "draft",
    version: int = 0,
    counter_evidence: str | None = None,
    review_date: date = D,
    updated_at: datetime | None = None,
) -> tuple[Cluster, list[Evidence]]:
    """造一个簇：按需创建产品与证据，并写 cluster_evidence。"""
    products: list[Product] = []
    for index in range(product_count):
        product = Product(
            itunes_track_id=start_track + index,
            name=f"产品{start_track + index}",
            category_id=category_id,
        )
        session.add(product)
        await session.flush()
        products.append(product)

    evidences: list[Evidence] = []
    for index in range(evidence_count):
        ref = f"{prefix}-{index}"
        ev = Evidence(
            product_id=int(products[index % product_count].id),
            source="appstore_review",
            channel="app_store",
            source_ref=ref,
            source_url=f"https://example.com/{ref}",
            body=f"评论正文 {ref}",
            summary_60=f"摘要 {ref}",
            rating=1,
            review_date=review_date,
            theme_id=theme_id,
            dedup_hash=hashlib.sha256(ref.encode()).hexdigest(),
            env="live",
        )
        session.add(ev)
        await session.flush()
        evidences.append(ev)

    cluster = Cluster(
        title=f"簇{prefix}",
        one_liner=None,
        category_id=category_id,
        theme_id=theme_id,
        status=status,
        version=version,
        evidence_count=evidence_count,
        product_count=product_count,
        coverage_start=review_date,
        coverage_end=review_date,
        counter_evidence=counter_evidence,
    )
    if updated_at is not None:
        cluster.updated_at = updated_at
    session.add(cluster)
    await session.flush()
    session.add_all(
        [ClusterEvidence(cluster_id=int(cluster.id), evidence_id=int(ev.id)) for ev in evidences]
    )
    await session.commit()
    return cluster, evidences


async def _count(session: AsyncSession, model: type) -> int:
    return int((await session.scalar(select(func.count()).select_from(model))) or 0)


# ------------------------------------------------------------------ AC-1 发布门禁


async def test_ac1_publish_gate_blocks_and_writes_nothing(session: AsyncSession) -> None:
    """证据 4 条或产品 2 款：中文原因点名缺项，簇与快照/管理员均不变。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    seed_a = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1000,
        prefix="few-ev",
        evidence_count=4,
        product_count=3,
    )
    few_ev, _ = seed_a
    seed_b = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1100,
        prefix="few-prod",
        evidence_count=5,
        product_count=2,
    )
    few_prod, _ = seed_b

    summary_ev = await publish_clusters(
        session, [int(few_ev.id)], settings=_settings(), config=load_cluster_config()
    )
    assert summary_ev.dry_run is False and summary_ev.published == []
    assert summary_ev.blocked[0].cluster_id == int(few_ev.id)
    assert "证据不足 5 条（当前 4 条）" in summary_ev.blocked[0].reasons[0]

    summary_prod = await publish_clusters(
        session, [int(few_prod.id)], settings=_settings(), config=load_cluster_config()
    )
    assert summary_prod.published == []
    assert "覆盖产品不足 3 款（当前 2 款）" in summary_prod.blocked[0].reasons[0]

    for cluster in (few_ev, few_prod):
        await session.refresh(cluster)
        assert cluster.status == "draft" and cluster.version == 0
        assert cluster.published_at is None and cluster.published_by is None
    assert await _count(session, ClusterVersion) == 0
    assert await _count(session, AppUser) == 0


# ------------------------------------------------------------------ AC-2 发布成功


async def test_ac2_publish_success_snapshot_visible_and_no_secret_log(
    session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    """达标草稿发布：version+1、发布人/时间、版本快照、前台立即可见、不泄密。"""
    caplog.set_level("DEBUG")
    category = await _add_category(session)
    theme = await _add_theme(session)
    old_time = datetime(2020, 1, 1, tzinfo=UTC)
    cluster, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1200,
        prefix="ok",
        evidence_count=5,
        product_count=3,
        counter_evidence="有用户说“也能接受”（证据 9671）。",
        updated_at=old_time,
    )

    summary = await publish_clusters(
        session, [int(cluster.id)], settings=_settings(), config=load_cluster_config()
    )

    assert summary.dry_run is False and len(summary.published) == 1
    item = summary.published[0]
    assert item.id == int(cluster.id) and item.version == 1 and item.status == "published"
    assert item.evidence_count == 5 and item.product_count == 3

    await session.refresh(cluster)
    assert cluster.status == "published" and cluster.version == 1
    assert cluster.published_at is not None and cluster.published_by is not None
    assert cluster.updated_at > old_time

    users = list((await session.execute(select(AppUser))).scalars().all())
    assert len(users) == 1
    admin = users[0]
    assert admin.email == EMAIL and admin.role == "admin" and admin.is_active is True
    assert admin.password_hash.startswith(("$2a$12$", "$2b$12$", "$2y$12$"))
    assert bcrypt.checkpw(SECRET.encode(), admin.password_hash.encode()) is True
    assert SECRET not in admin.password_hash
    assert cluster.published_by == int(admin.id)

    versions = list((await session.execute(select(ClusterVersion))).scalars().all())
    assert len(versions) == 1
    snap_row = versions[0]
    assert snap_row.cluster_id == int(cluster.id) and snap_row.version == 1
    assert snap_row.published_by == int(admin.id) and snap_row.published_at is not None
    snap = snap_row.snapshot
    assert snap["id"] == int(cluster.id) and snap["status"] == "published"
    assert snap["version"] == 1 and snap["published_by"] == int(admin.id)
    assert snap["counter_evidence"] == "有用户说“也能接受”（证据 9671）。"
    assert snap["evidence_count"] == 5 and snap["product_count"] == 3
    assert snap["coverage_start"] == D.isoformat() and snap["coverage_end"] == D.isoformat()

    visible = await list_published_clusters(session)
    assert [int(c.id) for c in visible] == [int(cluster.id)]

    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(asdict(summary), ensure_ascii=False, default=str)
    assert SECRET not in str(summary)


# ------------------------------------------------------------------ AC-3 批量原子性


async def test_ac3_batch_atomicity_and_all_valid_batch(session: AsyncSession) -> None:
    """混入一个不达标簇 → 达标的也不变；全合法批次一次全部发布。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    good1, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1300,
        prefix="batch-good1",
        evidence_count=5,
        product_count=3,
    )
    bad, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1320,
        prefix="batch-bad",
        evidence_count=4,
        product_count=3,
    )

    blocked = await publish_clusters(
        session,
        [int(good1.id), int(bad.id)],
        settings=_settings(),
        config=load_cluster_config(),
    )
    assert blocked.published == [] and len(blocked.blocked) == 1
    assert blocked.blocked[0].cluster_id == int(bad.id)
    await session.refresh(good1)
    await session.refresh(bad)
    assert good1.status == "draft" and good1.version == 0 and good1.published_by is None
    assert bad.status == "draft" and bad.version == 0
    assert await _count(session, ClusterVersion) == 0
    assert await _count(session, AppUser) == 0

    good2, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1340,
        prefix="batch-good2",
        evidence_count=6,
        product_count=3,
    )
    ok = await publish_clusters(
        session,
        [int(good1.id), int(good2.id), int(good1.id)],
        settings=_settings(),
        config=load_cluster_config(),
    )
    assert ok.blocked == [] and [i.id for i in ok.published] == [int(good1.id), int(good2.id)]
    await session.refresh(good1)
    await session.refresh(good2)
    assert good1.status == good2.status == "published"
    assert {int(i.id) for i in ok.published} == {int(good1.id), int(good2.id)}
    assert await _count(session, ClusterVersion) == 2
    assert await _count(session, AppUser) == 1


# ------------------------------------------------------------------ AC-4 最小状态机


async def test_ac4_only_draft_can_be_published(session: AsyncSession) -> None:
    """仅允许 draft → published；已发布/归档/不存在均被拒且不改库。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    published, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1400,
        prefix="already-pub",
        status="published",
        version=2,
    )
    archived, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1420,
        prefix="archived",
        status="archived",
        version=1,
    )

    summary = await publish_clusters(
        session,
        [int(published.id), int(archived.id), 999999],
        settings=_settings(),
        config=load_cluster_config(),
    )
    assert summary.published == [] and len(summary.blocked) == 3
    by_id = {b.cluster_id: "；".join(b.reasons) for b in summary.blocked}
    assert "仅草稿簇可发布" in by_id[int(published.id)]
    assert "仅草稿簇可发布" in by_id[int(archived.id)]
    assert by_id[999999] == "簇不存在"

    await session.refresh(published)
    await session.refresh(archived)
    assert published.status == "published" and published.version == 2
    assert archived.status == "archived" and archived.version == 1
    assert await _count(session, ClusterVersion) == 0
    assert await _count(session, AppUser) == 0


# ------------------------------------------------------------------ AC-5 反证填写


async def test_ac5_counter_evidence_write_idempotent_and_audit(session: AsyncSession) -> None:
    """草稿反证：清洗写入、不改 updated_at、重复写幂等、审计只留哈希不留全文。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    old_time = datetime(2020, 1, 1, tzinfo=UTC)
    cluster, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1500,
        prefix="counter",
        evidence_count=5,
        product_count=3,
        updated_at=old_time,
    )
    raw = "  有用户说“也能接受”（证据 9671）。 \n"
    cleaned = raw.strip()

    first = await set_counter_evidence(
        session, int(cluster.id), raw, settings=_settings(), config=load_cluster_config()
    )
    assert first.cluster_id == int(cluster.id) and first.changed is True
    assert first.chars == len(cleaned) and first.status == "draft"
    assert first.operator_email == EMAIL and first.task_run_id is not None

    await session.refresh(cluster)
    assert cluster.counter_evidence == cleaned
    assert cluster.updated_at == old_time
    assert await _count(session, AppUser) == 1
    admin = (await session.execute(select(AppUser))).scalar_one()
    assert bcrypt.checkpw(SECRET.encode(), admin.password_hash.encode()) is True

    runs = list((await session.execute(select(TaskRun))).scalars().all())
    assert len(runs) == 1
    run = runs[0]
    assert run.task_name == TASK_COUNTER_EVIDENCE and run.source == "manual_cli"
    assert run.status == "success" and run.added_count == 1 and run.finished_at is not None
    detail = json.loads(run.error_message or "{}")
    assert detail["cluster_id"] == int(cluster.id)
    assert detail["operator_email"] == EMAIL
    assert detail["text_sha256"] == hashlib.sha256(cleaned.encode()).hexdigest()
    assert detail["text_length"] == len(cleaned)
    assert cleaned not in (run.error_message or "")
    assert "也能接受" not in (run.error_message or "")

    # 同值（即使带首尾空白）重复写：幂等，不新增任务记录，不改时间。
    second = await set_counter_evidence(
        session,
        int(cluster.id),
        f"  {cleaned}  ",
        settings=_settings(),
        config=load_cluster_config(),
    )
    assert second.changed is False and second.task_run_id is None
    assert await _count(session, TaskRun) == 1
    await session.refresh(cluster)
    assert cluster.updated_at == old_time and cluster.counter_evidence == cleaned

    # 已发布簇拒绝；不存在簇拒绝。
    cluster.status = "published"
    await session.commit()
    with pytest.raises(ClusterReviewError, match="DR-043"):
        await set_counter_evidence(
            session, int(cluster.id), "新的反证", settings=_settings(), config=load_cluster_config()
        )
    with pytest.raises(ClusterReviewError, match="簇不存在"):
        await set_counter_evidence(
            session, 999999, "新的反证", settings=_settings(), config=load_cluster_config()
        )
    await session.refresh(cluster)
    assert cluster.counter_evidence == cleaned

    # 空/超长/控制字符由清洗单测覆盖；这里确认真实库入口不写入。
    cluster.status = "draft"
    await session.commit()
    with pytest.raises(ClusterReviewError):
        await set_counter_evidence(
            session, int(cluster.id), "   ", settings=_settings(), config=load_cluster_config()
        )
    await session.refresh(cluster)
    assert cluster.counter_evidence == cleaned and await _count(session, TaskRun) == 1


# ------------------------------------------------------------------ AC-6 操作人


async def test_ac6_operator_admin_bootstrap_and_guards(session: AsyncSession) -> None:
    """管理员引导：缺配置退出 1、超长拒绝、停用/非管理员拒绝、合规复用不重复建。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    cluster, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1600,
        prefix="operator",
        evidence_count=5,
        product_count=3,
    )
    cid = int(cluster.id)

    with pytest.raises(OperatorConfigError) as exc_email:
        await publish_clusters(
            session, [cid], settings=_settings(email=""), config=load_cluster_config()
        )
    assert "ADMIN_EMAIL" in str(exc_email.value) and SECRET not in str(exc_email.value)

    secret2 = "Sensitive-Pass-999!"
    with pytest.raises(OperatorConfigError) as exc_pass:
        await publish_clusters(
            session,
            [cid],
            settings=_settings(password=""),
            config=load_cluster_config(),
        )
    assert "ADMIN_INIT_PASSWORD" in str(exc_pass.value)

    long_secret = "a" * 73
    with pytest.raises(OperatorConfigError) as exc_len:
        await resolve_operator_admin(session, settings=_settings(password=long_secret))
    assert "72" in str(exc_len.value) and long_secret not in str(exc_len.value)

    await session.rollback()
    assert await _count(session, AppUser) == 0
    await session.refresh(cluster)
    assert cluster.status == "draft" and cluster.version == 0

    # 同邮箱存在但被停用 → 拒绝，不自动启用/提权。
    user = AppUser(email=EMAIL, password_hash="hash", role="admin", is_active=False)
    session.add(user)
    await session.commit()
    user_id = int(user.id)
    with pytest.raises(ClusterReviewError, match="管理员用户不可用"):
        await publish_clusters(session, [cid], settings=_settings(), config=load_cluster_config())
    await session.rollback()
    await session.refresh(cluster)
    assert cluster.status == "draft" and cluster.version == 0
    assert await _count(session, ClusterVersion) == 0
    assert await _count(session, AppUser) == 1

    # 启用但角色是普通用户 → 拒绝，不自动提权。
    user = await session.get(AppUser, user_id)
    assert user is not None
    user.is_active = True
    user.role = "user"
    await session.commit()
    with pytest.raises(ClusterReviewError, match="管理员用户不可用"):
        await publish_clusters(session, [cid], settings=_settings(), config=load_cluster_config())
    await session.rollback()
    await session.refresh(cluster)
    assert cluster.status == "draft" and cluster.version == 0

    # 合规管理员复用，不重复创建。
    user = await session.get(AppUser, user_id)
    assert user is not None
    user.role = "admin"
    await session.commit()
    summary = await publish_clusters(
        session, [cid], settings=_settings(), config=load_cluster_config()
    )
    assert len(summary.published) == 1
    await session.refresh(cluster)
    assert cluster.published_by == user_id
    assert await _count(session, AppUser) == 1
    assert secret2 not in json.dumps(asdict(summary), ensure_ascii=False, default=str)


# ------------------------------------------------------------------ AC-7 dry-run


async def test_ac7_dry_run_no_writes_no_admin_creation(session: AsyncSession) -> None:
    """dry-run 只做校验：不写 cluster/cluster_version/app_user，不依赖管理员配置。"""
    category = await _add_category(session)
    theme = await _add_theme(session)
    good, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1700,
        prefix="dry-good",
        evidence_count=5,
        product_count=3,
    )
    bad, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1720,
        prefix="dry-bad",
        evidence_count=4,
        product_count=3,
    )
    missing_settings = _settings(email="", password="")

    ok = await publish_clusters(
        session,
        [int(good.id)],
        dry_run=True,
        settings=missing_settings,
        config=load_cluster_config(),
    )
    assert ok.dry_run is True and ok.blocked == []
    assert len(ok.published) == 1 and ok.published[0].id == int(good.id)
    assert ok.published[0].version == 1 and ok.published[0].status == "draft"

    blocked = await publish_clusters(
        session,
        [int(good.id), int(bad.id)],
        dry_run=True,
        settings=missing_settings,
        config=load_cluster_config(),
    )
    assert blocked.dry_run is True and blocked.blocked[0].cluster_id == int(bad.id)
    # dry-run 要求输出每个 ID：通过校验的仍在 published 候选中，失败的在 blocked。
    assert [i.id for i in blocked.published] == [int(good.id)]

    await session.refresh(good)
    await session.refresh(bad)
    assert good.status == "draft" and good.version == 0 and good.published_at is None
    assert bad.status == "draft" and bad.version == 0
    assert await _count(session, ClusterVersion) == 0
    assert await _count(session, AppUser) == 0

    small = load_cluster_config().model_copy(update={"publish_batch_max": 2})
    with pytest.raises(ClusterReviewError, match="单次最多发布 2 个簇"):
        await publish_clusters(
            session, [int(good.id), int(bad.id), 999999], dry_run=True, config=small
        )


# ------------------------------------------------------------------ 跨链路业务场景


async def test_business_scenario_merge_metrics_counter_publish_visible(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """小规模业务链路：合并 → 指标 → 反证 → 发布 → 前台查询；全程不调用模型。"""
    import app.llm as llm_module

    def _forbidden_llm(*args, **kwargs):
        raise AssertionError("收口审核链路不允许调用模型")

    monkeypatch.setattr(llm_module, "create_llm_client", _forbidden_llm)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))

    category = await _add_category(session)
    theme = await _add_theme(session)
    a, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1800,
        prefix="chain-a",
        evidence_count=3,
        product_count=2,
    )
    b, _ = await _seed_cluster(
        session,
        category_id=int(category.id),
        theme_id=int(theme.id),
        start_track=1810,
        prefix="chain-b",
        evidence_count=2,
        product_count=2,
    )

    merged = await merge_clusters(session, int(b.id), int(a.id))
    assert merged.target_version == 1 and merged.target_evidence_count == 5
    assert merged.target_product_count == 4

    metrics = await compute_metrics(session)
    assert metrics.status == "success" and metrics.data_cutoff == D
    await session.refresh(a)
    assert a.gap_score is not None and a.evidence_count == 5 and a.product_count == 4

    written = await set_counter_evidence(
        session,
        int(a.id),
        "有用户说“可以接受”（证据 1）。",
        settings=_settings(),
        config=load_cluster_config(),
    )
    assert written.changed is True

    published = await publish_clusters(
        session, [int(a.id)], settings=_settings(), config=load_cluster_config()
    )
    assert published.blocked == [] and len(published.published) == 1
    new_version = published.published[0].version
    assert new_version == 2

    visible = await list_published_clusters(session)
    assert [int(c.id) for c in visible] == [int(a.id)]
    assert visible[0].status == "published" and visible[0].version == 2
    assert visible[0].counter_evidence == "有用户说“可以接受”（证据 1）。"

    snap = (await session.execute(select(ClusterVersion))).scalar_one()
    assert snap.cluster_id == int(a.id) and snap.version == 2
    assert snap.snapshot["gap_score"] is not None
    assert snap.snapshot["counter_evidence"] == "有用户说“可以接受”（证据 1）。"
    assert not (tmp_path / "logs" / "llm_calls.jsonl").exists()


# ------------------------------------------------------------------ CLI


def test_cli_review_commands_exit_codes_and_outputs(
    migrated_db: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI 退出码：成功 0、门禁/状态非法 2、缺管理员配置 1；--dry-run/--json 输出可用。"""
    from app import cli, services
    from app.config import get_settings
    from app.db import reset_engine

    get_settings.cache_clear()
    reset_engine()
    asyncio.run(_truncate(migrated_db))

    async def _prepare() -> tuple[int, int, int]:
        engine = create_async_engine(migrated_db)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as s:
                category = await _add_category(s)
                theme = await _add_theme(s)
                good, _ = await _seed_cluster(
                    s,
                    category_id=int(category.id),
                    theme_id=int(theme.id),
                    start_track=1900,
                    prefix="cli-good",
                    evidence_count=5,
                    product_count=3,
                )
                bad, _ = await _seed_cluster(
                    s,
                    category_id=int(category.id),
                    theme_id=int(theme.id),
                    start_track=1920,
                    prefix="cli-bad",
                    evidence_count=4,
                    product_count=3,
                )
                draft2, _ = await _seed_cluster(
                    s,
                    category_id=int(category.id),
                    theme_id=int(theme.id),
                    start_track=1940,
                    prefix="cli-draft2",
                    evidence_count=5,
                    product_count=3,
                )
                return int(good.id), int(bad.id), int(draft2.id)
        finally:
            await engine.dispose()

    good_id, bad_id, draft2_id = asyncio.run(_prepare())
    reset_engine()

    review_module = services.cluster_review
    monkeypatch.setattr(review_module, "get_settings", lambda: _settings())

    assert (
        cli.main(
            [
                "clusters",
                "set-counter-evidence",
                str(good_id),
                "--text",
                "  有用户说“也能接受”（证据 9671）。 ",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "反证已写入簇" in out and str(good_id) in out

    assert cli.main(["clusters", "publish", str(good_id), "--dry-run", "--json"]) == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["dry_run"] is True and dry_out["published"][0]["id"] == good_id
    assert dry_out["blocked"] == []

    assert cli.main(["clusters", "publish", str(bad_id)]) == 2
    captured = capsys.readouterr()
    assert "证据不足 5 条（当前 4 条）" in captured.err

    assert cli.main(["clusters", "publish", str(good_id), "--json"]) == 0
    real_out = json.loads(capsys.readouterr().out)
    assert real_out["dry_run"] is False and real_out["published"][0]["status"] == "published"

    assert cli.main(["clusters", "publish", str(good_id)]) == 2
    captured = capsys.readouterr()
    assert "仅草稿簇可发布" in captured.err

    # 缺管理员初始密码：退出码 1，错误信息只点键名，不泄露密码值。
    monkeypatch.setattr(review_module, "get_settings", lambda: _settings(password=""))
    assert (
        cli.main(["clusters", "set-counter-evidence", str(draft2_id), "--text", "补一条反证。"])
        == 1
    )
    captured = capsys.readouterr()
    assert "ADMIN_INIT_PASSWORD" in captured.err and SECRET not in captured.err

    reset_engine()
    asyncio.run(_truncate(migrated_db))
