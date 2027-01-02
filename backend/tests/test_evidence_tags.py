"""DR-053 结构化需求标签真库集成与业务场景测试。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import cli as cli_module
from app import db as app_db
from app import main as main_module
from app.auth_tokens import create_access_token
from app.config import get_settings
from app.evidence_tags_config import get_evidence_tags_config
from app.llm import LLMError
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.evidence_tags import EvidenceTag, EvidenceTagProcessed
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import AppUser
from app.paths import resolve_runtime_path
from app.routers import opportunity as opportunity_router
from app.services import evidence_tags as tag_service
from app.services.opportunity_brief import get_opportunity_brief

SECRET_BODY = "绝不应该送给模型或标签表的评论正文" * 5


class FakeLLM:
    """返回固定 JSON 的假模型；记录 prompt 便于断言不泄露正文。"""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.prompts: list[str] = []

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        self.prompts.append(messages[-1]["content"])
        return json.dumps(self.payload, ensure_ascii=False)

    async def aclose(self) -> None:
        return None


class FailingLLM:
    """始终抛 LLMError 的假模型，用于验证规则兜底/降级。"""

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        raise LLMError("llm down")

    async def aclose(self) -> None:
        return None


class RawLLM:
    """返回固定原始文本的假模型（用于非法 JSON 重试路径）。"""

    def __init__(self, content: str) -> None:
        self.content = content

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float | None = None,
    ) -> str:
        return self.content

    async def aclose(self) -> None:
        return None


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE evidence_tag, cluster_version, cluster_evidence, cluster, "
                    "theme_candidate, raw_review, evidence, product, category, theme, "
                    "task_state, task_run, snapshot, app_user RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str, tmp_path, monkeypatch: pytest.MonkeyPatch):
    """干净测试库 + 独立会话 + 临时审计目录 + 假缓存失效。"""
    await _truncate(migrated_db)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    invalidations: list[str] = []

    async def _fake_invalidate() -> None:
        invalidations.append("invalidated")

    monkeypatch.setattr(tag_service, "_invalidate_caches", _fake_invalidate)
    try:
        async with factory() as session:
            yield session, factory, invalidations
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


async def _seed(session: AsyncSession) -> dict[str, Any]:
    category = Category(code="accounting", name="记账理财")
    theme = Theme(code="ads_wall", name="开屏与会员墙", keywords=["占位甲"], priority=90)
    session.add_all([category, theme])
    await session.flush()
    product = Product(
        itunes_track_id=40001,
        name="甲产品",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 20),
        is_active=True,
    )
    session.add(product)
    await session.flush()

    def evidence(ref: str, summary: str, rating: int = 1) -> Evidence:
        return Evidence(
            product_id=product.id,
            source="appstore",
            channel="appstore",
            source_ref=ref,
            source_url=f"https://example.test/review/{ref}",
            rating=rating,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=date(2026, 12, 20),
            theme_id=theme.id,
            dedup_hash=f"dr053-{ref}",
        )

    e1 = evidence("a1", "已经换用 iCost 了，愿意付费去广告 13800138000")
    e2 = evidence("a2", "希望增加无广告版")
    session.add_all([e1, e2])
    await session.flush()
    cluster = Cluster(
        title="机会标题",
        one_liner="机会定义",
        category_id=category.id,
        theme_id=theme.id,
        status="published",
        version=1,
        gap_score=45.0,
        signal_level="A",
        trend="up",
        evidence_count=2,
        product_count=1,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 20),
    )
    session.add(cluster)
    await session.flush()
    snapshot = {
        "id": cluster.id,
        "title": cluster.title,
        "one_liner": cluster.one_liner,
        "status": "published",
        "version": 1,
        "category_id": category.id,
        "theme_id": theme.id,
        "gap_score": "45.00",
        "signal_level": "A",
        "trend": "up",
        "evidence_count": 2,
        "product_count": 1,
        "coverage_start": "2026-11-01",
        "coverage_end": "2026-12-20",
        "published_at": "2026-12-21T03:00:00+08:00",
        "evidence_ids": [e1.id, e2.id],
    }
    session.add(ClusterVersion(cluster_id=cluster.id, version=1, snapshot=snapshot))
    await session.flush()
    return {"cluster": cluster, "evidence": [e1, e2], "product": product}


@pytest.mark.asyncio
async def test_extract_rules_and_llm_grounding_and_idempotency(env) -> None:
    """GWT-1/2/3/7：规则+LLM 抽取、引用校验、PII/正文不入模型、重复幂等。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    llm = FakeLLM(
        {
            "tags": [
                {
                    "evidence_id": seeded["evidence"][0].id,
                    "tag_type": "switching_intent",
                    "value": "换用 iCost",
                    "confidence": "high",
                    "quote": "已经换用 iCost 了",
                },
                {
                    "evidence_id": seeded["evidence"][1].id,
                    "tag_type": "requested_feature",
                    "value": "无广告版",
                    "confidence": "medium",
                    "quote": "希望增加无广告版",
                },
                {
                    "evidence_id": 99999,
                    "tag_type": "jtbd",
                    "value": "快速记账",
                    "confidence": "medium",
                    "quote": "希望增加无广告版",
                },
            ]
        }
    )
    summary = await tag_service.extract_evidence_tags(
        session,
        llm=llm,
        evidence_ids=[e.id for e in seeded["evidence"]],
        config=get_evidence_tags_config(),
    )
    assert summary.status == "success"
    assert summary.tags_created >= 3
    assert summary.rule_tags >= 2
    assert llm.prompts and SECRET_BODY not in llm.prompts[0]
    assert "13800138000" not in llm.prompts[0]
    assert "[已隐藏]" in llm.prompts[0]
    assert "已经换用 iCost" in llm.prompts[0]
    assert resolve_runtime_path(get_evidence_tags_config().trace_path).exists()

    tags = (await session.execute(select(EvidenceTag).order_by(EvidenceTag.id))).scalars().all()
    assert all(tag.status == "pending" for tag in tags)
    assert all(len(tag.quote_60) <= 60 for tag in tags)
    assert any(tag.method == "llm" and tag.value == "换用 iCost" for tag in tags)
    assert not any(tag.evidence_id == 99999 for tag in tags)

    again = await tag_service.extract_evidence_tags(
        session,
        llm=llm,
        evidence_ids=[e.id for e in seeded["evidence"]],
        config=get_evidence_tags_config(),
    )
    assert again.evidence_total == 0
    assert again.tags_created == 0


@pytest.mark.asyncio
async def test_rule_only_extract_without_llm(env) -> None:
    """GWT-3：无模型配置时规则结果仍可落库。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    summary = await tag_service.extract_evidence_tags(
        session, llm=None, evidence_ids=[e.id for e in seeded["evidence"]]
    )
    assert summary.status == "success"
    assert summary.tags_created >= 2
    assert summary.llm_batches == 0


@pytest.mark.asyncio
async def test_rule_only_does_not_block_later_llm(env) -> None:
    """--no-llm 写 rules_only 标记；后续配置模型仍可补抽 LLM 标签。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    ids = [e.id for e in seeded["evidence"]]
    first = await tag_service.extract_evidence_tags(session, llm=None, evidence_ids=ids)
    assert first.status == "success"
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert len(processed) == 2
    assert {item.status for item in processed} == {"rules_only"}

    llm = FakeLLM(
        {
            "tags": [
                {
                    "evidence_id": ids[0],
                    "tag_type": "switching_intent",
                    "value": "换用 iCost",
                    "confidence": "high",
                    "quote": "已经换用 iCost 了",
                }
            ]
        }
    )
    second = await tag_service.extract_evidence_tags(session, llm=llm, evidence_ids=ids)
    assert second.evidence_total == 2
    assert second.llm_batches == 1
    assert second.tags_created >= 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert len(processed) == 2
    assert {item.status for item in processed} == {"success"}


@pytest.mark.asyncio
async def test_llm_failure_keeps_rule_tags_and_returns_partial(env) -> None:
    """GWT-3：LLM 失败时规则结果仍保留，状态 partial，失败证据不标记 processed。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    summary = await tag_service.extract_evidence_tags(
        session,
        llm=FailingLLM(),
        evidence_ids=[e.id for e in seeded["evidence"]],
    )
    assert summary.status == "partial"
    assert summary.rule_tags >= 2
    assert summary.llm_failed == 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert processed == []


@pytest.mark.asyncio
async def test_llm_failure_without_rules_returns_degraded(env) -> None:
    """GWT-3：既无规则命中又无模型输出时返回 degraded，不静默成功。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    extra = Evidence(
        product_id=seeded["product"].id,
        source="appstore",
        channel="appstore",
        source_ref="plain-1",
        source_url="https://example.test/review/plain-1",
        rating=4,
        body=SECRET_BODY,
        summary_60="界面很好看，没有别的问题",
        review_date=date(2026, 12, 20),
        theme_id=seeded["cluster"].theme_id,
        dedup_hash="dr053-plain-1",
    )
    session.add(extra)
    await session.commit()
    summary = await tag_service.extract_evidence_tags(
        session, llm=FailingLLM(), evidence_ids=[extra.id]
    )
    assert summary.status == "degraded"
    assert summary.tags_created == 0


@pytest.mark.asyncio
async def test_review_merge_and_brief_only_approved(env) -> None:
    """GWT-4/5/6：审核前简报无标签，批准后出现；拒绝/合并生效。"""
    session, _factory, invalidations = env
    seeded = await _seed(session)
    await session.commit()
    admin_id = await _admin(session)
    await tag_service.extract_evidence_tags(
        session, llm=None, evidence_ids=[e.id for e in seeded["evidence"]]
    )
    tags = (await session.execute(select(EvidenceTag).order_by(EvidenceTag.id))).scalars().all()
    assert tags
    pending = await tag_service.list_admin_tags(session, status="pending")
    assert len(pending) >= 2

    # 审核前公开聚合为空
    assert (
        await tag_service.get_approved_tag_summary(
            session, evidence_ids=[e.id for e in seeded["evidence"]]
        )
        == []
    )

    approved = await tag_service.review_tag(
        session, tag_id=tags[0].id, status="approved", admin_id=admin_id
    )
    assert approved.status == "approved"
    assert invalidations

    summary = await tag_service.get_approved_tag_summary(
        session, evidence_ids=[e.id for e in seeded["evidence"]]
    )
    assert any(item.value == tags[0].value and item.evidence_count >= 1 for item in summary)

    # 合并：把同类型 source 值并入 target
    source = tags[1]
    target_value = "合并后的值"
    updated, deleted = await tag_service.merge_tags(
        session,
        tag_type=source.tag_type,
        source_values=[source.value],
        target_value=target_value,
        admin_id=admin_id,
    )
    assert updated + deleted >= 1
    await session.refresh(source)
    assert source.value == target_value

    # 拒绝的标签不进入简报
    rejected = tags[-1]
    await tag_service.review_tag(session, tag_id=rejected.id, status="rejected", admin_id=admin_id)
    # 机会简报只读 approved
    brief = await get_opportunity_brief(session, cluster_id=seeded["cluster"].id, redis_client=None)
    assert any(item.value == tags[0].value for item in brief.structured_tags.items)
    assert all(item.value != rejected.value for item in brief.structured_tags.items)


@pytest.mark.asyncio
async def test_merge_dedupes_same_evidence_into_existing_target(env) -> None:
    """合并同义值遇到同一证据已有目标值时，删除重复源行，不违反唯一键。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    admin_id = await _admin(session)
    source = EvidenceTag(
        evidence_id=seeded["evidence"][0].id,
        tag_type="jtbd",
        value="旧说法",
        quote_60="已经换用 iCost 了",
        confidence="medium",
        method="rule",
        status="approved",
    )
    target = EvidenceTag(
        evidence_id=seeded["evidence"][0].id,
        tag_type="jtbd",
        value="新说法",
        quote_60="已经换用 iCost 了",
        confidence="high",
        method="llm",
        status="pending",
    )
    session.add_all([source, target])
    await session.commit()
    updated, deleted = await tag_service.merge_tags(
        session,
        tag_type="jtbd",
        source_values=["旧说法"],
        target_value="新说法",
        admin_id=admin_id,
    )
    assert (updated, deleted) == (0, 1)
    remaining = (
        (await session.execute(select(EvidenceTag).where(EvidenceTag.tag_type == "jtbd")))
        .scalars()
        .all()
    )
    assert [item.value for item in remaining] == ["新说法"]
    assert remaining[0].status == "approved"


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    async def _override_session():
        yield session

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(main_module, "get_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        app.dependency_overrides[opportunity_router.get_cache_client] = lambda: None
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


async def _admin(session: AsyncSession) -> int:
    user = AppUser(
        email="tags-admin@example.com",
        password_hash="not-used",
        role="admin",
        is_active=True,
        failed_login_count=0,
    )
    session.add(user)
    await session.commit()
    return int(user.id)


@pytest.mark.asyncio
async def test_admin_api_list_review_and_auth(env) -> None:
    """GWT-4/6：后台列表/批准需要管理员；游客/普通用户不可访问。"""
    session, factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    await tag_service.extract_evidence_tags(
        session, llm=None, evidence_ids=[e.id for e in seeded["evidence"]]
    )
    admin_id = await _admin(session)
    tags = (await session.execute(select(EvidenceTag).order_by(EvidenceTag.id))).scalars().all()
    token = create_access_token(
        admin_id, "admin", secret=get_settings().jwt_secret, expires_minutes=120
    )
    headers = {"cookie": f"dr_access={token}"}

    user = AppUser(
        email="tags-user@example.com",
        password_hash="not-used",
        role="user",
        is_active=True,
        failed_login_count=0,
    )
    session.add(user)
    await session.commit()
    user_token = create_access_token(
        int(user.id), "user", secret=get_settings().jwt_secret, expires_minutes=120
    )
    user_headers = {"cookie": f"dr_access={user_token}"}

    async with _client(session, factory) as client:
        guest = await client.get("/api/admin/evidence-tags")
        assert guest.status_code == 401
        forbidden = await client.get("/api/admin/evidence-tags", headers=user_headers)
        assert forbidden.status_code == 403
        listed = await client.get("/api/admin/evidence-tags?status=pending", headers=headers)
        assert listed.status_code == 200
        body = listed.json()
        assert body["total"] >= 1
        assert body["items"][0]["status"] == "pending"
        reviewed = await client.patch(
            f"/api/admin/evidence-tags/{tags[0].id}",
            headers=headers,
            json={"status": "approved"},
        )
        assert reviewed.status_code == 200
        assert reviewed.json()["status"] == "approved"
        merged = await client.post(
            "/api/admin/evidence-tags/merge",
            headers=headers,
            json={
                "tag_type": tags[1].tag_type,
                "source_values": [tags[1].value],
                "target_value": "接口合并值",
            },
        )
        assert merged.status_code == 200
        assert merged.json()["updated"] + merged.json()["deleted"] >= 1


@pytest.mark.asyncio
async def test_default_extraction_only_published_snapshot_and_fallback(env) -> None:
    """GWT-1/6：默认路径只抽已发布簇冻结成员；旧快照缺 evidence_ids 回退 cluster_evidence。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    cluster = seeded["cluster"]
    product = seeded["product"]

    def _evidence(ref: str, summary: str) -> Evidence:
        return Evidence(
            product_id=product.id,
            source="appstore",
            channel="appstore",
            source_ref=ref,
            source_url=f"https://example.test/review/{ref}",
            rating=1,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=date(2026, 12, 20),
            theme_id=cluster.theme_id,
            dedup_hash=f"dr053-{ref}",
        )

    e3 = _evidence("d3", "草稿簇里的证据")
    e4 = _evidence("ar4", "归档簇里的证据")
    e5 = _evidence("old5", "旧快照回退证据")
    session.add_all([e3, e4, e5])
    await session.flush()

    draft = Cluster(
        title="草稿簇",
        one_liner="草稿",
        category_id=cluster.category_id,
        theme_id=cluster.theme_id,
        status="draft",
        version=0,
        evidence_count=1,
        product_count=1,
    )
    archived = Cluster(
        title="归档簇",
        one_liner="归档",
        category_id=cluster.category_id,
        theme_id=cluster.theme_id,
        status="archived",
        version=1,
        evidence_count=1,
        product_count=1,
    )
    old = Cluster(
        title="旧快照簇",
        one_liner="旧快照",
        category_id=cluster.category_id,
        theme_id=cluster.theme_id,
        status="published",
        version=1,
        evidence_count=1,
        product_count=1,
    )
    session.add_all([draft, archived, old])
    await session.flush()
    session.add_all(
        [
            ClusterVersion(
                cluster_id=draft.id, version=0, snapshot={"id": draft.id, "evidence_ids": [e3.id]}
            ),
            ClusterVersion(
                cluster_id=archived.id,
                version=1,
                snapshot={"id": archived.id, "evidence_ids": [e4.id]},
            ),
            # 旧格式快照没有 evidence_ids，必须回退到 cluster_evidence
            ClusterVersion(cluster_id=old.id, version=1, snapshot={"id": old.id}),
            ClusterEvidence(cluster_id=old.id, evidence_id=e5.id),
        ]
    )
    await session.commit()

    llm = FakeLLM({"tags": []})
    summary = await tag_service.extract_evidence_tags(session, llm=llm)
    assert summary.evidence_total == 3
    processed_ids = {
        item.evidence_id
        for item in (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    }
    assert processed_ids == {seeded["evidence"][0].id, seeded["evidence"][1].id, e5.id}
    assert e3.id not in processed_ids and e4.id not in processed_ids
    prompt = llm.prompts[0]
    assert "旧快照回退证据" in prompt
    assert "草稿簇里的证据" not in prompt
    assert "归档簇里的证据" not in prompt


@pytest.mark.asyncio
async def test_limit_batches_advance_rules_only_then_llm(env) -> None:
    """--no-llm --limit 可分批推进（rules_only 标记），后续 LLM 模式可补抽。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    ids = [e.id for e in seeded["evidence"]]

    first = await tag_service.extract_evidence_tags(session, llm=None, limit=1)
    assert first.evidence_total == 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert [(item.evidence_id, item.status) for item in processed] == [(ids[0], "rules_only")]

    second = await tag_service.extract_evidence_tags(session, llm=None, limit=1)
    assert second.evidence_total == 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert {item.evidence_id for item in processed} == set(ids)

    third = await tag_service.extract_evidence_tags(session, llm=None, limit=1)
    assert third.evidence_total == 0

    llm = FakeLLM(
        {
            "tags": [
                {
                    "evidence_id": ids[0],
                    "tag_type": "switching_intent",
                    "value": "换用 iCost",
                    "confidence": "high",
                    "quote": "已经换用 iCost 了",
                }
            ]
        }
    )
    final = await tag_service.extract_evidence_tags(session, llm=llm, limit=10)
    assert final.evidence_total == 2
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert {item.status for item in processed} == {"success"}


@pytest.mark.asyncio
async def test_invalid_json_does_not_mark_processed_and_can_retry(env) -> None:
    """模型输出非法 JSON 时规则结果保留、不写 processed，下次可重试。"""
    session, _factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    e1 = seeded["evidence"][0]
    failed = await tag_service.extract_evidence_tags(
        session, llm=RawLLM("这不是 JSON"), evidence_ids=[e1.id]
    )
    assert failed.status == "partial"
    assert failed.llm_failed == 1
    assert failed.rule_tags >= 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert processed == []

    llm = FakeLLM(
        {
            "tags": [
                {
                    "evidence_id": e1.id,
                    "tag_type": "jtbd",
                    "value": "快速记账",
                    "confidence": "medium",
                    "quote": "已经换用 iCost 了",
                }
            ]
        }
    )
    retried = await tag_service.extract_evidence_tags(session, llm=llm, evidence_ids=[e1.id])
    assert retried.status == "success"
    assert retried.evidence_total == 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert len(processed) == 1 and processed[0].status == "success"


@pytest.mark.asyncio
async def test_review_idempotent_audits_and_invalidates(env) -> None:
    """审核/合并写审计；重复审核也失效缓存并记录 noop；合并审计含目标值。"""
    from app.audit import read_audit_events

    session, _factory, invalidations = env
    seeded = await _seed(session)
    await session.commit()
    admin_id = await _admin(session)
    await tag_service.extract_evidence_tags(
        session, llm=None, evidence_ids=[e.id for e in seeded["evidence"]]
    )
    tags = (await session.execute(select(EvidenceTag).order_by(EvidenceTag.id))).scalars().all()
    tag = tags[0]

    await tag_service.review_tag(session, tag_id=tag.id, status="approved", admin_id=admin_id)
    count_after_first = len(invalidations)
    assert count_after_first >= 1
    await tag_service.review_tag(session, tag_id=tag.id, status="approved", admin_id=admin_id)
    assert len(invalidations) == count_after_first + 1

    await tag_service.merge_tags(
        session,
        tag_type=tag.tag_type,
        source_values=[tag.value],
        target_value="审计合并目标",
        admin_id=admin_id,
    )
    events = read_audit_events()
    reviewed = [item for item in events if item["event"] == "evidence_tag_reviewed"]
    assert len(reviewed) == 2
    assert reviewed[0]["reason"].endswith("noop=0")
    assert reviewed[1]["reason"].endswith("noop=1")
    merged = [item for item in events if item["event"] == "evidence_tags_merged"]
    assert merged and "target=审计合并目标" in merged[-1]["reason"]


@pytest.mark.asyncio
async def test_admin_api_errors(env) -> None:
    """后台接口错误映射：404 不存在、422 非法状态/类型/空来源。"""
    session, factory, _invalidations = env
    await _seed(session)
    await session.commit()
    admin_id = await _admin(session)
    token = create_access_token(
        admin_id, "admin", secret=get_settings().jwt_secret, expires_minutes=120
    )
    headers = {"cookie": f"dr_access={token}"}
    async with _client(session, factory) as client:
        missing = await client.patch(
            "/api/admin/evidence-tags/999999", headers=headers, json={"status": "approved"}
        )
        assert missing.status_code == 404
        bad_status = await client.patch(
            "/api/admin/evidence-tags/1", headers=headers, json={"status": "pending"}
        )
        assert bad_status.status_code == 422
        bad_type = await client.post(
            "/api/admin/evidence-tags/merge",
            headers=headers,
            json={"tag_type": "unknown", "source_values": ["a"], "target_value": "b"},
        )
        assert bad_type.status_code == 422
        empty_sources = await client.post(
            "/api/admin/evidence-tags/merge",
            headers=headers,
            json={"tag_type": "jtbd", "source_values": [], "target_value": "b"},
        )
        assert empty_sources.status_code == 422


@pytest.mark.asyncio
async def test_cli_tags_extract_and_exit_codes(env, monkeypatch, capsys) -> None:
    """CLI tags extract：--no-llm 分批推进、LLM 补抽、非法 limit=2、partial/degraded=1。"""
    session, factory, _invalidations = env
    seeded = await _seed(session)
    await session.commit()
    monkeypatch.setattr(cli_module, "get_session_factory", lambda: factory)

    args = cli_module.build_parser().parse_args(["tags", "extract", "--no-llm", "--limit", "1"])
    assert await cli_module._cmd_tags(args) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["status"] == "success" and payload["evidence_total"] == 1

    assert await cli_module._cmd_tags(args) == 0
    capsys.readouterr()
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert {item.status for item in processed} == {"rules_only"}

    llm = FakeLLM(
        {
            "tags": [
                {
                    "evidence_id": seeded["evidence"][0].id,
                    "tag_type": "jtbd",
                    "value": "快速记账",
                    "confidence": "medium",
                    "quote": "已经换用 iCost 了",
                }
            ]
        }
    )
    monkeypatch.setattr(cli_module, "create_cluster_llm", lambda: llm)
    args_all = cli_module.build_parser().parse_args(["tags", "extract", "--limit", "10"])
    assert await cli_module._cmd_tags(args_all) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["status"] == "success" and payload["evidence_total"] == 2
    session.expire_all()
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert {item.status for item in processed} == {"success"}

    args_bad = cli_module.build_parser().parse_args(["tags", "extract", "--limit", "0"])
    assert await cli_module._cmd_tags(args_bad) == 2
    assert "1–1000" in capsys.readouterr().err

    async def _fake_extract(*args: Any, **kwargs: Any) -> tag_service.TagExtractionSummary:
        return tag_service.TagExtractionSummary("partial", 2, 1, 0, 1, 1, 1, "trace")

    monkeypatch.setattr(cli_module, "extract_evidence_tags", _fake_extract)
    assert await cli_module._cmd_tags(args_all) == 1


@pytest.mark.asyncio
async def test_cli_dispatch_routes_tags_subcommand(env, monkeypatch, capsys) -> None:
    """CLI 分发必须把 tags extract 路由到 _cmd_tags（防止落回 collect 崩溃）。"""
    session, factory, _invalidations = env
    await _seed(session)
    await session.commit()

    class _FakeEngine:
        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(cli_module, "get_session_factory", lambda: factory)
    monkeypatch.setattr(cli_module, "get_engine", lambda: _FakeEngine())
    monkeypatch.setattr(cli_module, "reset_engine", lambda: None)
    args = cli_module.build_parser().parse_args(["tags", "extract", "--no-llm", "--limit", "1"])
    assert await cli_module._dispatch(args) == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["status"] == "success"
    assert payload["evidence_total"] == 1
    processed = (await session.execute(select(EvidenceTagProcessed))).scalars().all()
    assert len(processed) == 1 and processed[0].status == "rules_only"


@pytest.mark.asyncio
async def test_cli_collect_partial_returns_zero(monkeypatch, capsys) -> None:
    """CLI collect reviews：partial 视为成功退出码 0，degraded 才返回 1。"""

    class _FakeHttpClient:
        async def __aenter__(self) -> _FakeHttpClient:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

    class _FakeSession:
        async def __aenter__(self) -> _FakeSession:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

    monkeypatch.setattr(
        cli_module,
        "get_collector_config",
        lambda: SimpleNamespace(appstore=SimpleNamespace(request_timeout_seconds=1)),
    )
    monkeypatch.setattr(cli_module, "AppStoreReviewSource", lambda cfg: object())
    monkeypatch.setattr(cli_module.httpx, "AsyncClient", lambda **kwargs: _FakeHttpClient())
    monkeypatch.setattr(cli_module, "get_session_factory", lambda: _FakeSession)

    async def _collect(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(
            status="partial",
            task_run_id=1,
            run_date=date(2026, 12, 31),
            added_count=2,
            failed_pages=1,
            products_total=2,
            products_partial=1,
            products_failed=0,
        )

    monkeypatch.setattr(cli_module, "collect_appstore_reviews", _collect)
    args = cli_module.build_parser().parse_args(["collect", "reviews"])
    assert await cli_module._cmd_collect(args) == 0
    capsys.readouterr()

    async def _degraded(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(
            status="degraded",
            task_run_id=2,
            run_date=date(2026, 12, 31),
            added_count=0,
            failed_pages=2,
            products_total=2,
            products_partial=0,
            products_failed=2,
        )

    monkeypatch.setattr(cli_module, "collect_appstore_reviews", _degraded)
    assert await cli_module._cmd_collect(args) == 1
