"""后台主题词表 / 意图词表配置与试跑服务（DR-044）。

试跑只读：只做 SELECT，用与生产相同的纯函数（主题归类 `pipeline.theme_match`、
搜索意图 `search_intent.evaluate_intent`）在内存中对比，不写任何表。
"""

from __future__ import annotations

import asyncio
import math
import re
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.models.catalog import Category, Evidence
from app.models.search import IntentTerm
from app.models.theme import Theme, ThemeCandidate
from app.models.users import SearchLog
from app.pipeline.theme_match import ThemeRule, classify_text, compile_rules
from app.repositories import public_search as search_repo
from app.schemas.vocab_admin import (
    CategoryOption,
    IntentDryrunSample,
    IntentDryrunSide,
    IntentTermCreateRequest,
    IntentTermDraft,
    IntentTermDryrunRequest,
    IntentTermDryrunResponse,
    IntentTermExportResponse,
    IntentTermItem,
    IntentTermListResponse,
    IntentTermUpdateRequest,
    ThemeCreateRequest,
    ThemeDryrunBucket,
    ThemeDryrunRequest,
    ThemeDryrunResponse,
    ThemeDryrunSample,
    ThemeDryrunSide,
    ThemeExportResponse,
    ThemeItem,
    ThemeListResponse,
    ThemeUpdateRequest,
)
from app.search_config import get_search_config
from app.search_intent import (
    CategoryCandidate,
    EvaluativeTerm,
    ProductKey,
    ThemeKeyword,
    evaluate_intent,
)
from app.services import public_search as public_search_service
from app.services.reference_invalidation import publish_reference_invalidation
from app.vocab_admin_config import VocabAdminConfig, get_vocab_admin_config

_BACKREFERENCE = re.compile(r"\\[1-9]")
_NAMED_BACKREFERENCE = re.compile(r"\(\?P=[^)]+\)")


class VocabAdminError(Exception):
    """词表管理业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code
        super().__init__(message)


class VocabNotFoundError(VocabAdminError):
    status_code = 404
    code = "not_found"


class VocabConflictError(VocabAdminError):
    status_code = 409
    code = "conflict"


class VocabInputError(VocabAdminError):
    status_code = 422
    code = "invalid_request"


def _audit(
    event: str,
    *,
    operator_id: int,
    method: str,
    path: str,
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


def _has_control(text: str) -> bool:
    """拒绝 ASCII 控制字符、DEL 及 Unicode 控制/格式/孤立代理/行分隔字符。"""
    return any(
        ord(ch) < 32 or ord(ch) == 127 or unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for ch in text
    )


def _validate_theme_code(raw: str, cfg: VocabAdminConfig) -> str:
    code = raw.strip()
    if not re.fullmatch(cfg.theme_code_pattern, code):
        raise VocabInputError("主题编码格式不合法（需匹配配置的 theme_code_pattern）")
    return code


def _has_unsafe_group_quantifier(pattern: str) -> bool:
    """结构化检查：被量词修饰的分组内部若含量词或分支，可能触发回溯风暴。"""
    stack: list[int] = []
    in_class = False
    escaped = False
    for index, ch in enumerate(pattern):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if in_class:
            if ch == "]":
                in_class = False
            continue
        if ch == "[":
            in_class = True
            continue
        if ch == "(":
            stack.append(index)
            continue
        if ch != ")" or not stack:
            continue
        start = stack.pop()
        body = pattern[start + 1 : index]
        if body.startswith("?"):
            if body.startswith("?P<"):
                end = body.find(">")
                body = body[end + 1 :] if end >= 0 else ""
            elif body.startswith(("?<=", "?<!")):
                body = body[3:]
            else:
                body = body[2:]
        next_char = pattern[index + 1] if index + 1 < len(pattern) else ""
        if next_char and next_char in "*+?{":
            if "|" in body or any(mark in body for mark in "*+?{"):
                return True
    return False


def _count_unbounded_quantifiers(pattern: str) -> int:
    """统计字符类与转义之外的无界量词（*、+、{m,}）个数。"""
    count = 0
    in_class = False
    escaped = False
    index = 0
    while index < len(pattern):
        ch = pattern[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if ch == "\\":
            escaped = True
            index += 1
            continue
        if in_class:
            if ch == "]":
                in_class = False
            index += 1
            continue
        if ch == "[":
            in_class = True
            index += 1
            continue
        if ch in "*+":
            count += 1
        elif ch == "{" and re.match(r"\{\d+,\}", pattern[index:]):
            count += 1
        index += 1
    return count


def _raise_integrity_error(exc: IntegrityError, conflict_message: str) -> None:
    """数据库完整性错误映射：CHECK 违例按输入错误 422，其余按唯一冲突 409。"""
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if sqlstate == "23514":
        raise VocabInputError("字段取值不满足约束") from exc
    raise VocabConflictError(conflict_message) from exc


def _validate_theme_name(raw: str, cfg: VocabAdminConfig) -> str:
    name = raw.strip()
    if not name:
        raise VocabInputError("主题名称不能为空")
    if len(name) > cfg.theme_name_max_chars:
        raise VocabInputError(f"主题名称不能超过 {cfg.theme_name_max_chars} 个字符")
    if _has_control(name):
        raise VocabInputError("主题名称不能包含控制字符")
    return name


def _validate_keywords(raw: list[str], cfg: VocabAdminConfig) -> list[str]:
    if len(raw) > cfg.theme_keywords_max:
        raise VocabInputError(f"关键词最多 {cfg.theme_keywords_max} 个")
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise VocabInputError("关键词必须是文本")
        word = item.strip()
        if not word:
            continue
        if len(word) > cfg.theme_keyword_max_chars:
            raise VocabInputError(f"单个关键词不能超过 {cfg.theme_keyword_max_chars} 个字符")
        if _has_control(word):
            raise VocabInputError("关键词不能包含控制字符")
        if word not in cleaned:
            cleaned.append(word)
    if len(cleaned) > cfg.theme_keywords_max:
        raise VocabInputError(f"关键词最多 {cfg.theme_keywords_max} 个")
    return cleaned


def _validate_regexes(raw: list[str], cfg: VocabAdminConfig) -> list[str]:
    if len(raw) > cfg.theme_regex_max:
        raise VocabInputError(f"正则最多 {cfg.theme_regex_max} 条")
    cleaned: list[str] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, str):
            raise VocabInputError("正则必须是文本")
        pattern = item.strip()
        if not pattern:
            continue
        if len(pattern) > cfg.theme_regex_max_chars:
            raise VocabInputError(f"第 {index} 条正则不能超过 {cfg.theme_regex_max_chars} 个字符")
        if _has_control(pattern):
            raise VocabInputError(f"第 {index} 条正则不能包含控制字符")
        if _BACKREFERENCE.search(pattern) or _NAMED_BACKREFERENCE.search(pattern):
            raise VocabInputError(f"第 {index} 条正则不允许反向引用")
        if _count_unbounded_quantifiers(pattern) > 1:
            raise VocabInputError(
                f"第 {index} 条正则最多允许 1 个无界量词（*、+、{{m,}}），请拆分或改写"
            )
        if _has_unsafe_group_quantifier(pattern):
            raise VocabInputError(
                f"第 {index} 条正则含可疑嵌套量词/分支量词（可能引发回溯风暴），请拆分或改写"
            )
        try:
            re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise VocabInputError(f"第 {index} 条正则不合法：{exc}") from exc
        if pattern not in cleaned:
            cleaned.append(pattern)
    if len(cleaned) > cfg.theme_regex_max:
        raise VocabInputError(f"正则最多 {cfg.theme_regex_max} 条")
    return cleaned


def _validate_priority(value: int, cfg: VocabAdminConfig) -> int:
    if value < cfg.theme_priority_min or value > cfg.theme_priority_max:
        raise VocabInputError(f"优先级需在 {cfg.theme_priority_min}–{cfg.theme_priority_max} 之间")
    return int(value)


async def _validate_parent(
    session: AsyncSession,
    *,
    parent_id: int | None,
    current_id: int | None,
    cfg: VocabAdminConfig,
) -> None:
    """校验父级存在、不是自身、沿父链不成环且层级不超过上限。"""
    if parent_id is None:
        return
    rows = (await session.execute(select(Theme.id, Theme.parent_id))).all()
    parents = {int(r[0]): (int(r[1]) if r[1] is not None else None) for r in rows}
    if parent_id not in parents:
        raise VocabInputError("父级主题不存在")
    if current_id is not None and parent_id == current_id:
        raise VocabInputError("父级主题不能是自身")
    seen: set[int] = set()
    if current_id is not None:
        seen.add(current_id)
    node: int | None = parent_id
    depth = 1
    while node is not None:
        if node in seen:
            raise VocabInputError("主题父级不能成环")
        if depth > cfg.theme_parent_max_depth:
            raise VocabInputError(f"主题层级不能超过 {cfg.theme_parent_max_depth} 层")
        seen.add(node)
        node = parents.get(node)
        depth += 1


async def _theme_item(session: AsyncSession, theme: Theme, matched: int) -> ThemeItem:
    return ThemeItem(
        id=int(theme.id),
        code=theme.code,
        name=theme.name,
        parent_id=int(theme.parent_id) if theme.parent_id is not None else None,
        keywords=list(theme.keywords or []),
        regex_patterns=list(theme.regex_patterns or []),
        priority=int(theme.priority),
        is_active=bool(theme.is_active),
        matched_evidence_count=int(matched),
        updated_at=theme.updated_at,
    )


async def _matched_counts(session: AsyncSession) -> dict[int, int]:
    rows = (
        await session.execute(
            select(Evidence.theme_id, func.count(Evidence.id))
            .where(Evidence.theme_id.is_not(None))
            .group_by(Evidence.theme_id)
        )
    ).all()
    return {int(row[0]): int(row[1]) for row in rows if row[0] is not None}


async def list_themes_admin(
    session: AsyncSession, *, include_inactive: bool = True
) -> ThemeListResponse:
    """主题词表列表（含命中证据数）与未命中候选池总数。"""
    stmt = select(Theme).order_by(Theme.priority.desc(), Theme.id.asc())
    if not include_inactive:
        stmt = stmt.where(Theme.is_active.is_(True))
    themes = list((await session.execute(stmt)).scalars().all())
    counts = await _matched_counts(session)
    pending = int(
        (
            await session.execute(
                select(func.count(ThemeCandidate.id)).where(ThemeCandidate.status == "pending")
            )
        ).scalar_one()
    )
    items = [await _theme_item(session, theme, counts.get(int(theme.id), 0)) for theme in themes]
    return ThemeListResponse(items=items, pending_candidate_total=pending)


async def create_theme(
    session: AsyncSession,
    payload: ThemeCreateRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> ThemeItem:
    """新建主题规则；code 唯一，保存后下次归类立即生效。"""
    cfg = config or get_vocab_admin_config()
    code = _validate_theme_code(payload.code, cfg)
    name = _validate_theme_name(payload.name, cfg)
    keywords = _validate_keywords(payload.keywords, cfg)
    regexes = _validate_regexes(payload.regex_patterns, cfg)
    priority = _validate_priority(payload.priority, cfg)
    await _validate_parent(session, parent_id=payload.parent_id, current_id=None, cfg=cfg)
    exists = (
        await session.execute(select(Theme.id).where(Theme.code == code))
    ).scalar_one_or_none()
    if exists is not None:
        raise VocabConflictError("主题编码已存在")
    now = datetime.now(UTC)
    theme = Theme(
        code=code,
        name=name,
        parent_id=payload.parent_id,
        keywords=keywords,
        regex_patterns=regexes,
        priority=priority,
        is_active=payload.is_active,
        updated_at=now,
    )
    session.add(theme)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        _raise_integrity_error(exc, "主题编码已存在")
    except Exception:
        await session.rollback()
        raise
    _audit(
        "theme_created",
        operator_id=operator_id,
        method="POST",
        path="/api/admin/themes",
        reason=f"theme_id={int(theme.id)};code={code}",
        trace_id=trace_id,
    )
    return await _theme_item(session, theme, 0)


async def update_theme(
    session: AsyncSession,
    theme_id: int,
    payload: ThemeUpdateRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> ThemeItem:
    """编辑主题规则（code 不可改）；保存后下次归类立即生效，不自动重跑历史归类。"""
    cfg = config or get_vocab_admin_config()
    theme = await session.get(Theme, theme_id)
    if theme is None:
        raise VocabNotFoundError("主题不存在")
    provided = set(payload.model_fields_set)
    known = {"code", "name", "parent_id", "keywords", "regex_patterns", "priority", "is_active"}
    provided &= known
    if "code" in provided and payload.code is None:
        raise VocabInputError("code 不能为 null")
    if "code" in provided and payload.code is not None and payload.code.strip() != theme.code:
        raise VocabInputError("主题编码创建后不可修改")
    for field in ("name", "keywords", "regex_patterns", "priority", "is_active"):
        if field in provided and getattr(payload, field) is None:
            raise VocabInputError(f"{field} 不能为 null")
    if not (provided - {"code"}):
        raise VocabInputError("至少提供一个可修改字段")
    changes: list[str] = []
    try:
        if "name" in provided and payload.name is not None:
            new_name = _validate_theme_name(payload.name, cfg)
            if new_name != theme.name:
                theme.name = new_name
                changes.append("name")
        if "parent_id" in provided:
            await _validate_parent(
                session, parent_id=payload.parent_id, current_id=theme_id, cfg=cfg
            )
            if payload.parent_id != theme.parent_id:
                theme.parent_id = payload.parent_id
                changes.append("parent_id")
        if "keywords" in provided and payload.keywords is not None:
            new_keywords = _validate_keywords(payload.keywords, cfg)
            if new_keywords != list(theme.keywords or []):
                theme.keywords = new_keywords
                changes.append("keywords")
        if "regex_patterns" in provided and payload.regex_patterns is not None:
            new_regexes = _validate_regexes(payload.regex_patterns, cfg)
            if new_regexes != list(theme.regex_patterns or []):
                theme.regex_patterns = new_regexes
                changes.append("regex_patterns")
        if "priority" in provided and payload.priority is not None:
            new_priority = _validate_priority(payload.priority, cfg)
            if new_priority != theme.priority:
                theme.priority = new_priority
                changes.append("priority")
        if "is_active" in provided and payload.is_active is not None:
            new_active = bool(payload.is_active)
            if new_active != theme.is_active:
                theme.is_active = new_active
                changes.append("is_active")
        if not changes:
            raise VocabInputError("没有实际变更")
        theme.updated_at = datetime.now(UTC)
        await session.commit()
    except VocabAdminError:
        await session.rollback()
        raise
    except Exception:
        await session.rollback()
        raise
    _audit(
        "theme_updated",
        operator_id=operator_id,
        method="PATCH",
        path=f"/api/admin/themes/{theme_id}",
        reason=f"theme_id={theme_id};code={theme.code};fields={','.join(changes)}",
        trace_id=trace_id,
    )
    counts = await _matched_counts(session)
    return await _theme_item(session, theme, counts.get(theme_id, 0))


def _draft_rules(drafts: list[Any], cfg: VocabAdminConfig) -> tuple[tuple[Any, ...], list[str]]:
    """把草稿主题列表校验并编译为纯函数规则；返回 (compiled, codes)。"""
    rules: list[ThemeRule] = []
    codes: list[str] = []
    seen_codes: set[str] = set()
    total_keywords = 0
    total_regexes = 0
    existing_ids = [int(d.id) for d in drafts if d.id is not None]
    next_id = max(existing_ids, default=0) + 1
    for draft in drafts:
        code = _validate_theme_code(draft.code, cfg)
        if code in seen_codes:
            raise VocabInputError(f"草稿主题编码重复：{code}")
        seen_codes.add(code)
        if draft.name is not None:
            _validate_theme_name(draft.name, cfg)
        keywords = _validate_keywords(list(draft.keywords), cfg)
        regexes = _validate_regexes(list(draft.regex_patterns), cfg)
        total_keywords += len(keywords)
        total_regexes += len(regexes)
        if total_keywords > cfg.dryrun_theme_total_keywords_max:
            raise VocabInputError(
                f"草稿关键词总数不能超过 {cfg.dryrun_theme_total_keywords_max} 个"
            )
        if total_regexes > cfg.dryrun_theme_total_regex_max:
            raise VocabInputError(f"草稿正则总数不能超过 {cfg.dryrun_theme_total_regex_max} 条")
        priority = _validate_priority(int(draft.priority), cfg)
        if draft.id is not None:
            rule_id = int(draft.id)
        else:
            # 新主题在试跑中按“插入后更大的自增 id”参与同优先级/同命中仲裁，
            # 避免负数 id 在平局时错误胜出，保存后却落选（M8）。
            rule_id = next_id
            next_id += 1
        rules.append(
            ThemeRule(
                id=rule_id,
                code=code,
                priority=priority,
                keywords=tuple(keywords),
                regex_patterns=tuple(regexes),
                is_active=bool(draft.is_active),
            )
        )
        codes.append(code)
    return compile_rules(rules), codes


def _side_counts(outcomes: list[tuple[int, str | None]], codes: list[str]) -> ThemeDryrunSide:
    by_theme = {code: 0 for code in codes}
    matched = 0
    for _, winner in outcomes:
        if winner is not None:
            matched += 1
            by_theme[winner] = by_theme.get(winner, 0) + 1
    return ThemeDryrunSide(
        matched=matched,
        unmatched=len(outcomes) - matched,
        by_theme={k: v for k, v in by_theme.items() if v > 0},
    )


def _compute_theme_dryrun(
    evidence_rows: list[Any],
    current_compiled: tuple[Any, ...],
    proposed_compiled: tuple[Any, ...],
    current_codes: list[str],
    proposed_codes: list[str],
    sample_limit: int,
) -> ThemeDryrunResponse:
    """同步纯计算主题试跑对比（在线程中执行，不触碰数据库/会话）。"""
    before: list[tuple[int, str | None]] = []
    after: list[tuple[int, str | None]] = []
    newly: list[ThemeDryrunSample] = []
    lost: list[ThemeDryrunSample] = []
    changed: list[ThemeDryrunSample] = []
    newly_count = lost_count = changed_count = 0
    for ev_id, product_id, body, summary in evidence_rows:
        text = str(body or "")
        before_winner = classify_text(text, current_compiled).winner
        after_winner = classify_text(text, proposed_compiled).winner
        before_code = before_winner.code if before_winner is not None else None
        after_code = after_winner.code if after_winner is not None else None
        before.append((int(ev_id), before_code))
        after.append((int(ev_id), after_code))
        sample = ThemeDryrunSample(
            evidence_id=int(ev_id),
            product_id=int(product_id),
            summary_60=str(summary or "")[:60],
            before_code=before_code,
            after_code=after_code,
        )
        if before_code is None and after_code is not None:
            newly_count += 1
            if len(newly) < sample_limit:
                newly.append(sample)
        elif before_code is not None and after_code is None:
            lost_count += 1
            if len(lost) < sample_limit:
                lost.append(sample)
        elif before_code is not None and after_code is not None and before_code != after_code:
            changed_count += 1
            if len(changed) < sample_limit:
                changed.append(sample)
    return ThemeDryrunResponse(
        sample_size=len(evidence_rows),
        before=_side_counts(before, current_codes),
        after=_side_counts(after, proposed_codes),
        newly_matched=ThemeDryrunBucket(count=newly_count, samples=newly),
        lost_matched=ThemeDryrunBucket(count=lost_count, samples=lost),
        changed_theme=ThemeDryrunBucket(count=changed_count, samples=changed),
    )


async def dryrun_themes(
    session: AsyncSession,
    payload: ThemeDryrunRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> ThemeDryrunResponse:
    """试跑主题草稿规则：最近 N 条证据上对比当前规则与草稿规则，严格只读。"""
    cfg = config or get_vocab_admin_config()
    proposed_compiled, proposed_codes = _draft_rules(payload.themes, cfg)

    current_rows = (
        (
            await session.execute(
                select(Theme).where(Theme.is_active.is_(True)).order_by(Theme.id.asc())
            )
        )
        .scalars()
        .all()
    )
    current_rules = [
        ThemeRule(
            id=int(row.id),
            code=row.code,
            priority=int(row.priority),
            keywords=tuple(row.keywords or ()),
            regex_patterns=tuple(row.regex_patterns or ()),
            is_active=True,
        )
        for row in current_rows
    ]
    current_compiled = compile_rules(current_rules)
    current_codes = [row.code for row in current_rows]

    evidence_rows = (
        await session.execute(
            select(Evidence.id, Evidence.product_id, Evidence.body, Evidence.summary_60)
            .order_by(Evidence.review_date.desc(), Evidence.id.desc())
            .limit(cfg.dryrun_evidence_limit)
        )
    ).all()

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                _compute_theme_dryrun,
                list(evidence_rows),
                current_compiled,
                proposed_compiled,
                current_codes,
                proposed_codes,
                cfg.dryrun_sample_limit,
            ),
            timeout=cfg.dryrun_timeout_seconds,
        )
    except TimeoutError as exc:
        await session.rollback()
        raise VocabAdminError(
            "试跑计算超时，请减少规则数量后重试", status_code=504, code="timeout"
        ) from exc
    await session.rollback()
    _audit(
        "theme_dryrun",
        operator_id=operator_id,
        method="POST",
        path="/api/admin/themes/dryrun",
        reason=f"sample_size={len(evidence_rows)};draft_themes={len(payload.themes)}",
        trace_id=trace_id,
    )
    return result


async def export_themes(
    session: AsyncSession,
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> ThemeExportResponse:
    """导出当前 DB 主题词表（备份/灾后重建参考）。"""
    listed = await list_themes_admin(session, include_inactive=True)
    _audit(
        "vocab_exported",
        operator_id=operator_id,
        method="GET",
        path="/api/admin/themes/export",
        reason=f"kind=themes;count={len(listed.items)}",
        trace_id=trace_id,
    )
    return ThemeExportResponse(exported_at=datetime.now(UTC), themes=listed.items)


# ---------------- 意图词表 ----------------


def _validate_intent_term(raw: str, cfg: VocabAdminConfig) -> str:
    term = raw.strip()
    if not term:
        raise VocabInputError("词条不能为空")
    if len(term) > cfg.intent_term_max_chars:
        raise VocabInputError(f"词条不能超过 {cfg.intent_term_max_chars} 个字符")
    if _has_control(term):
        raise VocabInputError("词条不能包含控制字符")
    return term


def _validate_weight(weight: float, cfg: VocabAdminConfig) -> Decimal:
    if (
        not math.isfinite(weight)
        or weight < cfg.intent_weight_min
        or weight > cfg.intent_weight_max
    ):
        raise VocabInputError(f"权重需在 {cfg.intent_weight_min}–{cfg.intent_weight_max} 之间")
    return Decimal(str(round(float(weight), 2)))


async def _category_name(session: AsyncSession, category_id: int | None) -> str | None:
    if category_id is None:
        return None
    name = (
        await session.execute(select(Category.name).where(Category.id == category_id))
    ).scalar_one_or_none()
    return str(name) if name is not None else None


async def _intent_item(session: AsyncSession, row: IntentTerm) -> IntentTermItem:
    return IntentTermItem(
        id=int(row.id),
        term=row.term,
        term_type=row.term_type,  # type: ignore[arg-type]
        category_id=int(row.category_id) if row.category_id is not None else None,
        category_name=await _category_name(
            session, int(row.category_id) if row.category_id is not None else None
        ),
        weight=float(row.weight),
        is_active=bool(row.is_active),
        updated_at=row.updated_at,
    )


async def list_intent_terms_admin(
    session: AsyncSession, *, term_type: str | None = None
) -> IntentTermListResponse:
    """意图词表列表（含品类名称）。"""
    stmt = select(IntentTerm).order_by(IntentTerm.term_type.asc(), IntentTerm.id.asc())
    if term_type is not None:
        if term_type not in ("evaluative", "category"):
            raise VocabInputError("term_type 不合法")
        stmt = stmt.where(IntentTerm.term_type == term_type)
    rows = list((await session.execute(stmt)).scalars().all())
    category_rows = (
        await session.execute(
            select(Category.id, Category.code, Category.name)
            .where(Category.is_active.is_(True))
            .order_by(Category.id.asc())
        )
    ).all()
    return IntentTermListResponse(
        items=[await _intent_item(session, row) for row in rows],
        categories=[
            CategoryOption(id=int(row[0]), code=str(row[1]), name=str(row[2]))
            for row in category_rows
        ],
    )


async def create_intent_term(
    session: AsyncSession,
    payload: IntentTermCreateRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> IntentTermItem:
    """新建意图词；保存后清空本进程参考缓存并广播刷新其他 API 进程。"""
    cfg = config or get_vocab_admin_config()
    term = _validate_intent_term(payload.term, cfg)
    weight = _validate_weight(payload.weight, cfg)
    if payload.term_type == "evaluative":
        if payload.category_id is not None:
            raise VocabInputError("评价词不需要 category_id")
    else:
        if payload.category_id is None:
            raise VocabInputError("品类别名必须指定 category_id")
        if await _category_name(session, payload.category_id) is None:
            raise VocabInputError("品类不存在")
    exists = (
        await session.execute(
            select(IntentTerm.id).where(
                IntentTerm.term_type == payload.term_type, IntentTerm.term == term
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise VocabConflictError("同类型下词条已存在")
    now = datetime.now(UTC)
    row = IntentTerm(
        term=term,
        term_type=payload.term_type,
        category_id=payload.category_id,
        weight=weight,
        is_active=payload.is_active,
        updated_at=now,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        _raise_integrity_error(exc, "同类型下词条已存在")
    except Exception:
        await session.rollback()
        raise
    _audit(
        "intent_term_created",
        operator_id=operator_id,
        method="POST",
        path="/api/admin/intent-terms",
        reason=f"term_id={int(row.id)};type={row.term_type}",
        trace_id=trace_id,
    )
    public_search_service.invalidate_reference_cache()
    await publish_reference_invalidation()
    return await _intent_item(session, row)


async def update_intent_term(
    session: AsyncSession,
    term_id: int,
    payload: IntentTermUpdateRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> IntentTermItem:
    """编辑意图词（词条/品类/权重/启停）；保存后刷新搜索参考缓存。"""
    cfg = config or get_vocab_admin_config()
    row = await session.get(IntentTerm, term_id)
    if row is None:
        raise VocabNotFoundError("意图词不存在")
    provided = set(payload.model_fields_set)
    known = {"term", "category_id", "weight", "is_active"}
    provided &= known
    if not provided:
        raise VocabInputError("至少提供一个可修改字段")
    for field in ("term", "weight", "is_active"):
        if field in provided and getattr(payload, field) is None:
            raise VocabInputError(f"{field} 不能为 null")
    changes: list[str] = []
    try:
        if "term" in provided and payload.term is not None:
            new_term = _validate_intent_term(payload.term, cfg)
            duplicate = (
                await session.execute(
                    select(IntentTerm.id).where(
                        IntentTerm.term_type == row.term_type,
                        IntentTerm.term == new_term,
                        IntentTerm.id != term_id,
                    )
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                raise VocabConflictError("同类型下词条已存在")
            if new_term != row.term:
                row.term = new_term
                changes.append("term")
        if "category_id" in provided:
            if row.term_type == "evaluative":
                if payload.category_id is not None:
                    raise VocabInputError("评价词不需要 category_id")
            else:
                if payload.category_id is None:
                    raise VocabInputError("品类别名必须指定 category_id")
                if await _category_name(session, payload.category_id) is None:
                    raise VocabInputError("品类不存在")
                if payload.category_id != row.category_id:
                    row.category_id = payload.category_id
                    changes.append("category_id")
        if "weight" in provided and payload.weight is not None:
            new_weight = _validate_weight(payload.weight, cfg)
            if new_weight != row.weight:
                row.weight = new_weight
                changes.append("weight")
        if "is_active" in provided and payload.is_active is not None:
            new_active = bool(payload.is_active)
            if new_active != row.is_active:
                row.is_active = new_active
                changes.append("is_active")
        if not changes:
            raise VocabInputError("没有实际变更")
        row.updated_at = datetime.now(UTC)
        await session.commit()
    except VocabAdminError:
        await session.rollback()
        raise
    except IntegrityError as exc:
        await session.rollback()
        _raise_integrity_error(exc, "同类型下词条已存在")
    except Exception:
        await session.rollback()
        raise
    _audit(
        "intent_term_updated",
        operator_id=operator_id,
        method="PATCH",
        path=f"/api/admin/intent-terms/{term_id}",
        reason=f"term_id={term_id};type={row.term_type};fields={','.join(changes)}",
        trace_id=trace_id,
    )
    public_search_service.invalidate_reference_cache()
    await publish_reference_invalidation()
    return await _intent_item(session, row)


def _intent_distribution(items: list[str]) -> IntentDryrunSide:
    keys = ("product", "verify_hypothesis", "explore", "fallback")
    counts = {key: 0 for key in keys}
    for value in items:
        counts[value] = counts.get(value, 0) + 1
    return IntentDryrunSide(by_intent=counts)


def _build_intent_terms(
    rows: list[Any],
    *,
    categories: dict[int, str],
    include_inactive: bool = False,
) -> tuple[list[EvaluativeTerm], dict[int, list[str]]]:
    evaluative: list[EvaluativeTerm] = []
    aliases: dict[int, list[str]] = {}
    for item in rows:
        if not include_inactive and not item.is_active:
            continue
        if item.term_type == "evaluative":
            evaluative.append(EvaluativeTerm(term=item.term, weight=float(item.weight)))
        elif item.term_type == "category" and item.category_id in categories:
            aliases.setdefault(int(item.category_id), []).append(item.term)
    return evaluative, aliases


def _compute_intent_dryrun(
    queries: list[Any],
    product_keys: list[ProductKey],
    before_categories: list[CategoryCandidate],
    after_categories: list[CategoryCandidate],
    before_eval: list[EvaluativeTerm],
    after_eval: list[EvaluativeTerm],
    theme_keywords: list[ThemeKeyword],
    search_cfg: Any,
    sample_limit: int,
) -> IntentTermDryrunResponse:
    """同步纯计算意图试跑对比（在线程中执行，不触碰数据库/会话）。"""
    before_list: list[str] = []
    after_list: list[str] = []
    samples: list[IntentDryrunSample] = []
    changed_count = 0
    for query in queries:
        text = str(query)
        before_eval_result = evaluate_intent(
            text,
            products=product_keys,
            categories=before_categories,
            evaluative_terms=before_eval,
            themes=theme_keywords,
            config=search_cfg,
        )
        after_eval_result = evaluate_intent(
            text,
            products=product_keys,
            categories=after_categories,
            evaluative_terms=after_eval,
            themes=theme_keywords,
            config=search_cfg,
        )
        before_label = (
            "fallback" if before_eval_result.source == "fallback" else before_eval_result.intent
        )
        after_label = (
            "fallback" if after_eval_result.source == "fallback" else after_eval_result.intent
        )
        before_list.append(before_label)
        after_list.append(after_label)
        if before_label != after_label:
            changed_count += 1
            if len(samples) < sample_limit:
                samples.append(
                    IntentDryrunSample(
                        query=text[:100],
                        before_intent=before_label,
                        after_intent=after_label,
                    )
                )
    return IntentTermDryrunResponse(
        sample_size=len(queries),
        before=_intent_distribution(before_list),
        after=_intent_distribution(after_list),
        changed_count=changed_count,
        samples=samples,
    )


async def dryrun_intent_terms(
    session: AsyncSession,
    payload: IntentTermDryrunRequest,
    *,
    operator_id: int,
    trace_id: str | None = None,
    config: VocabAdminConfig | None = None,
) -> IntentTermDryrunResponse:
    """试跑意图词草稿：最近 N 条搜索词上对比意图分布，严格只读。"""
    cfg = config or get_vocab_admin_config()
    if len(payload.terms) > cfg.dryrun_intent_terms_max:
        raise VocabInputError(f"草稿意图词最多 {cfg.dryrun_intent_terms_max} 条")
    category_rows = await search_repo.list_categories(session)
    categories = {row.id: row.name for row in category_rows}
    product_rows = await search_repo.list_products_for_matching(session)
    theme_rows = await search_repo.list_themes_for_matching(session)
    product_keys = [
        ProductKey(
            product_id=row.id,
            keys=tuple(
                key
                for key in [
                    row.name,
                    *([row.name_en] if row.name_en else []),
                    *(row.aliases or []),
                ]
                if key
            ),
            is_active=row.is_active,
            display_name=row.name,
        )
        for row in product_rows
    ]
    theme_keywords = [
        ThemeKeyword(
            theme_id=row.id,
            keywords=tuple(str(k) for k in (row.keywords or []) if str(k).strip()),
            priority=row.priority,
            code=row.code,
            display_name=row.name,
        )
        for row in theme_rows
    ]

    current_rows = list(
        (await session.execute(select(IntentTerm).where(IntentTerm.is_active.is_(True))))
        .scalars()
        .all()
    )
    before_eval, before_aliases = _build_intent_terms(current_rows, categories=categories)

    # 草稿词表校验（不写库）
    draft_terms: list[IntentTermDraft] = []
    seen: set[tuple[str, str]] = set()
    for draft in payload.terms:
        term = _validate_intent_term(draft.term, cfg)
        weight = _validate_weight(draft.weight, cfg)
        if draft.term_type == "evaluative":
            if draft.category_id is not None:
                raise VocabInputError("评价词不需要 category_id")
        else:
            if draft.category_id is None or draft.category_id not in categories:
                raise VocabInputError("品类别名必须指定存在的 category_id")
        key = (draft.term_type, term)
        if key in seen:
            raise VocabInputError(f"草稿词条重复：{term}")
        seen.add(key)
        draft_terms.append(
            IntentTermDraft(
                term=term,
                term_type=draft.term_type,
                category_id=draft.category_id,
                weight=float(weight),
                is_active=draft.is_active,
            )
        )
    after_eval, after_aliases = _build_intent_terms(draft_terms, categories=categories)

    def _categories(aliases: dict[int, list[str]]) -> list[CategoryCandidate]:
        return [
            CategoryCandidate(
                category_id=row.id,
                names=tuple([row.name, *aliases.get(row.id, [])]),
                code=row.code,
                display_name=row.name,
            )
            for row in category_rows
        ]

    before_categories = _categories(before_aliases)
    after_categories = _categories(after_aliases)
    search_cfg = get_search_config()
    queries = list(
        (
            await session.execute(
                select(SearchLog.query)
                .order_by(SearchLog.created_at.desc(), SearchLog.id.desc())
                .limit(cfg.dryrun_query_limit)
            )
        )
        .scalars()
        .all()
    )
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                _compute_intent_dryrun,
                queries,
                product_keys,
                before_categories,
                after_categories,
                before_eval,
                after_eval,
                theme_keywords,
                search_cfg,
                cfg.dryrun_sample_limit,
            ),
            timeout=cfg.dryrun_timeout_seconds,
        )
    except TimeoutError as exc:
        await session.rollback()
        raise VocabAdminError(
            "试跑计算超时，请减少规则数量后重试", status_code=504, code="timeout"
        ) from exc
    await session.rollback()
    _audit(
        "intent_term_dryrun",
        operator_id=operator_id,
        method="POST",
        path="/api/admin/intent-terms/dryrun",
        reason=f"sample_size={len(queries)};draft_terms={len(payload.terms)}",
        trace_id=trace_id,
    )
    return result


async def export_intent_terms(
    session: AsyncSession,
    *,
    operator_id: int,
    trace_id: str | None = None,
) -> IntentTermExportResponse:
    """导出当前 DB 意图词表。"""
    listed = await list_intent_terms_admin(session)
    _audit(
        "vocab_exported",
        operator_id=operator_id,
        method="GET",
        path="/api/admin/intent-terms/export",
        reason=f"kind=intent_terms;count={len(listed.items)}",
        trace_id=trace_id,
    )
    return IntentTermExportResponse(exported_at=datetime.now(UTC), terms=listed.items)
