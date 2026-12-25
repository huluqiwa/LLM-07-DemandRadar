"""M2 收口审核服务：草稿簇填写反证与显式 ID 最小发布。

边界：只做 M2 收口所需的最小命令行能力，不是完整 DR-043 后台审核发布；
正式 HTTP 接口、角色鉴权与页面留给 DR-041 / DR-043。本模块不调用任何模型。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models.catalog import Evidence
from app.models.tasks import TaskRun
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion
from app.models.users import AppUser
from app.pipeline.cluster_config import ClusterConfig, get_cluster_config

TASK_COUNTER_EVIDENCE = "cluster_counter_evidence"
SOURCE_MANUAL_CLI = "manual_cli"
BCRYPT_ROUNDS = 12
BCRYPT_MAX_PASSWORD_BYTES = 72


class ClusterReviewError(ValueError):
    """审核工具的业务校验错误（CLI 退出码 2）。"""


class OperatorConfigError(RuntimeError):
    """操作人引导配置缺失或不合法（CLI 退出码 1）。"""


@dataclass(slots=True)
class PublishSuccessItem:
    """通过校验、可发布（或已发布）的单个簇摘要。"""

    id: int
    version: int
    status: str
    evidence_count: int
    product_count: int


@dataclass(slots=True)
class PublishBlockedItem:
    """未通过发布门禁的单个簇及原因列表。"""

    cluster_id: int
    reasons: list[str]


@dataclass(slots=True)
class PublishSummary:
    """一次 `publish_clusters` 的结果摘要。"""

    dry_run: bool
    requested: int
    published: list[PublishSuccessItem]
    blocked: list[PublishBlockedItem]


@dataclass(slots=True)
class CounterEvidenceSummary:
    """一次 `set_counter_evidence` 的结果摘要。"""

    cluster_id: int
    status: str
    chars: int
    changed: bool
    task_run_id: int | None
    operator_email: str


def clean_counter_evidence(text: str, *, max_chars: int) -> str:
    """清洗并校验反证文本：去首尾空白、非空、限长、拒绝控制字符。

    参数:
        text: 原始输入。
        max_chars: 允许的最大字符数（来自 `config/cluster.yaml`）。
    返回:
        可入库的纯文本。
    异常:
        ClusterReviewError: 输入为空、超长或含控制字符。
    """
    if not isinstance(text, str):
        raise ClusterReviewError("反证必须是文本")
    cleaned = text.strip()
    if not cleaned:
        raise ClusterReviewError("反证不能为空")
    if len(cleaned) > max_chars:
        raise ClusterReviewError(f"反证不能超过 {max_chars} 个字符（当前 {len(cleaned)} 个）")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ClusterReviewError("反证不能包含控制字符")
    return cleaned


def collect_publish_blockers(
    status: str,
    evidence_count: int,
    product_count: int,
    config: ClusterConfig,
) -> list[str]:
    """按状态与真实计数返回未通过发布门禁的原因（空列表表示通过）。"""
    reasons: list[str] = []
    if status != "draft":
        reasons.append(f"仅草稿簇可发布（当前状态：{status}）")
    if evidence_count < config.publish_min_evidence:
        reasons.append(f"证据不足 {config.publish_min_evidence} 条（当前 {evidence_count} 条）")
    if product_count < config.publish_min_products:
        reasons.append(f"覆盖产品不足 {config.publish_min_products} 款（当前 {product_count} 款）")
    return reasons


def build_cluster_snapshot(
    cluster: Cluster,
    *,
    evidence_count: int,
    product_count: int,
) -> dict[str, Any]:
    """把簇整行关键字段转成可 JSON 序列化的版本快照（日期/Decimal 显式转字符串）。"""
    return {
        "id": int(cluster.id),
        "title": cluster.title,
        "one_liner": cluster.one_liner,
        "category_id": int(cluster.category_id) if cluster.category_id is not None else None,
        "theme_id": int(cluster.theme_id) if cluster.theme_id is not None else None,
        "scene_tags": list(cluster.scene_tags or []),
        "audience_tags": list(cluster.audience_tags or []),
        "counter_evidence": cluster.counter_evidence,
        "status": cluster.status,
        "version": int(cluster.version),
        "gap_score": str(cluster.gap_score) if cluster.gap_score is not None else None,
        "signal_level": cluster.signal_level,
        "trend": cluster.trend,
        "evidence_count": int(evidence_count),
        "product_count": int(product_count),
        "coverage_start": (
            cluster.coverage_start.isoformat() if cluster.coverage_start is not None else None
        ),
        "coverage_end": (
            cluster.coverage_end.isoformat() if cluster.coverage_end is not None else None
        ),
        "published_at": (
            cluster.published_at.isoformat() if cluster.published_at is not None else None
        ),
        "published_by": int(cluster.published_by) if cluster.published_by is not None else None,
    }


async def resolve_operator_admin(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
) -> AppUser:
    """解析操作人管理员；库中无同邮箱用户时按 `.env` 创建一次（bcrypt cost 12）。

    异常:
        OperatorConfigError: 缺少 `ADMIN_EMAIL` / `ADMIN_INIT_PASSWORD`，或初始凭据超长。
        ClusterReviewError: 同邮箱用户存在但非启用状态的管理员（不自动提权）。
    """
    cfg = settings or get_settings()
    email = (cfg.admin_email or "").strip()
    password = cfg.admin_init_password or ""
    missing: list[str] = []
    if not email:
        missing.append("ADMIN_EMAIL")
    if not password:
        missing.append("ADMIN_INIT_PASSWORD")
    if missing:
        raise OperatorConfigError(
            "缺少管理员引导所需配置: " + ", ".join(missing) + "（请在项目根目录 .env 中补齐）"
        )

    existing = (
        await session.execute(select(AppUser).where(AppUser.email == email).with_for_update())
    ).scalar_one_or_none()
    if existing is not None:
        if existing.role != "admin" or not existing.is_active:
            raise ClusterReviewError(f"管理员用户不可用（{email}）：必须是启用状态的管理员")
        return existing

    password_bytes = password.encode("utf-8")
    if len(password_bytes) > BCRYPT_MAX_PASSWORD_BYTES:
        raise OperatorConfigError(
            f"ADMIN_INIT_PASSWORD 超过 bcrypt {BCRYPT_MAX_PASSWORD_BYTES} 字节上限"
        )
    salt = bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
    hashed = await asyncio.to_thread(bcrypt.hashpw, password_bytes, salt)
    admin = AppUser(
        email=email,
        password_hash=hashed.decode("ascii"),
        role="admin",
        is_active=True,
    )
    session.add(admin)
    await session.flush()
    return admin


async def _real_member_counts(
    session: AsyncSession, cluster_ids: Sequence[int]
) -> dict[int, tuple[int, int]]:
    """按 `cluster_evidence` 真实统计每簇证据条数与去重产品数（不信任缓存列）。"""
    rows = (
        await session.execute(
            select(
                ClusterEvidence.cluster_id,
                func.count(ClusterEvidence.evidence_id),
                func.count(func.distinct(Evidence.product_id)),
            )
            .join(Evidence, Evidence.id == ClusterEvidence.evidence_id)
            .where(ClusterEvidence.cluster_id.in_(list(cluster_ids)))
            .group_by(ClusterEvidence.cluster_id)
        )
    ).all()
    return {int(row[0]): (int(row[1] or 0), int(row[2] or 0)) for row in rows}


def _normalize_cluster_ids(cluster_ids: Sequence[int], max_batch: int) -> list[int]:
    """校验显式簇 ID 列表：去重保序、正整数、不超过批量上限。"""
    if not cluster_ids:
        raise ClusterReviewError("至少提供一个簇 ID")
    normalized: list[int] = []
    for raw in cluster_ids:
        try:
            cid = int(raw)
        except (TypeError, ValueError) as exc:
            raise ClusterReviewError(f"簇 ID 必须是整数: {raw!r}") from exc
        if cid <= 0:
            raise ClusterReviewError(f"簇 ID 必须为正整数: {cid}")
        if cid not in normalized:
            normalized.append(cid)
    if len(normalized) > max_batch:
        raise ClusterReviewError(f"单次最多发布 {max_batch} 个簇（当前 {len(normalized)} 个）")
    return normalized


async def publish_clusters(
    session: AsyncSession,
    cluster_ids: Sequence[int],
    *,
    dry_run: bool = False,
    config: ClusterConfig | None = None,
    settings: Settings | None = None,
) -> PublishSummary:
    """按显式簇 ID 批量发布草稿簇（整批通过才写库，否则整批不写）。

    门禁使用 `cluster_evidence` 真实证据条数与去重产品数；`dry_run=True` 只校验，
    不写库也不创建管理员。真实发布在同一事务内改簇状态/版本/发布人/时间并写
    `cluster_version` 快照。

    异常:
        ClusterReviewError: ID 列表/批量上限/状态门禁等业务错误（门禁不通过以
            Summary.blocked 返回，不抛异常）。
        OperatorConfigError: 管理员引导配置缺失或不合法。
    """
    cfg = config or get_cluster_config()
    ids = _normalize_cluster_ids(cluster_ids, cfg.publish_batch_max)

    try:
        rows = (
            (
                await session.execute(
                    select(Cluster)
                    .where(Cluster.id.in_(ids))
                    .order_by(Cluster.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        by_id = {int(row.id): row for row in rows}
        counts = await _real_member_counts(session, ids)

        ready: list[tuple[Cluster, int, int]] = []
        blocked: list[PublishBlockedItem] = []
        for cid in ids:
            cluster = by_id.get(cid)
            if cluster is None:
                blocked.append(PublishBlockedItem(cluster_id=cid, reasons=["簇不存在"]))
                continue
            ev_count, prod_count = counts.get(cid, (0, 0))
            reasons = collect_publish_blockers(cluster.status, ev_count, prod_count, cfg)
            if reasons:
                blocked.append(PublishBlockedItem(cluster_id=cid, reasons=reasons))
                continue
            ready.append((cluster, ev_count, prod_count))

        if blocked:
            dry_candidates: list[PublishSuccessItem] = []
            if dry_run:
                dry_candidates = [
                    PublishSuccessItem(
                        id=int(cluster.id),
                        version=int(cluster.version) + 1,
                        status=cluster.status,
                        evidence_count=ev_count,
                        product_count=prod_count,
                    )
                    for cluster, ev_count, prod_count in ready
                ]
            await session.commit()
            return PublishSummary(
                dry_run=dry_run,
                requested=len(ids),
                published=dry_candidates,
                blocked=blocked,
            )

        if dry_run:
            dry_ready = [
                PublishSuccessItem(
                    id=int(cluster.id),
                    version=int(cluster.version) + 1,
                    status=cluster.status,
                    evidence_count=ev_count,
                    product_count=prod_count,
                )
                for cluster, ev_count, prod_count in ready
            ]
            await session.commit()
            return PublishSummary(dry_run=True, requested=len(ids), published=dry_ready, blocked=[])

        operator = await resolve_operator_admin(session, settings=settings)
        now = datetime.now(UTC)
        published_items: list[PublishSuccessItem] = []
        for cluster, ev_count, prod_count in ready:
            new_version = int(cluster.version) + 1
            cluster.status = "published"
            cluster.version = new_version
            cluster.published_at = now
            cluster.published_by = int(operator.id)
            cluster.updated_at = now
            snapshot = build_cluster_snapshot(
                cluster, evidence_count=ev_count, product_count=prod_count
            )
            session.add(
                ClusterVersion(
                    cluster_id=int(cluster.id),
                    version=new_version,
                    snapshot=snapshot,
                    published_by=int(operator.id),
                    published_at=now,
                )
            )
            published_items.append(
                PublishSuccessItem(
                    id=int(cluster.id),
                    version=new_version,
                    status="published",
                    evidence_count=ev_count,
                    product_count=prod_count,
                )
            )
        await session.flush()
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return PublishSummary(dry_run=False, requested=len(ids), published=published_items, blocked=[])


async def set_counter_evidence(
    session: AsyncSession,
    cluster_id: int,
    text: str,
    *,
    config: ClusterConfig | None = None,
    settings: Settings | None = None,
) -> CounterEvidenceSummary:
    """为草稿簇填写/修改反证；同值幂等且不记新任务记录。

    仅 `draft` 可写；写入不改 `cluster.updated_at`（避免扰动榜单排序）。
    真正写入时追加一条 `task_run` 审计记录（只存文本哈希与长度，不存全文）。
    """
    cfg = config or get_cluster_config()
    cid = int(cluster_id)
    cleaned = clean_counter_evidence(text, max_chars=cfg.counter_evidence_max_chars)

    try:
        cluster = (
            await session.execute(select(Cluster).where(Cluster.id == cid).with_for_update())
        ).scalar_one_or_none()
        if cluster is None:
            raise ClusterReviewError(f"簇不存在: {cid}")
        if cluster.status != "draft":
            raise ClusterReviewError(
                "仅草稿簇可填写反证；已发布或归档簇的修改留 DR-043 重新发布流程"
                f"（当前状态：{cluster.status}）"
            )

        operator = await resolve_operator_admin(session, settings=settings)
        existing = cluster.counter_evidence or ""
        if existing == cleaned:
            await session.commit()
            return CounterEvidenceSummary(
                cluster_id=cid,
                status=cluster.status,
                chars=len(cleaned),
                changed=False,
                task_run_id=None,
                operator_email=operator.email,
            )

        cluster.counter_evidence = cleaned
        now = datetime.now(UTC)
        detail = {
            "cluster_id": cid,
            "operator_email": operator.email,
            "text_sha256": hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
            "text_length": len(cleaned),
        }
        run = TaskRun(
            task_name=TASK_COUNTER_EVIDENCE,
            source=SOURCE_MANUAL_CLI,
            status="success",
            finished_at=now,
            added_count=1,
            error_message=json.dumps(detail, ensure_ascii=False),
        )
        session.add(run)
        await session.flush()
        task_run_id = int(run.id)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return CounterEvidenceSummary(
        cluster_id=cid,
        status=cluster.status,
        chars=len(cleaned),
        changed=True,
        task_run_id=task_run_id,
        operator_email=operator.email,
    )
