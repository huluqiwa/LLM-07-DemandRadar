"""DR-054 证据包导出/分享：Markdown/JSON 渲染、分享链接生命周期与公开读取。

约束：
- 只读已发布簇机会简报；草稿/归档/缺快照统一按不存在处理；
- 导出/分享均写 `export_log`；分享 token 只存 SHA-256，不落明文、不写日志；
- 不返回/导出 `evidence.body`；评论只保留 ≤60 字摘要与来源链接。
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.export_config import ExportConfig, get_export_config
from app.models.theme import Cluster, ClusterVersion
from app.models.users import AppUser, ExportLog, ExportShare
from app.schemas.opportunity import OpportunityBriefResponse
from app.schemas.opportunity_export import (
    OpportunityExportResponse,
    ShareCreateResponse,
    SharedOpportunityResponse,
    ShareItem,
    ShareListResponse,
)
from app.services.opportunity_brief import (
    OpportunityDisabledError,
    get_opportunity_brief,
)
from app.services.public_cluster_detail import ClusterNotFoundError

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
_EXPORT_FORMATS = ("markdown", "json", "pdf")
SHARE_PATH_PREFIX = "/share/opportunity"


class ExportError(Exception):
    """导出/分享业务错误基类。"""

    status_code: int = 400
    code: str = "export_error"
    default_message: str = "导出请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class ExportDisabledError(ExportError):
    """导出/分享被配置关闭。"""

    status_code = 503
    code = "export_disabled"
    default_message = "导出与分享暂未开放"


class ExportNotFoundError(ExportError):
    """簇不可公开见或不存在。"""

    status_code = 404
    code = "not_found"
    default_message = "需求簇不存在"


class ExportValidationError(ExportError):
    """参数不合法。"""

    status_code = 422
    code = "invalid_request"
    default_message = "导出参数不合法"


class ShareNotFoundError(ExportError):
    """分享链接不存在、已过期、已撤销或簇不可见。"""

    status_code = 404
    code = "share_not_found"
    default_message = "分享链接不存在或已失效"


class ShareForbiddenError(ExportError):
    """无权撤销他人分享。"""

    status_code = 403
    code = "forbidden"
    default_message = "无权操作该分享链接"


class ShareLimitError(ExportError):
    """单簇有效分享数量达到上限。"""

    status_code = 409
    code = "share_limit_reached"
    default_message = "该需求簇的有效分享链接数量已达上限"


def hash_token(token: str) -> str:
    """返回 token 的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_SUMMARY_MAX_CHARS = 60


def _clip_summary(text: str) -> str:
    """合规兜底：任何导出位置评论摘要都不超过 60 字。"""
    return text[:_SUMMARY_MAX_CHARS]


def _md_escape(text: str | None) -> str:
    """转义 Markdown 行内特殊字符并折叠换行，避免破坏格式。"""
    if not text:
        return ""
    value = " ".join(str(text).split())
    for char in ("\\", "`", "*", "_", "[", "]", "(", ")", "#", "|", "<", ">"):
        value = value.replace(char, f"\\{char}")
    return value


def _safe_url(url: str) -> str | None:
    """只允许 http/https 来源链接；拒绝空白/控制字符，返回可放进 Markdown 的 URL。"""
    raw = url.strip()
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return raw.replace("<", "%3C").replace(">", "%3E").replace("(", "%28").replace(")", "%29")


def _fmt_num(value: float | None, digits: int = 2) -> str:
    """格式化数字，空值显示 —。"""
    return "—" if value is None else f"{value:.{digits}f}"


def _fmt_share(value: float | None) -> str:
    """格式化占比（0–1 小数）为百分比。"""
    return "—" if value is None else f"{value * 100:.1f}%"


def _export_meta(
    brief: OpportunityBriefResponse, *, exported_at: datetime, cluster_id: int
) -> dict[str, Any]:
    """导出元数据（JSON 与 Markdown 共用口径）。"""
    return {
        "cluster_id": cluster_id,
        "version": brief.version,
        "data_cutoff": brief.data_cutoff.isoformat() if brief.data_cutoff else None,
        "exported_at": exported_at.isoformat(),
        "methodology_version": brief.methodology.version,
        "note": "仅导出 ≤60 字证据摘要与公开来源链接，不含评论正文。",
    }


def render_markdown(
    brief: OpportunityBriefResponse,
    *,
    exported_at: datetime,
    cluster_id: int,
) -> str:
    """把机会简报渲染为可粘贴到 PRD/飞书/Notion 的 Markdown。"""
    meta = _export_meta(brief, exported_at=exported_at, cluster_id=cluster_id)
    lines: list[str] = [
        f"# {_md_escape(brief.summary.title)}",
        "",
        f"> 数据截止：{meta['data_cutoff'] or '待更新'} · 导出时间：{meta['exported_at']} · "
        f"口径版本：{brief.methodology.version}",
        "",
        "## 判断",
        "",
        (
            f"- 结论：**{_md_escape(brief.verdict.label)}**"
            f"（置信度：{_md_escape(brief.verdict.confidence_label)}）"
        ),
        f"- 说明：{_md_escape(brief.verdict.note)}",
    ]
    for reason in brief.verdict.reasons:
        lines.append(f"- 理由：{_md_escape(reason)}")
    if brief.verdict.data_gaps:
        lines.append("- 数据缺口：" + "；".join(_md_escape(gap) for gap in brief.verdict.data_gaps))
    else:
        lines.append("- 数据缺口：暂无")

    lines.extend(
        [
            "",
            "## 机会一句话",
            "",
            _md_escape(brief.summary.one_liner) or "一句话定义待补充",
            "",
            "## 核心指标",
            "",
            f"- 品类 / 主题：{_md_escape(brief.summary.category_name) or '未分类'} / "
            f"{_md_escape(brief.summary.theme_name) or '未分类主题'}",
            (
                f"- 缺口分：{_fmt_num(brief.summary.gap_score)}"
                f"（{_md_escape(brief.summary.gap_grade) or '—'}）"
            ),
            (
                f"- 信号强度：{_md_escape(brief.summary.signal_level) or '—'}"
                f"（{_md_escape(brief.summary.signal_label) or '—'}）"
            ),
            f"- 趋势：{_md_escape(brief.summary.trend_label) or '—'}",
            f"- 证据 / 产品：{brief.summary.evidence_count} / {brief.summary.product_count}",
            (
                f"- 覆盖区间：{brief.summary.coverage_start or '—'} "
                f"至 {brief.summary.coverage_end or '—'}"
            ),
            "",
            "## 为什么是现在",
            "",
            _md_escape(brief.why_now.note),
            f"- 最近 {brief.why_now.recent_days} 天新增：{brief.why_now.recent_evidence_count} 条",
        ]
    )
    if brief.why_now.coverage_stale or brief.why_now.coverage_short:
        lines.append("- 样本区间不足：请结合数据截止时间阅读")

    audience_text = "、".join(_md_escape(tag) for tag in brief.audience.audience_tags) or "暂无"
    scene_text = "、".join(_md_escape(tag) for tag in brief.audience.scene_tags) or "暂无"
    lines.extend(
        [
            "",
            "## 谁最痛",
            "",
            f"- 说明：{_md_escape(brief.audience.note)}",
            f"- 人群标签：{audience_text}",
            f"- 场景标签：{scene_text}",
            "",
            "## 结构化需求标签",
            "",
        ]
    )
    if brief.structured_tags.items:
        for tag_item in brief.structured_tags.items:
            evidence_ids = "、".join(f"#{eid}" for eid in tag_item.evidence_ids)
            suffix = f"；证据 {evidence_ids}" if evidence_ids else ""
            lines.append(
                f"- {_md_escape(tag_item.label)}：{_md_escape(tag_item.value)}"
                f"（{tag_item.evidence_count} 条{suffix}）"
            )
    else:
        lines.append("- 暂无结构化标签（待抽取/审核）")

    lines.extend(["", "## 现有替代（推断）", "", _md_escape(brief.alternatives.note), ""])
    if brief.alternatives.items:
        for alt_item in brief.alternatives.items:
            lines.append(
                f"- {_md_escape(alt_item.name)}：缺口分 {_fmt_num(alt_item.gap_score)} · "
                f"占比 {_fmt_share(alt_item.theme_share)}"
            )
    else:
        lines.append("- 暂无同主题替代候选")

    lines.extend(["", "## 竞品缺口", "", _md_escape(brief.competitor_gap.note), ""])
    if brief.competitor_gap.items:
        for comp_item in brief.competitor_gap.items:
            label = f"（{_md_escape(comp_item.gap_label)}）" if comp_item.gap_label else ""
            lines.append(
                f"- {_md_escape(comp_item.name)}：主题占比 {_fmt_share(comp_item.theme_share)} · "
                f"缺口分 {_fmt_num(comp_item.gap_score)}{label}"
            )
    else:
        lines.append("- 暂无可比竞品快照")

    lines.extend(["", "## 可切入角度", "", _md_escape(brief.wedge.note), ""])
    if brief.wedge.items:
        lines.extend(f"- {_md_escape(item)}" for item in brief.wedge.items)
    else:
        lines.append("- 暂无切入角度")

    lines.extend(
        [
            "",
            "## 反证与风险",
            "",
            f"- 反证记录：{_md_escape(brief.risks.counter_evidence) or '暂无反证记录'}",
        ]
    )
    lines.extend(f"- {_md_escape(risk)}" for risk in brief.risks.items)

    lines.extend(["", "## 下一步验证", "", _md_escape(brief.validation.note), ""])
    if brief.validation.items:
        lines.extend(
            f"{index}. {_md_escape(item)}"
            for index, item in enumerate(brief.validation.items, start=1)
        )
    else:
        lines.append("- 暂无验证动作")

    lines.extend(["", "## 证据清单", "", "仅导出 ≤60 字摘要与公开来源链接，不含评论正文。", ""])
    if brief.evidence:
        for ev_item in brief.evidence:
            url = _safe_url(ev_item.source_url)
            summary = _md_escape(_clip_summary(ev_item.summary_60))
            link = f"[{summary}]({url})" if url else summary
            lines.append(
                f"- [E{ev_item.id}] {link} — {_md_escape(ev_item.product_name)} · "
                f"{ev_item.rating if ev_item.rating is not None else '—'} 星 · "
                f"{ev_item.review_date}"
            )
    else:
        lines.append("- 暂无公开证据")

    lines.extend(
        [
            "",
            "## 方法论",
            "",
            _md_escape(brief.methodology.gap_score_note),
            "",
            _md_escape(brief.methodology.sample_note),
            "",
            f"版本 {brief.methodology.version} · 数据截止 {meta['data_cutoff'] or '待更新'}",
            "",
        ]
    )
    return "\n".join(lines)


def render_export_json(
    brief: OpportunityBriefResponse,
    *,
    exported_at: datetime,
    cluster_id: int,
) -> str:
    """返回与公开机会简报同构的 JSON 字符串，并附 `export_meta`。"""
    payload = brief.model_dump(mode="json")
    for item in payload.get("evidence", []):
        if isinstance(item, dict) and isinstance(item.get("summary_60"), str):
            item["summary_60"] = _clip_summary(item["summary_60"])
    payload["export_meta"] = _export_meta(brief, exported_at=exported_at, cluster_id=cluster_id)
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _is_active(share: ExportShare, now: datetime) -> bool:
    """分享是否仍有效（未撤销且未过期）。"""
    expires_at = share.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    revoked_at = share.revoked_at
    if revoked_at is not None and revoked_at.tzinfo is None:
        revoked_at = revoked_at.replace(tzinfo=UTC)
    return revoked_at is None and expires_at > now


async def _load_public_brief(session: AsyncSession, cluster_id: int) -> OpportunityBriefResponse:
    """读取公开机会简报；映射为导出错误。"""
    try:
        return await get_opportunity_brief(
            session,
            cluster_id=cluster_id,
            redis_client=None,
        )
    except ClusterNotFoundError as exc:
        raise ExportNotFoundError() from exc
    except OpportunityDisabledError as exc:
        raise ExportDisabledError() from exc


async def export_brief(
    session: AsyncSession,
    *,
    user_id: int,
    cluster_id: int,
    format: str,
    config: ExportConfig | None = None,
) -> OpportunityExportResponse:
    """导出 Markdown/JSON/PDF 记录并写 `export_log`。"""
    cfg = config or get_export_config()
    if not cfg.enabled:
        raise ExportDisabledError()
    if format not in _EXPORT_FORMATS:
        raise ExportValidationError("format 只能为 markdown / json / pdf")
    brief = await _load_public_brief(session, cluster_id)
    now = datetime.now(UTC)
    if format == "markdown":
        content = render_markdown(brief, exported_at=now, cluster_id=cluster_id)
        ext = "md"
        content_type = "text/markdown; charset=utf-8"
    elif format == "json":
        content = render_export_json(brief, exported_at=now, cluster_id=cluster_id)
        ext = "json"
        content_type = "application/json; charset=utf-8"
    else:
        content = ""
        ext = "pdf"
        content_type = "application/pdf"
    session.add(ExportLog(user_id=user_id, cluster_id=cluster_id, format=format))
    await session.commit()
    filename = f"{cfg.filename_prefix}-opportunity-{cluster_id}-{now:%Y%m%d}.{ext}"
    return OpportunityExportResponse(
        cluster_id=cluster_id,
        format=format,  # type: ignore[arg-type]
        filename=filename,
        content_type=content_type,
        content=content,
        exported_at=now,
    )


async def create_share(
    session: AsyncSession,
    *,
    user_id: int,
    actor_role: str,
    cluster_id: int,
    expires_days: int | None = None,
    config: ExportConfig | None = None,
    trace_id: str | None = None,
) -> ShareCreateResponse:
    """创建只读分享链接；token 只返回一次，库里只存哈希。"""
    cfg = config or get_export_config()
    if not cfg.enabled:
        raise ExportDisabledError()
    days = cfg.share_ttl_days if expires_days is None else expires_days
    if not (cfg.share_min_ttl_days <= days <= cfg.share_max_ttl_days):
        raise ExportValidationError(
            f"expires_days 必须在 {cfg.share_min_ttl_days}–{cfg.share_max_ttl_days} 之间"
        )
    await _load_public_brief(session, cluster_id)
    now = datetime.now(UTC)
    # 同一用户并发创建时按用户行串行，避免同时越过单簇有效分享上限。
    await session.execute(select(AppUser.id).where(AppUser.id == user_id).with_for_update())
    active_count = int(
        (
            await session.execute(
                select(func.count())
                .select_from(ExportShare)
                .where(
                    ExportShare.created_by == user_id,
                    ExportShare.cluster_id == cluster_id,
                    ExportShare.revoked_at.is_(None),
                    ExportShare.expires_at > now,
                )
            )
        ).scalar_one()
    )
    if active_count >= cfg.share_max_per_cluster:
        raise ShareLimitError()
    token = secrets.token_urlsafe(cfg.token_bytes)
    expires_at = now + timedelta(days=days)
    share = ExportShare(
        token_hash=hash_token(token),
        cluster_id=cluster_id,
        created_by=user_id,
        expires_at=expires_at,
    )
    session.add(share)
    await session.flush()
    session.add(ExportLog(user_id=user_id, cluster_id=cluster_id, format="share"))
    await session.commit()
    write_audit_event(
        "share_created",
        result="success",
        user_id=user_id,
        role=actor_role,
        method="POST",
        path=f"/api/opportunities/{cluster_id}/shares",
        reason=f"share_id={share.id};cluster_id={cluster_id};expires_days={days}",
        trace_id=trace_id,
    )
    return ShareCreateResponse(
        id=int(share.id),
        cluster_id=cluster_id,
        token=token,
        path=f"{SHARE_PATH_PREFIX}/{token}",
        expires_at=expires_at,
    )


async def list_shares(
    session: AsyncSession,
    *,
    user_id: int,
    cluster_id: int,
    limit: int = 50,
) -> ShareListResponse:
    """列出当前用户对某簇创建的分享（不含 token/hash，默认最多 50 条）。"""
    safe_limit = max(1, min(int(limit), 200))
    rows = (
        (
            await session.execute(
                select(ExportShare)
                .where(
                    ExportShare.created_by == user_id,
                    ExportShare.cluster_id == cluster_id,
                )
                .order_by(ExportShare.created_at.desc(), ExportShare.id.desc())
                .limit(safe_limit)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    visible_row = (
        await session.execute(
            select(Cluster.id)
            .join(ClusterVersion, ClusterVersion.cluster_id == Cluster.id)
            .where(Cluster.id == cluster_id, Cluster.status == "published")
            .limit(1)
        )
    ).scalar_one_or_none()
    cluster_visible = visible_row is not None
    return ShareListResponse(
        items=[
            ShareItem(
                id=int(row.id),
                cluster_id=int(row.cluster_id),
                created_at=row.created_at,
                expires_at=row.expires_at,
                revoked_at=row.revoked_at,
                active=_is_active(row, now) and cluster_visible,
                cluster_visible=cluster_visible,
            )
            for row in rows
        ]
    )


async def revoke_share(
    session: AsyncSession,
    *,
    actor_id: int,
    actor_role: str,
    share_id: int,
    trace_id: str | None = None,
) -> None:
    """撤销分享：owner 或管理员；重复撤销幂等（行锁避免并发重复写日志）。"""
    share = (
        await session.execute(
            select(ExportShare).where(ExportShare.id == share_id).with_for_update()
        )
    ).scalar_one_or_none()
    if share is None:
        raise ShareNotFoundError()
    if share.created_by != actor_id and actor_role != "admin":
        raise ShareForbiddenError()
    if share.revoked_at is not None:
        return
    share.revoked_at = datetime.now(UTC)
    session.add(ExportLog(user_id=actor_id, cluster_id=share.cluster_id, format="share_revoke"))
    await session.commit()
    write_audit_event(
        "share_revoked",
        result="success",
        user_id=actor_id,
        role=actor_role,
        method="DELETE",
        path=f"/api/shares/{share_id}",
        reason=f"share_id={share_id};cluster_id={share.cluster_id};owner={share.created_by}",
        trace_id=trace_id,
    )


async def get_shared_brief(
    session: AsyncSession,
    *,
    token: str,
    config: ExportConfig | None = None,
) -> SharedOpportunityResponse:
    """按 token 读取只读分享；过期/撤销/簇不可见统一 ShareNotFound。"""
    cfg = config or get_export_config()
    if not cfg.enabled:
        raise ExportDisabledError()
    if not isinstance(token, str) or not _TOKEN_RE.match(token):
        raise ShareNotFoundError()
    share = (
        await session.execute(
            select(ExportShare).where(ExportShare.token_hash == hash_token(token))
        )
    ).scalar_one_or_none()
    if share is None or not _is_active(share, datetime.now(UTC)):
        raise ShareNotFoundError()
    try:
        brief = await _load_public_brief(session, int(share.cluster_id))
    except ExportNotFoundError as exc:
        raise ShareNotFoundError() from exc
    return SharedOpportunityResponse(expires_at=share.expires_at, brief=brief)
