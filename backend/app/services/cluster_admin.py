"""后台簇审核发布服务（DR-043）：状态机、发布门禁、工作副本编辑与版本快照。

双态模型：`cluster` 行是工作副本；最新 `cluster_version.snapshot` 是生产视图。
本模块所有写操作对目标簇 `FOR UPDATE` 行锁，单事务提交，写审计 JSONL，
发布类动作提交后失效公共缓存（失败降级 TTL）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.models.catalog import Category, Evidence, Product
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import AppUser
from app.pipeline.cluster_config import ClusterConfig, get_cluster_config
from app.schemas.admin_clusters import (
    AdminClusterDetailResponse,
    AdminClusterFields,
    AdminClusterLatestPublished,
    AdminClusterListItem,
    AdminClusterListResponse,
    AdminClusterMemberItem,
    AdminClusterMergeResponse,
    AdminClusterPublishResponse,
    AdminClusterSplitResponse,
    AdminClusterStateResponse,
    AdminClusterUpdateRequest,
    AdminClusterVersionItem,
)
from app.services.cache_invalidation import invalidate_public_caches
from app.services.cluster_review import (
    build_cluster_snapshot,
    clean_counter_evidence,
    member_evidence_ids,
)
from app.services.clusters import merge_clusters, split_cluster

ALLOWED_STATUS_FILTERS = ("draft", "published", "archived", "all")


class ClusterAdminError(Exception):
    """后台簇审核业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"

    def __init__(
        self,
        message: str,
        *,
        reasons: list[str] | None = None,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        self.message = message
        self.reasons = list(reasons or [])
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code
        super().__init__(message)


class ClusterAdminNotFoundError(ClusterAdminError):
    """簇不存在。"""

    status_code = 404
    code = "not_found"


class ClusterAdminInputError(ClusterAdminError):
    """字段/参数不合法。"""

    status_code = 422
    code = "invalid_request"


class InvalidTransitionError(ClusterAdminError):
    """状态机不允许的转移。"""

    status_code = 409
    code = "invalid_transition"


class PublishBlockedError(ClusterAdminError):
    """发布门禁不满足（422，带逐条原因）。"""

    status_code = 422
    code = "publish_blocked"


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    event: str,
    *,
    operator_id: int,
    path: str,
    method: str,
    reason: str,
    trace_id: str | None,
) -> None:
    write_audit_event(
        event,
        result="success",
        user_id=operator_id,
        role="admin",
        method=method,
        path=path,
        reason=reason,
        trace_id=trace_id,
        config=get_auth_config(),
    )


async def _member_stats(
    session: AsyncSession, cluster_ids: list[int]
) -> dict[int, tuple[int, int]]:
    """按真实成员统计证据条数与去重产品数（不信任缓存列）。"""
    if not cluster_ids:
        return {}
    rows = (
        await session.execute(
            select(
                ClusterEvidence.cluster_id,
                func.count(ClusterEvidence.evidence_id),
                func.count(func.distinct(Evidence.product_id)),
            )
            .join(Evidence, Evidence.id == ClusterEvidence.evidence_id)
            .where(ClusterEvidence.cluster_id.in_(cluster_ids))
            .group_by(ClusterEvidence.cluster_id)
        )
    ).all()
    return {int(row[0]): (int(row[1] or 0), int(row[2] or 0)) for row in rows}


async def _member_coverage(session: AsyncSession, cluster_id: int) -> tuple[Any, Any]:
    """按真实成员重算评论覆盖区间（min/max review_date）。"""
    row = (
        await session.execute(
            select(func.min(Evidence.review_date), func.max(Evidence.review_date))
            .join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id)
            .where(ClusterEvidence.cluster_id == cluster_id)
        )
    ).one()
    return row[0], row[1]


def _mask_email(email: str) -> str:
    """后台展示用邮箱掩码（首字符 + *** + 域名）。"""
    local, sep, domain = email.partition("@")
    if not sep or not local:
        return "***"
    return f"{local[0]}***@{domain}"


async def _latest_versions(session: AsyncSession, cluster_ids: list[int]) -> dict[int, int]:
    """返回每个簇最新一条 cluster_version 的版本号。"""
    if not cluster_ids:
        return {}
    rows = (
        await session.execute(
            select(ClusterVersion.cluster_id, func.max(ClusterVersion.version))
            .where(ClusterVersion.cluster_id.in_(cluster_ids))
            .group_by(ClusterVersion.cluster_id)
        )
    ).all()
    return {int(row[0]): int(row[1]) for row in rows if row[1] is not None}


def _publish_gate_reasons(evidence_count: int, product_count: int, cfg: ClusterConfig) -> list[str]:
    """发布门禁的逐条原因（空列表表示通过）。"""
    reasons: list[str] = []
    if evidence_count < cfg.publish_min_evidence:
        reasons.append(f"证据不足 {cfg.publish_min_evidence} 条（当前 {evidence_count} 条）")
    if product_count < cfg.publish_min_products:
        reasons.append(f"覆盖产品不足 {cfg.publish_min_products} 款（当前 {product_count} 款）")
    return reasons


def _clean_single_line(raw: str, *, label: str, max_chars: int) -> str:
    text = raw.strip()
    if not text:
        raise ClusterAdminInputError(f"{label}不能为空")
    if len(text) > max_chars:
        raise ClusterAdminInputError(f"{label}不能超过 {max_chars} 个字符")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ClusterAdminInputError(f"{label}不能包含控制字符")
    return text


def _clean_optional_line(raw: str | None, *, label: str, max_chars: int) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if len(text) > max_chars:
        raise ClusterAdminInputError(f"{label}不能超过 {max_chars} 个字符")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ClusterAdminInputError(f"{label}不能包含控制字符")
    return text


def _clean_tags(raw: list[str] | None, *, label: str, cfg: ClusterConfig) -> list[str]:
    if raw is None:
        return []
    if len(raw) > cfg.admin_tags_max_items:
        raise ClusterAdminInputError(f"{label}最多 {cfg.admin_tags_max_items} 个")
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ClusterAdminInputError(f"{label}必须是文本")
        text = item.strip()
        if not text:
            continue
        if len(text) > cfg.admin_tag_max_chars:
            raise ClusterAdminInputError(
                f"{label}单个标签不能超过 {cfg.admin_tag_max_chars} 个字符"
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            raise ClusterAdminInputError(f"{label}不能包含控制字符")
        if text not in cleaned:
            cleaned.append(text)
    if len(cleaned) > cfg.admin_tags_max_items:
        raise ClusterAdminInputError(f"{label}最多 {cfg.admin_tags_max_items} 个")
    return cleaned


async def _fetch_cluster_for_update(session: AsyncSession, cluster_id: int) -> Cluster:
    """锁定并返回簇；不存在抛 404。"""
    cluster = (
        await session.execute(select(Cluster).where(Cluster.id == cluster_id).with_for_update())
    ).scalar_one_or_none()
    if cluster is None:
        raise ClusterAdminNotFoundError("需求簇不存在")
    return cluster


async def _taxonomy_names(
    session: AsyncSession, *, category_id: int | None, theme_id: int | None
) -> tuple[str | None, str | None]:
    category_name: str | None = None
    theme_name: str | None = None
    if category_id is not None:
        category_name = (
            await session.execute(select(Category.name).where(Category.id == category_id))
        ).scalar_one_or_none()
    if theme_id is not None:
        theme_name = (
            await session.execute(select(Theme.name).where(Theme.id == theme_id))
        ).scalar_one_or_none()
    return (
        str(category_name) if category_name is not None else None,
        str(theme_name) if theme_name is not None else None,
    )


async def _cluster_fields(
    session: AsyncSession,
    cluster: Cluster,
    *,
    cfg: ClusterConfig,
    stats: tuple[int, int] | None = None,
) -> AdminClusterFields:
    """组装簇工作字段（真实计数 + 门禁缺口）。"""
    if stats is None:
        stats = (await _member_stats(session, [int(cluster.id)])).get(int(cluster.id), (0, 0))
    ev, prod = stats
    category_name, theme_name = await _taxonomy_names(
        session, category_id=cluster.category_id, theme_id=cluster.theme_id
    )
    blockers = (
        _publish_gate_reasons(ev, prod, cfg) if cluster.status in ("draft", "published") else []
    )
    return AdminClusterFields(
        id=int(cluster.id),
        title=cluster.title,
        one_liner=cluster.one_liner,
        category_id=int(cluster.category_id) if cluster.category_id is not None else None,
        category_name=category_name,
        theme_id=int(cluster.theme_id) if cluster.theme_id is not None else None,
        theme_name=theme_name,
        scene_tags=list(cluster.scene_tags or []),
        audience_tags=list(cluster.audience_tags or []),
        counter_evidence=cluster.counter_evidence,
        status=cluster.status,
        version=int(cluster.version),
        gap_score=float(cluster.gap_score) if cluster.gap_score is not None else None,
        signal_level=cluster.signal_level,
        trend=cluster.trend,
        evidence_count=ev,
        product_count=prod,
        coverage_start=cluster.coverage_start,
        coverage_end=cluster.coverage_end,
        published_at=cluster.published_at,
        published_by=(int(cluster.published_by) if cluster.published_by is not None else None),
        gate_blockers=blockers,
    )


async def list_admin_clusters(
    session: AsyncSession,
    *,
    status: str = "draft",
    page: int = 1,
    size: int | None = None,
    q: str | None = None,
    config: ClusterConfig | None = None,
) -> AdminClusterListResponse:
    """后台簇列表：状态筛选/搜索/分页，带真实计数与门禁缺口。"""
    cfg = config or get_cluster_config()
    if status not in ALLOWED_STATUS_FILTERS:
        raise ClusterAdminInputError("状态筛选取值不合法")
    if page < 1:
        raise ClusterAdminInputError("页码必须从 1 开始")
    effective_size = cfg.admin_list_default_page_size if size is None else size
    if effective_size < 1 or effective_size > cfg.admin_list_max_page_size:
        raise ClusterAdminInputError("每页条数超过上限")
    conditions: list[Any] = []
    if status != "all":
        conditions.append(Cluster.status == status)
    keyword = (q or "").strip()
    if keyword:
        if len(keyword) > 100:
            raise ClusterAdminInputError("搜索词不能超过 100 个字符")
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        title_match = Cluster.title.ilike(f"%{escaped}%", escape="\\")
        if keyword.isdigit():
            try:
                if int(keyword) <= 2**63 - 1:
                    conditions.append(or_(Cluster.id == int(keyword), title_match))
                else:
                    conditions.append(title_match)
            except ValueError:
                conditions.append(title_match)
        else:
            conditions.append(title_match)

    count_stmt = select(func.count(Cluster.id))
    if conditions:
        count_stmt = count_stmt.where(*conditions)
    total = int((await session.execute(count_stmt)).scalar_one())

    stmt = select(Cluster)
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = stmt.order_by(Cluster.id.asc()).limit(effective_size).offset((page - 1) * effective_size)
    clusters = list((await session.execute(stmt)).scalars().all())
    ids = [int(c.id) for c in clusters]
    stats = await _member_stats(session, ids)
    latest = await _latest_versions(session, ids)

    items: list[AdminClusterListItem] = []
    for cluster in clusters:
        ev, prod = stats.get(int(cluster.id), (0, 0))
        blockers = (
            _publish_gate_reasons(ev, prod, cfg) if cluster.status in ("draft", "published") else []
        )
        items.append(
            AdminClusterListItem(
                id=int(cluster.id),
                title=cluster.title,
                status=cluster.status,
                version=int(cluster.version),
                evidence_count=ev,
                product_count=prod,
                coverage_start=cluster.coverage_start,
                coverage_end=cluster.coverage_end,
                gap_score=float(cluster.gap_score) if cluster.gap_score is not None else None,
                trend=cluster.trend,
                signal_level=cluster.signal_level,
                published_at=cluster.published_at,
                published_by=(
                    int(cluster.published_by) if cluster.published_by is not None else None
                ),
                published_version=latest.get(int(cluster.id)),
                gate_blockers=blockers,
            )
        )
    total_pages = (total + effective_size - 1) // effective_size if total else 0
    return AdminClusterListResponse(
        items=items,
        page=page,
        size=effective_size,
        total=total,
        total_pages=total_pages,
    )


async def get_admin_cluster_detail(
    session: AsyncSession, cluster_id: int, *, config: ClusterConfig | None = None
) -> AdminClusterDetailResponse:
    """后台审核详情：工作字段、门禁缺口、成员摘要（无 body）、版本历史。"""
    cfg = config or get_cluster_config()
    cluster = await session.get(Cluster, cluster_id)
    if cluster is None:
        raise ClusterAdminNotFoundError("需求簇不存在")
    stats = (await _member_stats(session, [cluster_id])).get(cluster_id, (0, 0))
    fields = await _cluster_fields(session, cluster, cfg=cfg, stats=stats)

    member_rows = (
        await session.execute(
            select(
                Evidence.id,
                Evidence.product_id,
                Product.name,
                Evidence.summary_60,
                Evidence.rating,
                Evidence.review_date,
                Evidence.theme_id,
            )
            .join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id)
            .join(Product, Product.id == Evidence.product_id)
            .where(ClusterEvidence.cluster_id == cluster_id)
            .order_by(
                Evidence.product_id.asc(),
                Evidence.review_date.desc(),
                Evidence.id.desc(),
            )
        )
    ).all()
    members = [
        AdminClusterMemberItem(
            evidence_id=int(row[0]),
            product_id=int(row[1]),
            product_name=str(row[2]),
            summary_60=str(row[3] or "")[:60],
            rating=int(row[4]) if row[4] is not None else None,
            review_date=row[5],
            theme_id=int(row[6]) if row[6] is not None else None,
        )
        for row in member_rows
    ]

    version_rows = (
        (
            await session.execute(
                select(ClusterVersion)
                .where(ClusterVersion.cluster_id == cluster_id)
                .order_by(ClusterVersion.version.desc())
            )
        )
        .scalars()
        .all()
    )
    versions = [
        AdminClusterVersionItem(
            version=int(row.version),
            published_at=row.published_at,
            published_by=int(row.published_by) if row.published_by is not None else None,
        )
        for row in version_rows
    ]
    latest_published: AdminClusterLatestPublished | None = None
    if version_rows:
        latest = version_rows[0]
        email: str | None = None
        if latest.published_by is not None:
            email_row = (
                await session.execute(
                    select(AppUser.email).where(AppUser.id == int(latest.published_by))
                )
            ).scalar_one_or_none()
            email = _mask_email(str(email_row)) if email_row is not None else None
        latest_published = AdminClusterLatestPublished(
            version=int(latest.version),
            published_at=latest.published_at,
            published_by=(int(latest.published_by) if latest.published_by is not None else None),
            published_by_email=email,
        )
    return AdminClusterDetailResponse(
        cluster=fields,
        latest_published=latest_published,
        members=members,
        versions=versions,
    )


async def update_admin_cluster(
    session: AsyncSession,
    cluster_id: int,
    payload: AdminClusterUpdateRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: ClusterConfig | None = None,
) -> AdminClusterDetailResponse:
    """编辑簇工作字段；发布后编辑不写快照不改前台，直到重新发布。"""
    cfg = config or get_cluster_config()
    cluster = await _fetch_cluster_for_update(session, cluster_id)
    if cluster.status == "archived":
        await session.rollback()
        raise InvalidTransitionError("已归档簇不可编辑")
    provided = set(payload.model_fields_set)
    known = {"title", "one_liner", "scene_tags", "audience_tags", "counter_evidence"}
    provided &= known
    if not provided:
        await session.rollback()
        raise ClusterAdminInputError("至少提供一个可修改字段")
    changes: list[str] = []
    try:
        if "title" in provided:
            if payload.title is None:
                raise ClusterAdminInputError("标题不能为空")
            cluster.title = _clean_single_line(
                payload.title, label="标题", max_chars=cfg.admin_title_max_chars
            )
            changes.append("title")
        if "one_liner" in provided:
            cluster.one_liner = _clean_optional_line(
                payload.one_liner,
                label="一句话定义",
                max_chars=cfg.admin_one_liner_max_chars,
            )
            changes.append("one_liner")
        if "scene_tags" in provided:
            cluster.scene_tags = _clean_tags(payload.scene_tags, label="场景标签", cfg=cfg)
            changes.append("scene_tags")
        if "audience_tags" in provided:
            cluster.audience_tags = _clean_tags(payload.audience_tags, label="人群标签", cfg=cfg)
            changes.append("audience_tags")
        if "counter_evidence" in provided:
            raw = payload.counter_evidence
            if raw is None or not raw.strip():
                cluster.counter_evidence = None
            else:
                cluster.counter_evidence = clean_counter_evidence(
                    raw, max_chars=cfg.counter_evidence_max_chars
                )
            changes.append("counter_evidence")
        cluster.updated_at = _now()
        version_before = int(cluster.version)
        status_before = cluster.status
        await session.commit()
    except ClusterAdminInputError:
        await session.rollback()
        raise
    except Exception:
        await session.rollback()
        raise

    _audit(
        "cluster_updated",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{cluster_id}",
        method="PATCH",
        reason=(
            f"cluster_id={cluster_id};fields={','.join(changes)};"
            f"version={version_before};status={status_before}"
        ),
        trace_id=trace_id,
    )
    return await get_admin_cluster_detail(session, cluster_id, config=cfg)


async def publish_cluster(
    session: AsyncSession,
    cluster_id: int,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: ClusterConfig | None = None,
) -> AdminClusterPublishResponse:
    """发布草稿或重新发布已发布簇：门禁校验、version+1、写含成员 ID 的快照。"""
    cfg = config or get_cluster_config()
    cluster = await _fetch_cluster_for_update(session, cluster_id)
    if cluster.status == "archived":
        await session.rollback()
        raise InvalidTransitionError("已归档簇不可发布")
    stats = (await _member_stats(session, [cluster_id])).get(cluster_id, (0, 0))
    ev, prod = stats
    reasons = _publish_gate_reasons(ev, prod, cfg)
    if reasons:
        await session.rollback()
        raise PublishBlockedError("发布门禁未通过", reasons=reasons)
    was_published = cluster.status == "published"
    now = _now()
    try:
        new_version = int(cluster.version) + 1
        cluster.status = "published"
        cluster.version = new_version
        cluster.published_at = now
        cluster.published_by = operator_id
        cluster.updated_at = now
        cluster.evidence_count = ev
        cluster.product_count = prod
        coverage_start, coverage_end = await _member_coverage(session, cluster_id)
        cluster.coverage_start = coverage_start
        cluster.coverage_end = coverage_end
        ids_map = await member_evidence_ids(session, [cluster_id])
        snapshot = build_cluster_snapshot(
            cluster,
            evidence_count=ev,
            product_count=prod,
            evidence_ids=ids_map.get(cluster_id, []),
        )
        session.add(
            ClusterVersion(
                cluster_id=cluster_id,
                version=new_version,
                snapshot=snapshot,
                published_by=operator_id,
                published_at=now,
            )
        )
        await session.flush()
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    reason = f"cluster_id={cluster_id};version={new_version};republished={was_published}"
    _audit(
        "cluster_published",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{cluster_id}/publish",
        method="POST",
        reason=reason,
        trace_id=trace_id,
    )
    await invalidate_public_caches(reason="publish", cluster_id=cluster_id)
    return AdminClusterPublishResponse(
        cluster_id=cluster_id,
        status="published",
        version=new_version,
        evidence_count=ev,
        product_count=prod,
        published_at=now,
        republished=was_published,
    )


async def unpublish_cluster(
    session: AsyncSession,
    cluster_id: int,
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> AdminClusterStateResponse:
    """下架已发布簇回草稿：前台隐藏，历史快照保留，可再发布。"""
    cluster = await _fetch_cluster_for_update(session, cluster_id)
    current_status = cluster.status
    if current_status != "published":
        await session.rollback()
        raise InvalidTransitionError(f"仅已发布簇可下架回草稿（当前状态：{current_status}）")
    try:
        cluster.status = "draft"
        cluster.updated_at = _now()
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    _audit(
        "cluster_unpublished",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{cluster_id}/unpublish",
        method="POST",
        reason=f"cluster_id={cluster_id};version={int(cluster.version)};status=draft",
        trace_id=trace_id,
    )
    await invalidate_public_caches(reason="unpublish", cluster_id=cluster_id)
    return AdminClusterStateResponse(
        cluster_id=cluster_id, status="draft", version=int(cluster.version)
    )


async def archive_cluster(
    session: AsyncSession,
    cluster_id: int,
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> AdminClusterStateResponse:
    """归档已发布簇（终态）：前台 404，快照与证据保留。"""
    cluster = await _fetch_cluster_for_update(session, cluster_id)
    current_status = cluster.status
    if current_status != "published":
        await session.rollback()
        raise InvalidTransitionError(f"仅已发布簇可归档（当前状态：{current_status}）")
    try:
        cluster.status = "archived"
        cluster.updated_at = _now()
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    _audit(
        "cluster_archived",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{cluster_id}/archive",
        method="POST",
        reason=f"cluster_id={cluster_id};version={int(cluster.version)};status=archived",
        trace_id=trace_id,
    )
    await invalidate_public_caches(reason="archive", cluster_id=cluster_id)
    return AdminClusterStateResponse(
        cluster_id=cluster_id, status="archived", version=int(cluster.version)
    )


async def merge_admin_clusters(
    session: AsyncSession,
    source_id: int,
    target_id: int,
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> AdminClusterMergeResponse:
    """后台合并两个草稿簇（复用 DR-022 merge_clusters）：source 归档、target 版本+1。"""
    if source_id == target_id:
        raise ClusterAdminInputError("source_id 与 target_id 不能相同")
    try:
        summary = await merge_clusters(session, source_id, target_id)
    except LookupError as exc:
        raise ClusterAdminNotFoundError(str(exc)) from exc
    except ValueError as exc:
        message = str(exc)
        if "只允许合并草稿簇" in message:
            raise InvalidTransitionError(message) from exc
        raise ClusterAdminInputError(message) from exc
    _audit(
        "cluster_merged",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{source_id}/merge",
        method="POST",
        reason=(
            f"source_id={source_id};target_id={target_id};"
            f"target_version={summary.target_version}"
        ),
        trace_id=trace_id,
    )
    await invalidate_public_caches(reason="merge", cluster_id=source_id)
    return AdminClusterMergeResponse(
        source_id=summary.source_id,
        target_id=summary.target_id,
        target_status=summary.target_status,
        target_version=summary.target_version,
        moved_evidence=summary.moved_evidence,
        deduplicated_evidence=summary.deduplicated_evidence,
    )


async def split_admin_cluster(
    session: AsyncSession,
    cluster_id: int,
    evidence_ids: list[int],
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> AdminClusterSplitResponse:
    """后台拆分草稿簇（复用 DR-022 split_cluster）。"""
    try:
        summary = await split_cluster(session, cluster_id, evidence_ids)
    except LookupError as exc:
        raise ClusterAdminNotFoundError(str(exc)) from exc
    except ValueError as exc:
        message = str(exc)
        if "只允许拆分草稿簇" in message:
            raise InvalidTransitionError(message) from exc
        raise ClusterAdminInputError(message) from exc
    _audit(
        "cluster_split",
        operator_id=operator_id,
        path=f"/api/admin/clusters/{cluster_id}/split",
        method="POST",
        reason=(
            f"cluster_id={cluster_id};new_cluster_id={summary.new_cluster_id};"
            f"moved={summary.moved_evidence};version={summary.cluster_version}"
        ),
        trace_id=trace_id,
    )
    await invalidate_public_caches(reason="split", cluster_id=cluster_id)
    return AdminClusterSplitResponse(
        cluster_id=summary.cluster_id,
        new_cluster_id=summary.new_cluster_id,
        cluster_status=summary.cluster_status,
        cluster_version=summary.cluster_version,
        new_cluster_version=summary.new_cluster_version,
        moved_evidence=summary.moved_evidence,
        remaining_evidence=summary.remaining_evidence,
    )
