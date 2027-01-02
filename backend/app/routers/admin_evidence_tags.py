"""DR-053 后台结构化标签审核路由（受 `/api/admin/*` 中间件保护）。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_admin_actor
from app.schemas.evidence_tags import (
    AdminEvidenceTagItem,
    AdminEvidenceTagListResponse,
    EvidenceTagMergeRequest,
    EvidenceTagMergeResponse,
    EvidenceTagReviewRequest,
    EvidenceTagReviewResponse,
)
from app.services import evidence_tags as service
from app.services.evidence_tags import EvidenceTagError

router = APIRouter(prefix="/admin/evidence-tags", tags=["admin-evidence-tags"])


def _to_item(row: service.AdminTagRow) -> AdminEvidenceTagItem:
    """把服务层行映射为 API schema。"""
    return AdminEvidenceTagItem(
        id=row.id,
        evidence_id=row.evidence_id,
        tag_type=row.tag_type,
        tag_label=row.tag_label,
        value=row.value,
        quote_60=row.quote_60,
        confidence=row.confidence,  # type: ignore[arg-type]
        method=row.method,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        product_name=row.product_name,
        summary_60=row.summary_60,
        rating=row.rating,
        review_date=row.review_date,
        created_at=row.created_at,
    )


@router.get("", response_model=AdminEvidenceTagListResponse)
async def list_evidence_tags(
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    status: Annotated[Literal["pending", "approved", "rejected"] | None, Query()] = None,
    tag_type: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AdminEvidenceTagListResponse:
    """列出待审核/已审核标签。"""
    rows = await service.list_admin_tags(session, status=status, tag_type=tag_type, limit=limit)
    total = await service.count_admin_tags(session, status=status, tag_type=tag_type)
    return AdminEvidenceTagListResponse(items=[_to_item(row) for row in rows], total=total)


@router.patch("/{tag_id}", response_model=EvidenceTagReviewResponse)
async def review_evidence_tag(
    tag_id: int,
    payload: EvidenceTagReviewRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> EvidenceTagReviewResponse:
    """批准/拒绝单条标签；审核后失效公共缓存。"""
    try:
        tag = await service.review_tag(
            session, tag_id=tag_id, status=payload.status, admin_id=actor
        )
    except EvidenceTagError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return EvidenceTagReviewResponse(id=int(tag.id), status=payload.status)


@router.post("/merge", response_model=EvidenceTagMergeResponse)
async def merge_evidence_tags(
    payload: EvidenceTagMergeRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> EvidenceTagMergeResponse:
    """把同类型同义值合并到目标值；重复证据行去重删除。"""
    try:
        updated, deleted = await service.merge_tags(
            session,
            tag_type=payload.tag_type,
            source_values=payload.source_values,
            target_value=payload.target_value,
            admin_id=actor,
        )
    except EvidenceTagError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return EvidenceTagMergeResponse(updated=updated, deleted=deleted)
