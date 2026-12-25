"""DR-021 主题归类的集成测试（真库 `demand_radar_test`）。

覆盖 GWT-1 ~ GWT-4、幂等重跑、limit、reclassify、候选池状态流转、种子导入、task_run 与 CLI。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.catalog import Evidence, Product
from app.models.tasks import TaskRun
from app.models.theme import Theme, ThemeCandidate
from app.services.themes import classify_pending, list_themes, seed_themes

ADS_KEYWORDS = ("开屏", "广告", "弹窗", "会员墙")


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE product, category, theme, theme_candidate, raw_review, evidence, "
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
        await _truncate(migrated_db)  # 测试临时数据用后即清


async def _add_product(session, track_id: int = 1483024444, name: str = "喵喵记账") -> Product:
    product = Product(itunes_track_id=track_id, name=name)
    session.add(product)
    await session.flush()
    return product


async def _add_theme(
    session,
    code: str = "ads_wall",
    name: str = "开屏广告与会员墙",
    *,
    keywords: tuple[str, ...] = ADS_KEYWORDS,
    regex_patterns: tuple[str, ...] = (),
    priority: int = 90,
    is_active: bool = True,
    parent_id: int | None = None,
) -> Theme:
    theme = Theme(
        code=code,
        name=name,
        keywords=list(keywords),
        regex_patterns=list(regex_patterns),
        priority=priority,
        is_active=is_active,
        parent_id=parent_id,
    )
    session.add(theme)
    await session.flush()
    return theme


async def _add_evidence(
    session,
    product_id: int,
    body: str,
    *,
    source_ref: str = "r1",
    summary: str | None = None,
) -> Evidence:
    ev = Evidence(
        product_id=product_id,
        source="appstore_review",
        channel="app_store",
        source_ref=source_ref,
        source_url=f"https://example.com/{source_ref}",
        body=body,
        summary_60=summary if summary is not None else body[:60],
        review_date=date(2026, 12, 20),
        dedup_hash=hashlib.sha256(source_ref.encode()).hexdigest(),
        env="live",
    )
    session.add(ev)
    await session.flush()
    return ev


async def _runs(session, task_name: str) -> list[TaskRun]:
    result = await session.execute(
        select(TaskRun).where(TaskRun.task_name == task_name).order_by(TaskRun.id)
    )
    return list(result.scalars().all())


async def _candidates(session) -> list[ThemeCandidate]:
    result = await session.execute(select(ThemeCandidate).order_by(ThemeCandidate.id))
    return list(result.scalars().all())


# ------------------------------------------------------------------ GWT-1


async def test_gwt1_evidence_with_ad_text_is_classified(session) -> None:
    """GWT-1：关键词命中 → theme_id 指向该主题；归类时间与审计落库；task_run 摘要正确。"""
    product = await _add_product(session)
    ads = await _add_theme(session)
    ev = await _add_evidence(session, product.id, "每次打开都要看 5 秒广告")
    await session.commit()

    summary = await classify_pending(session)

    assert summary.status == "success"
    assert summary.scanned == 1 and summary.matched == 1 and summary.unmatched == 0
    assert summary.candidates_added == 0 and summary.candidates_resolved == 0
    await session.refresh(ev)
    assert ev.theme_id == ads.id
    assert ev.theme_classified_at is not None
    assert ev.theme_audit is not None
    assert ev.theme_audit["winner"] == "ads_wall"
    assert ev.theme_audit["matched"][0]["hits"] == ["keyword:广告"]
    assert await _candidates(session) == []

    runs = await _runs(session, "classify_themes")
    assert len(runs) == 1
    assert runs[0].status == "success"
    assert runs[0].source == "theme_rules"
    assert runs[0].added_count == 1
    detail = json.loads(runs[0].error_message or "{}")
    assert detail["scanned"] == 1 and detail["matched"] == 1
    assert detail["unmatched"] == 0 and detail["reclassify"] is False


# ------------------------------------------------------------------ GWT-2


async def test_gwt2_priority_wins_and_loser_recorded_in_audit(session) -> None:
    """GWT-2：同时命中两个主题，取 priority 高者，落选主题写进 theme_audit。"""
    product = await _add_product(session)
    ads = await _add_theme(session, "ads_wall", "开屏广告与会员墙", keywords=("广告",), priority=90)
    await _add_theme(session, "ui_ux", "界面与易用性", keywords=("广告", "难用"), priority=50)
    ev = await _add_evidence(session, product.id, "广告太多而且难用")
    await session.commit()

    summary = await classify_pending(session)

    assert summary.matched == 1
    await session.refresh(ev)
    assert ev.theme_id == ads.id
    audit = ev.theme_audit
    assert audit is not None and audit["winner"] == "ads_wall"
    assert [m["code"] for m in audit["matched"]] == ["ads_wall", "ui_ux"]
    assert set(audit["matched"][1]["hits"]) == {"keyword:广告", "keyword:难用"}


# ------------------------------------------------------------------ GWT-3


async def test_gwt3_keyword_change_in_db_takes_effect_next_run_without_restart(session) -> None:
    """GWT-3：直接改库里的关键词，不重启进程，下一条证据归类即按新词生效。"""
    product = await _add_product(session)
    ads = await _add_theme(session, keywords=ADS_KEYWORDS, priority=90)
    first = await _add_evidence(session, product.id, "一打开就摇一摇跳走", source_ref="r1")
    await session.commit()

    s1 = await classify_pending(session)
    assert s1.unmatched == 1
    await session.refresh(first)
    assert first.theme_id is None

    # 模拟运营改词：直接更新同一行
    ads.keywords = [*ADS_KEYWORDS, "摇一摇"]
    second = await _add_evidence(session, product.id, "一打开就摇一摇跳走", source_ref="r2")
    await session.commit()

    s2 = await classify_pending(session)
    assert s2.scanned == 1 and s2.matched == 1
    await session.refresh(second)
    assert second.theme_id == ads.id
    assert "keyword:摇一摇" in second.theme_audit["matched"][0]["hits"]


# ------------------------------------------------------------------ GWT-4


async def test_gwt4_unmatched_stays_null_and_enters_candidate_pool(session) -> None:
    """GWT-4：不命中任何主题 → theme_id 为空、进候选池（pending），不归到其他桶。"""
    product = await _add_product(session)
    await _add_theme(session, keywords=ADS_KEYWORDS, priority=90)
    ev = await _add_evidence(
        session,
        product.id,
        "整体还行，就是希望别太占内存",
        source_ref="r1",
        summary="整体还行，就是希望别太占内存",
    )
    await session.commit()

    summary = await classify_pending(session)

    assert summary.unmatched == 1 and summary.matched == 0
    assert summary.candidates_added == 1
    await session.refresh(ev)
    assert ev.theme_id is None
    assert ev.theme_classified_at is not None
    assert ev.theme_audit == {"winner": None, "matched": []}
    candidates = await _candidates(session)
    assert len(candidates) == 1
    c = candidates[0]
    assert c.evidence_id == ev.id and c.product_id == product.id
    assert c.status == "pending" and c.resolved_theme_id is None
    assert c.snippet == ev.summary_60 and len(c.snippet) <= 60


async def test_unmatched_snippet_truncated_to_60(session) -> None:
    """候选池 snippet 最多 60 字（红线 3.6）。"""
    product = await _add_product(session)
    body = "这" * 200
    ev = await _add_evidence(session, product.id, body, source_ref="r1", summary="这" * 60)
    await session.commit()

    await classify_pending(session)

    c = (await _candidates(session))[0]
    assert len(c.snippet) <= 60
    assert c.snippet == ev.summary_60


async def test_rerun_does_not_rescan_or_duplicate_candidates(session) -> None:
    """已归类标记生效：再跑扫描 0 条、候选不重复。"""
    product = await _add_product(session)
    await _add_theme(session, keywords=ADS_KEYWORDS, priority=90)
    await _add_evidence(session, product.id, "不匹配的普通内容", source_ref="r1")
    await _add_evidence(session, product.id, "每次打开都要看 5 秒广告", source_ref="r2")
    await session.commit()

    first = await classify_pending(session)
    assert first.scanned == 2 and first.matched == 1 and first.unmatched == 1

    second = await classify_pending(session)
    assert second.scanned == 0 and second.matched == 0
    assert second.candidates_added == 0
    assert len(await _candidates(session)) == 1
    assert len(await _runs(session, "classify_themes")) == 2


async def test_limit_only_processes_n_rows(session) -> None:
    """`limit` 只处理前 N 条，剩余保持未归类标记。"""
    product = await _add_product(session)
    await _add_theme(session, keywords=ADS_KEYWORDS, priority=90)
    evs = []
    for i in range(3):
        evs.append(await _add_evidence(session, product.id, f"广告第{i}次出现", source_ref=f"r{i}"))
    await session.commit()

    summary = await classify_pending(session, limit=2)

    assert summary.scanned == 2 and summary.matched == 2
    for ev in evs:
        await session.refresh(ev)
    assert evs[0].theme_classified_at is not None and evs[1].theme_classified_at is not None
    assert evs[2].theme_classified_at is None and evs[2].theme_id is None


async def test_reclassify_all_recomputes_existing_and_resolves_candidate(session) -> None:
    """`--all` 全量重算：先前未命中进候选的证据在主题启用后被归类，候选转 resolved。"""
    product = await _add_product(session)
    theme = await _add_theme(session, keywords=ADS_KEYWORDS, priority=90, is_active=False)
    ev = await _add_evidence(session, product.id, "每次打开都要看 5 秒广告")
    other = await _add_evidence(session, product.id, "不相关的内容", source_ref="r2")
    await session.commit()

    s1 = await classify_pending(session)
    assert s1.unmatched == 2 and s1.candidates_added == 2

    theme.is_active = True
    await session.commit()

    s2 = await classify_pending(session, reclassify=True)
    assert s2.scanned == 2 and s2.matched == 1 and s2.unmatched == 1
    assert s2.reclassify is True
    assert s2.candidates_resolved == 1
    assert s2.candidates_added == 0  # other 已有候选，刷新不算新增

    await session.refresh(ev)
    await session.refresh(other)
    assert ev.theme_id == theme.id
    assert other.theme_id is None
    resolved = (
        await session.execute(select(ThemeCandidate).where(ThemeCandidate.evidence_id == ev.id))
    ).scalar_one()
    assert resolved.status == "resolved" and resolved.resolved_theme_id == theme.id
    pending = (
        await session.execute(select(ThemeCandidate).where(ThemeCandidate.evidence_id == other.id))
    ).scalar_one()
    assert pending.status == "pending" and pending.resolved_theme_id is None
    assert len(await _candidates(session)) == 2


async def test_ignored_candidate_stays_ignored_when_evidence_later_matches(session) -> None:
    """运营标为 ignored 的候选，即使之后规则命中该证据也不被改写（只处理 pending）。"""
    product = await _add_product(session)
    theme = await _add_theme(session, keywords=ADS_KEYWORDS, priority=90, is_active=False)
    ev = await _add_evidence(session, product.id, "每次打开都要看 5 秒广告")
    await session.commit()

    await classify_pending(session)
    candidate = (await _candidates(session))[0]
    candidate.status = "ignored"
    await session.commit()

    theme.is_active = True
    await session.commit()
    summary = await classify_pending(session, reclassify=True)
    assert summary.matched == 1 and summary.candidates_resolved == 0
    await session.refresh(ev)
    assert ev.theme_id == theme.id
    await session.refresh(candidate)
    assert candidate.status == "ignored" and candidate.resolved_theme_id is None


async def test_reclassify_all_can_clear_stale_theme(session) -> None:
    """全量重算时，规则不再命中会清掉旧 theme_id 并重新进候选。"""
    product = await _add_product(session)
    theme = await _add_theme(session, keywords=ADS_KEYWORDS, priority=90)
    ev = await _add_evidence(session, product.id, "每次打开都要看 5 秒广告")
    await session.commit()

    await classify_pending(session)
    await session.refresh(ev)
    assert ev.theme_id == theme.id

    theme.keywords = ["完全不相关的词"]
    await session.commit()
    summary = await classify_pending(session, reclassify=True)
    assert summary.matched == 0 and summary.unmatched == 1
    await session.refresh(ev)
    assert ev.theme_id is None
    assert ev.theme_audit == {"winner": None, "matched": []}
    assert (await _candidates(session))[0].status == "pending"


# ------------------------------------------------------------------ 种子 / 列表 / 任务失败


async def test_seed_themes_idempotent_does_not_overwrite_and_sets_parent(session, tmp_path) -> None:
    """seed：按 code 幂等；已存在的主题不覆盖（保留运营修改）；parent_code 转 parent_id。"""
    seed = tmp_path / "themes.seed.yaml"
    seed.write_text(
        "themes:\n"
        "  - code: ads\n"
        "    name: 广告\n"
        "    priority: 90\n"
        "    keywords: [广告]\n"
        "  - code: ads_child\n"
        "    name: 广告子类\n"
        "    parent_code: ads\n"
        "    priority: 10\n"
        "    keywords: [弹窗]\n",
        encoding="utf-8",
    )
    first = await seed_themes(session, path=seed)
    assert (first.inserted, first.existing) == (2, 0)
    parent = (await session.execute(select(Theme).where(Theme.code == "ads"))).scalar_one()
    child = (await session.execute(select(Theme).where(Theme.code == "ads_child"))).scalar_one()
    assert child.parent_id == parent.id

    parent.keywords = ["会员"]
    await session.commit()
    second = await seed_themes(session, path=seed)
    assert (second.inserted, second.existing) == (0, 2)
    await session.refresh(parent)
    assert parent.keywords == ["会员"]


async def test_seed_themes_rejects_unknown_parent(session, tmp_path) -> None:
    """parent_code 不存在 → ValueError，不静默丢失父级。"""
    seed = tmp_path / "bad.seed.yaml"
    seed.write_text(
        "themes:\n"
        "  - code: child\n"
        "    name: 子类\n"
        "    parent_code: missing\n"
        "    keywords: [广告]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        await seed_themes(session, path=seed)


async def test_list_themes_orders_by_priority_desc_then_id(session) -> None:
    """list_themes：priority 降序、id 升序，字段完整。"""
    await _add_theme(session, "low", "低优", keywords=("a",), priority=1)
    await _add_theme(session, "high", "高优", keywords=("b",), priority=99)
    await _add_theme(session, "mid", "中优", keywords=("c",), priority=50)
    await session.commit()

    views = await list_themes(session)
    assert [v.code for v in views] == ["high", "mid", "low"]
    assert views[0].keywords == ["b"] and views[0].priority == 99 and views[0].is_active is True


async def test_task_run_marked_failed_when_classify_raises(session, monkeypatch) -> None:
    """处理中异常：task_run 标 failed 并原样上抛（不吞异常）。"""
    product = await _add_product(session)
    await _add_theme(session)
    await _add_evidence(session, product.id, "广告")
    await session.commit()

    from app.services import themes as themes_module

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(themes_module, "classify_text", _boom)
    with pytest.raises(RuntimeError):
        await classify_pending(session)

    runs = await _runs(session, "classify_themes")
    assert len(runs) == 1 and runs[0].status == "failed"
    assert "boom" in (runs[0].error_message or "")


# ------------------------------------------------------------------ CLI


def test_cli_themes_seed_list_classify(
    migrated_db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI：`themes seed` 灌 13 个初始主题；`list --json` 可读；`classify` 归类并可重跑。"""
    from app import cli
    from app.config import get_settings
    from app.db import get_session_factory, reset_engine

    get_settings.cache_clear()
    reset_engine()
    asyncio.run(_truncate(migrated_db))

    assert cli.main(["themes", "seed"]) == 0
    seeded = json.loads(capsys.readouterr().out)
    assert seeded == {"inserted": 13, "existing": 0}

    assert cli.main(["themes", "list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 13 and listed[0]["priority"] == 90

    async def _prepare_evidence() -> None:
        async with get_session_factory()() as s:
            s.add(Product(itunes_track_id=1483024444, name="喵喵记账"))
            await s.flush()
            product = (await s.execute(select(Product))).scalars().first()
            assert product is not None
            await _add_evidence(s, int(product.id), "每次打开都要看 5 秒广告", source_ref="r1")
            await s.commit()

    reset_engine()
    asyncio.run(_prepare_evidence())
    reset_engine()

    assert cli.main(["themes", "classify"]) == 0
    classified = json.loads(capsys.readouterr().out)
    assert classified["status"] == "success"
    assert classified["scanned"] == 1 and classified["matched"] == 1

    assert cli.main(["themes", "classify"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["scanned"] == 0

    async def _check() -> tuple[int, int, int]:
        async with get_session_factory()() as s:
            themes = (await s.execute(select(func.count()).select_from(Theme))).scalar_one()
            ev = (await s.execute(select(Evidence))).scalars().one()
            run_count = (await s.execute(select(func.count()).select_from(TaskRun))).scalar_one()
            return int(themes), int(ev.theme_id or 0), int(run_count)

    reset_engine()
    themes_n, theme_id, run_count = asyncio.run(_check())
    assert themes_n == 13 and theme_id > 0 and run_count == 2
    reset_engine()
    asyncio.run(_truncate(migrated_db))
