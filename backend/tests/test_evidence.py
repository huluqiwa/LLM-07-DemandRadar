"""DR-013 证据清洗、去重与嵌入的集成测试（真库 `demand_radar_test` + 假 Embedder）。

覆盖 GWT-1 ~ GWT-5、幂等重跑、limit、task_run 记录与 CLI 退出码。
"""

from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.embedding import DIMENSION, EmbeddingError
from app.models.catalog import Evidence, Product, RawReview
from app.models.tasks import TaskRun
from app.services.evidence import embed_pending, normalize_pending


class FakeEmbedder:
    """记录每次输入文本的假嵌入器；`fail=True` 时模拟服务不可用。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.fail:
            raise EmbeddingError("embedding service unavailable (fake)")
        return [[float(len(texts))] + [0.0] * (DIMENSION - 1) for _ in texts]

    async def aclose(self) -> None:
        return None


def _entry(
    *,
    review_id: str,
    updated: str = "2026-12-11T22:30:00-07:00",
    content: str = "广告太多，点不进去主页",
    rating: str | None = "1",
    author_uri: str | None = "https://itunes.apple.com/cn/reviews/id2005280746",
) -> dict:
    """构造一条与真实 RSS 同形状的 payload。"""
    entry: dict = {
        "id": {"label": review_id},
        "content": {"label": content},
        "updated": {"label": updated},
        "link": {
            "attributes": {
                "href": "https://itunes.apple.com/cn/review?id=1483024444&type=Purple%20Software"
            }
        },
        "im:version": {"label": "5.2.6"},
    }
    if rating is not None:
        entry["im:rating"] = {"label": rating}
    if author_uri is not None:
        entry["author"] = {"uri": {"label": author_uri}, "name": {"label": "某用户"}}
    return entry


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE product, category, raw_review, evidence, task_state, task_run "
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
        await _truncate(migrated_db)  # 测试临时数据用后即清（说明书 8.3.9）


async def _add_product(session, track_id: int = 1483024444, name: str = "喵喵记账") -> Product:
    product = Product(itunes_track_id=track_id, name=name)
    session.add(product)
    await session.flush()
    return product


async def _add_raw(session, product_id: int, source_ref: str, payload: dict) -> None:
    session.add(RawReview(product_id=product_id, source_ref=source_ref, payload=payload))
    await session.flush()


async def _evidence_rows(session) -> list[Evidence]:
    return list((await session.execute(select(Evidence).order_by(Evidence.id))).scalars().all())


async def _runs(session, task_name: str) -> list[TaskRun]:
    result = await session.execute(
        select(TaskRun).where(TaskRun.task_name == task_name).order_by(TaskRun.id)
    )
    return list(result.scalars().all())


# ------------------------------------------------------------------ GWT-1


async def test_gwt1_normalize_writes_evidence_with_utc8_date(session) -> None:
    """GWT-1：UTC+8 业务日、published_raw 原串、正文/摘要/来源/评分落库，task_run 记新增数。"""
    product = await _add_product(session)
    await _add_raw(session, product.id, "r1", _entry(review_id="r1"))
    await session.commit()

    summary = await normalize_pending(session)

    assert summary.status == "success"
    assert summary.scanned == 1 and summary.created == 1
    rows = await _evidence_rows(session)
    assert len(rows) == 1
    ev = rows[0]
    assert ev.product_id == product.id
    assert ev.review_date == date(2026, 12, 12)
    assert ev.published_raw == "2026-12-11T22:30:00-07:00"
    assert ev.rating == 1
    assert ev.app_version == "5.2.6"
    assert ev.source == "appstore_review"
    assert ev.channel == "app_store"
    assert ev.source_ref == "r1"
    assert ev.env == "live"
    assert ev.embedding is None
    assert ev.summary_60 == "广告太多，点不进去主页"

    runs = await _runs(session, "normalize_evidence")
    assert len(runs) == 1
    assert runs[0].status == "success"
    assert runs[0].added_count == 1
    detail = json.loads(runs[0].error_message or "{}")
    assert detail["scanned"] == 1 and detail["created"] == 1


# ------------------------------------------------------------------ GWT-2


async def test_gwt2_same_comment_from_two_pages_lands_once(session) -> None:
    """GWT-2：同一评论被两页返回（source_ref 不同，产品/作者/日期/正文相同）→ evidence 仅 1 条。"""
    product = await _add_product(session)
    await _add_raw(session, product.id, "page1-r1", _entry(review_id="page1-r1"))
    await _add_raw(session, product.id, "page2-r1", _entry(review_id="page2-r1"))
    await session.commit()

    summary = await normalize_pending(session)

    assert summary.status == "success"
    assert summary.scanned == 2
    assert summary.created == 1
    assert summary.merged_duplicates == 1
    count = (await session.execute(select(func.count()).select_from(Evidence))).scalar_one()
    assert count == 1


async def test_normalize_rerun_is_idempotent(session) -> None:
    """重跑 normalize：已入证据的 raw_review 不再被扫（scanned=0 / created=0），不产生重复行。"""
    product = await _add_product(session)
    await _add_raw(session, product.id, "r1", _entry(review_id="r1"))
    await session.commit()
    await normalize_pending(session)

    again = await normalize_pending(session)

    assert again.scanned == 0 and again.created == 0
    assert len(await _evidence_rows(session)) == 1


async def test_normalize_skips_unusable_and_honours_limit(session) -> None:
    """坏 payload 计 skipped 不中断整批；`limit` 限制本次扫描条数。"""
    product = await _add_product(session)
    await _add_raw(session, product.id, "bad", {"id": {"label": "bad"}})
    await _add_raw(session, product.id, "r1", _entry(review_id="r1"))
    await _add_raw(session, product.id, "r2", _entry(review_id="r2", content="升级后闪退"))
    await session.commit()

    first = await normalize_pending(session, limit=2)
    assert first.scanned == 2
    assert first.skipped == 1
    assert first.created == 1

    second = await normalize_pending(session)
    # 坏 payload 没有落证据行，仍会被重扫（每次都计 skipped）；剩下那条正常入库
    assert second.scanned == 2 and second.skipped == 1 and second.created == 1


# ------------------------------------------------------------------ GWT-3


async def test_gwt3_embedding_unavailable_keeps_evidence_and_marks_pending(session) -> None:
    """GWT-3：嵌入不可用 → 证据仍在库、embedding NULL（无零向量）、task_run degraded 记待嵌入数。"""
    product = await _add_product(session)
    await _add_raw(session, product.id, "r1", _entry(review_id="r1"))
    await _add_raw(session, product.id, "r2", _entry(review_id="r2", content="闪退"))
    await session.commit()
    await normalize_pending(session)

    embedder = FakeEmbedder(fail=True)
    summary = await embed_pending(session, embedder)

    assert summary.status == "degraded"
    assert summary.embedded == 0
    assert summary.pending == 2
    assert len(embedder.calls) == 1  # 服务不可用即停，不逐批硬试

    rows = await _evidence_rows(session)
    assert len(rows) == 2
    assert all(ev.embedding is None for ev in rows)

    runs = await _runs(session, "embed_pending")
    assert len(runs) == 1
    assert runs[0].status == "degraded"
    assert runs[0].added_count == 0
    assert json.loads(runs[0].error_message or "{}")["pending_embedding"] == 2


async def test_embed_pending_with_no_pending_rows_is_success_no_call(session) -> None:
    """没有待嵌入行：success、0 条、不调嵌入服务。"""
    embedder = FakeEmbedder()
    summary = await embed_pending(session, embedder)
    assert summary.status == "success"
    assert summary.embedded == 0 and summary.pending == 0
    assert embedder.calls == []


# ------------------------------------------------------------------ GWT-4


async def test_gwt4_rerun_after_recovery_only_fills_null_embeddings(session) -> None:
    """GWT-4：先嵌 1 条（limit=1），恢复后重跑只补剩余 2 条，已有向量不重算、不被覆盖。"""
    product = await _add_product(session)
    for i, body in enumerate(["广告太多", "会员太贵", "总是闪退"], start=1):
        await _add_raw(session, product.id, f"r{i}", _entry(review_id=f"r{i}", content=body))
    await session.commit()
    await normalize_pending(session)

    first = await embed_pending(session, FakeEmbedder(), batch_size=8, limit=1)
    assert first.status == "success"
    assert first.embedded == 1 and first.pending == 2

    rows_after_first = await _evidence_rows(session)
    first_vec = list(rows_after_first[0].embedding)
    assert first_vec is not None and len(first_vec) == DIMENSION
    assert rows_after_first[1].embedding is None and rows_after_first[2].embedding is None

    embedder = FakeEmbedder()
    second = await embed_pending(session, embedder, batch_size=8)
    assert second.status == "success"
    assert second.embedded == 2 and second.pending == 0
    # 只把缺向量的两条送去嵌入，已有向量的那条没被重算
    assert embedder.calls == [["会员太贵", "总是闪退"]]

    rows_after_second = await _evidence_rows(session)
    assert list(rows_after_second[0].embedding) == first_vec
    assert all(ev.embedding is not None for ev in rows_after_second)
    runs = await _runs(session, "embed_pending")
    assert [r.added_count for r in runs] == [1, 2]


async def test_embed_pending_batches_by_batch_size(session) -> None:
    """批大小 ≤8：10 条待嵌入 → 2 批（8 + 2），嵌入文本截断到 embed_max_chars。"""
    product = await _add_product(session)
    long_body = "字" * 500
    for i in range(1, 11):
        body = long_body if i == 1 else f"评论{i}"
        await _add_raw(
            session,
            product.id,
            f"r{i}",
            _entry(review_id=f"r{i}", content=body, author_uri=f"author-{i}"),
        )
    await session.commit()
    await normalize_pending(session)

    embedder = FakeEmbedder()
    summary = await embed_pending(session, embedder, batch_size=8)

    assert summary.embedded == 10 and summary.pending == 0
    assert [len(c) for c in embedder.calls] == [8, 2]
    assert len(embedder.calls[0][0]) == 300  # 截断到 embed_max_chars=300


# ------------------------------------------------------------------ GWT-5


async def test_gwt5_long_body_only_summary_is_short(session) -> None:
    """GWT-5：超长评论正文截到 1000、摘要 ≤60 字（59 + …），摘要不等于正文。"""
    product = await _add_product(session)
    long_text = "这个记账软件广告实在太多了" * 80
    await _add_raw(session, product.id, "r1", _entry(review_id="r1", content=long_text))
    await session.commit()
    await normalize_pending(session)

    ev = (await _evidence_rows(session))[0]
    assert len(ev.body) == 1000
    assert ev.summary_60 is not None
    assert len(ev.summary_60) == 60
    assert ev.summary_60.endswith("…")
    assert ev.summary_60 != ev.body


# ------------------------------------------------------------------ CLI


def test_cli_evidence_normalize_and_embed(
    migrated_db: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI：`evidence normalize` 入库；`evidence embed` 走假嵌入器补向量；不可用时退出码 1。"""
    from app import cli
    from app.config import get_settings
    from app.db import get_session_factory, reset_engine

    async def _prepare() -> int:
        await _truncate(migrated_db)
        async with get_session_factory()() as s:
            product = Product(itunes_track_id=1483024444, name="喵喵记账")
            s.add(product)
            await s.flush()
            s.add(RawReview(product_id=product.id, source_ref="r1", payload=_entry(review_id="r1")))
            await s.commit()
            return int(product.id)

    get_settings.cache_clear()
    reset_engine()
    product_id = asyncio.run(_prepare())
    reset_engine()

    assert cli.main(["evidence", "normalize"]) == 0
    norm = json.loads(capsys.readouterr().out)
    assert norm["status"] == "success" and norm["created"] == 1

    monkeypatch.setattr(cli, "create_embedder", lambda: FakeEmbedder())
    assert cli.main(["evidence", "embed"]) == 0
    emb = json.loads(capsys.readouterr().out)
    assert emb["embed"]["status"] == "success"
    assert emb["embed"]["embedded"] == 1 and emb["embed"]["pending"] == 0

    async def _add_pending() -> None:
        async with get_session_factory()() as s:
            s.add(
                Evidence(
                    product_id=product_id,
                    source="appstore_review",
                    channel="app_store",
                    source_ref="r2",
                    source_url="https://x",
                    body="闪退",
                    review_date=date(2026, 12, 1),
                    dedup_hash="d" * 64,
                    env="live",
                )
            )
            await s.commit()

    get_settings.cache_clear()
    reset_engine()
    asyncio.run(_add_pending())
    reset_engine()

    monkeypatch.setattr(cli, "create_embedder", lambda: FakeEmbedder(fail=True))
    assert cli.main(["evidence", "embed"]) == 1
    degraded = json.loads(capsys.readouterr().out)
    assert degraded["embed"]["status"] == "degraded" and degraded["embed"]["pending"] == 1
    reset_engine()
    asyncio.run(_truncate(migrated_db))
