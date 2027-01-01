"""DR-046 每日流水线：父任务、八步编排、失败停止与父 JSON 续跑。"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.appstore import AppStoreReviewSource
from app.collector.config import get_collector_config
from app.collector.demand_sources import build_demand_sources
from app.collector.suggest import BaiduSuggestSource
from app.config import get_settings
from app.daily_config import DailyConfig, get_daily_config
from app.demand_probe_config import get_demand_probe_config
from app.embedding import create_embedding_client
from app.models.tasks import TaskRun
from app.services import clusters as clusters_service
from app.services import collection as collection_service
from app.services import demand_probe as demand_probe_service
from app.services import evidence as evidence_service
from app.services import metrics as metrics_service
from app.services import product_refresh as product_refresh_service
from app.services import suggest as suggest_service
from app.services import themes as themes_service
from app.services import update_log as update_log_service
from app.services import watch_keywords as watch_service
from app.watch_config import get_watch_config

logger = logging.getLogger("demand_radar.daily_pipeline")

DAILY_TASK_NAME = "daily_collect"
DAILY_SOURCE_SCHEDULER = "scheduler"
COMPLETED_STEP_STATUSES = frozenset({"success", "partial", "degraded"})
SEVERITY = {"success": 0, "partial": 1, "degraded": 2, "failed": 3}
#: 当前执行批次 token；写入子 task_run.trace_id，供超时清理精确识别本批任务。
_BATCH_TOKEN: ContextVar[str | None] = ContextVar("daily_batch_token", default=None)
#: 每个步骤可能留下的子 task_run 名称；超时清理只动这些名字，避免误伤并发任务。
STEP_CHILD_TASKS: dict[str, tuple[str, ...]] = {
    "refresh_products": ("refresh_products",),
    "collect_reviews": ("collect_appstore_reviews",),
    "collect_suggest": (
        "collect_suggest_terms",
        "collect_demand_probe",
        "collect_watch_keywords",
    ),
    "normalize_and_dedup": ("normalize_evidence",),
    "embed_pending": ("embed_pending",),
    "classify_themes": ("classify_themes",),
    "cluster_and_metrics": ("cluster_generate", "metrics_snapshot"),
    "write_daily_log": ("write_daily_log",),
}


@dataclass(slots=True)
class DailyContext:
    """一次每日流水线使用的外部依赖（可注入 fake 测试）。"""

    review_source: Any
    suggest_source: Any
    http_client: Any
    suggest_client: Any
    embedder: Any
    demand_sources: list[Any]
    watch_sources: list[Any]


@dataclass(slots=True)
class DailyRunSummary:
    """一次每日流水线的结果。

    `skipped` 表示父任务已完成/正被其它执行器持有，本次未执行步骤；
    `incomplete` 表示只跑了部分步骤，父任务保持 running 供后续续跑；
    `lease_lost` 表示执行期间发现租约已被其它执行器接管，本次停止写入父任务。
    """

    parent_id: int
    business_date: date
    status: str
    steps: list[dict[str, Any]]
    skipped: bool = False
    incomplete: bool = False
    lease_lost: bool = False


@dataclass(slots=True)
class DailyClaim:
    """一次父任务领取凭据（owner 作为 fencing token 校验所有权）。"""

    parent_id: int
    owner: str


def build_daily_context() -> DailyContext:
    """构造真实依赖：App Store 源、百度联想源、两个独立 httpx 与 bge-m3 客户端。

    评论与联想词是不同外部依赖，超时/重试口径不同（3.5），因此各持一个
    AsyncClient，避免联想接口的 5s 超时被评论源的 10s 超时覆盖。
    """
    cfg = get_collector_config()
    if cfg.suggest is None:
        raise RuntimeError("config/collector.yaml 缺少 suggest 段")
    demand_cfg = get_demand_probe_config()
    watch_cfg = get_watch_config()
    return DailyContext(
        review_source=AppStoreReviewSource(cfg.appstore, tz_name=get_settings().tz),
        suggest_source=BaiduSuggestSource(cfg.suggest),
        http_client=httpx.AsyncClient(timeout=cfg.appstore.request_timeout_seconds),
        suggest_client=httpx.AsyncClient(timeout=cfg.suggest.timeout_seconds),
        embedder=create_embedding_client(),
        demand_sources=build_demand_sources(demand_cfg) if demand_cfg.enabled else [],
        watch_sources=watch_service.build_watch_sources(watch_cfg) if watch_cfg.enabled else [],
    )


async def close_daily_context(context: DailyContext) -> None:
    """关闭流水线持有的 HTTP/嵌入客户端。"""
    for label, closer in (
        ("review http", context.http_client),
        ("suggest http", context.suggest_client),
        ("embedder", context.embedder),
    ):
        try:
            await closer.aclose()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不阻断
            logger.warning("close daily %s error=%s", label, type(exc).__name__)


def _payload(run: TaskRun) -> dict[str, Any]:
    """读取父任务 error_message 中的 JSON；非法/空值安全降级为仅含 steps。"""
    if not run.error_message:
        return {"steps": []}
    try:
        parsed = json.loads(run.error_message)
    except (ValueError, TypeError):
        return {"steps": []}
    return parsed if isinstance(parsed, dict) else {"steps": []}


def _step_status(value: Any, default: str = "success") -> str:
    """把步骤结果对象的 status 归一化为已知状态，未知值回退 default。"""
    status = getattr(value, "status", default)
    return str(status) if status in SEVERITY else default


def _task_ids(values: list[Any]) -> list[int]:
    """收集步骤结果里的子 task_run id，去重并过滤非法值。"""
    ids: list[int] = []
    for value in values:
        task_run_id = getattr(value, "task_run_id", None)
        if isinstance(task_run_id, int) and task_run_id > 0 and task_run_id not in ids:
            ids.append(task_run_id)
    return ids


def _detail(value: Any) -> Any:
    """把 dataclass 结果转为可入父 JSON 的字典；剔除评论原文相关字段。"""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        detail = dataclasses.asdict(value)
        for key in ("raw_ids", "error_summary"):
            detail.pop(key, None)
        return detail
    if isinstance(value, dict | list):
        return value
    return None


async def get_daily_job(session: AsyncSession, business_date: date) -> TaskRun | None:
    """按父任务 JSON 的 business_date 查（支持 --date 历史业务日，不依赖 started_at）。"""
    rows = (
        (
            await session.execute(
                select(TaskRun)
                .where(TaskRun.task_name == DAILY_TASK_NAME)
                .order_by(TaskRun.id.desc())
                .limit(1000)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    target = business_date.isoformat()
    for run in rows:
        if _payload(run).get("business_date") == target:
            return run
    return None


async def ensure_daily_job(
    session: AsyncSession,
    business_date: date,
    *,
    source: str = DAILY_SOURCE_SCHEDULER,
    trigger: str = "scheduler",
) -> tuple[TaskRun, bool]:
    """确保业务日有父任务；存在则复用（幂等），不存在则创建 running。

    用 PostgreSQL 事务级 advisory lock 串行化“查后插”，避免 CLI 与 scheduler
    并发时同一天各建一条父任务（TD-091 的创建竞态由此关闭；多副本仍靠锁）。
    """
    lock_key = f"{DAILY_TASK_NAME}:{business_date.isoformat()}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(lock_key))))
    existing = await get_daily_job(session, business_date)
    if existing is not None:
        await session.commit()
        return existing, False
    payload = {"business_date": business_date.isoformat(), "trigger": trigger, "steps": []}
    run = TaskRun(
        task_name=DAILY_TASK_NAME,
        source=source,
        status="running",
        error_message=json.dumps(payload, ensure_ascii=False),
    )
    session.add(run)
    await session.commit()
    return run, True


async def claim_daily_job(
    session: AsyncSession,
    *,
    lease_seconds: int = 21600,
    owner: str = "worker",
    parent_id: int | None = None,
) -> DailyClaim | None:
    """领取 running 父任务（行锁 + SKIP LOCKED + 租约）。

    参数:
        session: 数据库会话。
        lease_seconds: 领取租约；租约内其它执行器跳过该父任务。
        owner: 领取者类别（worker / cli），与唯一 token 一起写入父 JSON。
        parent_id: 只尝试领取指定父任务（CLI 手动触发用）；缺省扫描全部。
    返回:
        领取凭据；无任务或均被其它执行器持有返回 None。
    """
    now = datetime.now(UTC)
    stmt = select(TaskRun).where(TaskRun.task_name == DAILY_TASK_NAME, TaskRun.status == "running")
    if parent_id is not None:
        stmt = stmt.where(TaskRun.id == parent_id)
    rows = (
        (
            await session.execute(
                stmt.order_by(TaskRun.id.asc())
                .with_for_update(skip_locked=True)
                .limit(20)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    for run in rows:
        payload = _payload(run)
        claimed_raw = payload.get("claimed_at")
        if isinstance(claimed_raw, str):
            try:
                claimed_at = datetime.fromisoformat(claimed_raw)
            except ValueError:
                claimed_at = None
            if claimed_at is not None and (now - claimed_at).total_seconds() < lease_seconds:
                continue
        token = f"{owner}:{uuid4().hex}"
        payload["claimed_at"] = now.isoformat()
        payload["claim_owner"] = token
        run.error_message = json.dumps(payload, ensure_ascii=False, default=str)
        await session.commit()
        return DailyClaim(parent_id=int(run.id), owner=token)
    await session.rollback()
    return None


async def _save_payload(
    session: AsyncSession,
    parent_id: int,
    payload: dict[str, Any],
    *,
    owner: str | None = None,
) -> bool:
    """丢弃步骤事务的未提交状态后再写父任务 JSON。

    约定：每个步骤自己负责提交业务数据；步骤中途失败时当前事务可能有脏状态，
    因此这里先 rollback，再用独立 get 写父任务，避免把半成品一起提交。

    传入 owner 时同时续租并校验所有权；发现租约已被接管则返回 False，不覆盖
    新执行器的状态（fencing）。
    """
    await session.rollback()
    run = await session.get(TaskRun, parent_id, with_for_update=True)
    if run is None:
        return False
    if owner is not None:
        current = _payload(run).get("claim_owner")
        if current != owner:
            logger.warning("daily claim lost parent=%s owner=%s", parent_id, owner)
            await session.rollback()
            return False
        payload["claimed_at"] = datetime.now(UTC).isoformat()
        payload["claim_owner"] = owner
    run.error_message = json.dumps(payload, ensure_ascii=False, default=str)
    await session.commit()
    return True


async def _fail_child_runs(
    session: AsyncSession,
    *,
    after_id: int,
    step_name: str,
    reason: str,
    task_names: tuple[str, ...],
    batch_token: str | None,
) -> None:
    """把步骤超时/中断后遗留的 running 子任务标 failed，避免监控永久 running。

    只处理该步骤已知的子任务名与 env='live'，不误伤并发的手工补跑（env=backfill）
    或其它任务。
    """
    if not task_names:
        return
    await session.rollback()
    rows = (
        (
            await session.execute(
                select(TaskRun).where(
                    TaskRun.id > after_id,
                    TaskRun.status == "running",
                    TaskRun.task_name.in_(task_names),
                    TaskRun.env == "live",
                    TaskRun.trace_id == batch_token,
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return
    finished = datetime.now(UTC)
    for child in rows:
        child.status = "failed"
        child.finished_at = finished
        child.error_message = f"{step_name}: {reason}"[:2000]
    await session.commit()


async def _cleanup_child_runs(
    session: AsyncSession,
    after_id: int,
    step_name: str,
    reason: str,
    batch_token: str | None,
) -> None:
    """清理失败步骤遗留子任务；清理失败只告警，不掩盖原始步骤错误。"""
    try:
        await _fail_child_runs(
            session,
            after_id=after_id,
            step_name=step_name,
            reason=reason,
            task_names=STEP_CHILD_TASKS.get(step_name, ()),
            batch_token=batch_token,
        )
    except Exception as exc:  # noqa: BLE001 - 清理失败不影响父任务失败留痕
        logger.warning("cleanup child runs failed step=%s err=%s", step_name, type(exc).__name__)


async def _run_step(
    session: AsyncSession,
    name: str,
    business_date: date,
    context: DailyContext,
    config: DailyConfig,
) -> dict[str, Any]:
    """执行单个步骤，返回统一结构（status/task_run_ids/detail）。"""
    result: Any
    if name == "refresh_products":
        result = await product_refresh_service.refresh_products(
            session,
            client=context.http_client,
            batch_size=config.product_refresh_batch_size,
            trace_id=_BATCH_TOKEN.get(),
        )
        return {
            "status": _step_status(result),
            "task_run_ids": _task_ids([result]),
            "detail": _detail(result),
        }
    if name == "collect_reviews":
        result = await collection_service.collect_appstore_reviews(
            session,
            context.review_source,
            client=context.http_client,
            today=business_date,
            trace_id=_BATCH_TOKEN.get(),
        )
        return {
            "status": _step_status(result),
            "task_run_ids": _task_ids([result]),
            "detail": _detail(result),
        }
    if name == "collect_suggest":
        suggest_cfg = get_collector_config().suggest
        if suggest_cfg is None:
            raise RuntimeError("suggest 配置缺失")
        result = await suggest_service.collect_suggest_terms(
            session,
            context.suggest_source,
            client=context.suggest_client,
            fetched_date=business_date,
            max_seeds=suggest_cfg.max_seeds,
            request_interval_seconds=suggest_cfg.request_interval_seconds,
            max_consecutive_failures=suggest_cfg.max_consecutive_failures,
            trace_id=_BATCH_TOKEN.get(),
        )
        parts: list[Any] = [result]
        status = _step_status(result)
        demand_detail: Any = None
        if context.demand_sources and get_demand_probe_config().enabled:
            demand = await demand_probe_service.collect_demand_probe(
                session,
                context.demand_sources,
                client=context.suggest_client,
                fetched_date=business_date,
                trace_id=_BATCH_TOKEN.get(),
            )
            parts.append(demand)
            demand_detail = _detail(demand)
            status = max((status, _step_status(demand)), key=lambda value: SEVERITY.get(value, 3))
        watch_detail: Any = None
        if context.watch_sources and get_watch_config().enabled:
            try:
                watch = await watch_service.collect_watch_keywords(
                    session,
                    context.watch_sources,
                    client=context.suggest_client,
                    fetched_date=business_date,
                    trace_id=_BATCH_TOKEN.get(),
                )
                watch_detail = _detail(watch)
                if watch.task_run_id is not None:
                    parts.append(watch)
            except Exception as exc:  # noqa: BLE001 - 监控子任务失败不阻断核心日批
                logger.warning("watch keyword step degraded err=%s", type(exc).__name__)
                watch_detail = {"status": "failed", "error": type(exc).__name__}
        return {
            "status": status,
            "task_run_ids": _task_ids(parts),
            "detail": {
                "theme": _detail(result),
                "demand": demand_detail,
                "watch": watch_detail,
            },
        }
    if name == "normalize_and_dedup":
        result = await evidence_service.normalize_pending(
            session, tz_name=get_settings().tz, trace_id=_BATCH_TOKEN.get()
        )
        return {
            "status": _step_status(result),
            "task_run_ids": _task_ids([result]),
            "detail": _detail(result),
        }
    if name == "embed_pending":
        result = await evidence_service.embed_pending(
            session, context.embedder, trace_id=_BATCH_TOKEN.get()
        )
        return {
            "status": _step_status(result),
            "task_run_ids": _task_ids([result]),
            "detail": _detail(result),
        }
    if name == "classify_themes":
        result = await themes_service.classify_pending(session, trace_id=_BATCH_TOKEN.get())
        return {
            "status": _step_status(result),
            "task_run_ids": _task_ids([result]),
            "detail": _detail(result),
        }
    if name == "cluster_and_metrics":
        generated = await clusters_service.generate_clusters(session, trace_id=_BATCH_TOKEN.get())
        metrics = await metrics_service.compute_metrics(session, trace_id=_BATCH_TOKEN.get())
        status = max(
            (_step_status(generated), _step_status(metrics)),
            key=lambda value: SEVERITY.get(value, 3),
        )
        return {
            "status": status,
            "task_run_ids": _task_ids([generated, metrics]),
            "detail": {"generate": _detail(generated), "metrics": _detail(metrics)},
        }
    if name == "write_daily_log":
        run = TaskRun(
            task_name="write_daily_log",
            source="daily_pipeline",
            trace_id=_BATCH_TOKEN.get(),
            status="running",
        )
        session.add(run)
        await session.flush()
        run_id = int(run.id)
        await session.commit()
        try:
            item = await update_log_service.write_daily_update_log(
                session, business_date, invalidate=True
            )
        except Exception as exc:
            # DB 异常后当前事务可能已失效，先回滚再重新加载子任务写失败。
            await session.rollback()
            failed_run = await session.get(TaskRun, run_id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.finished_at = datetime.now(UTC)
                failed_run.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
                await session.commit()
            raise
        run.status = "success"
        run.finished_at = datetime.now(UTC)
        run.error_message = json.dumps(
            item.model_dump(mode="json"), ensure_ascii=False, default=str
        )
        await session.commit()
        return {
            "status": "success",
            "task_run_ids": [run_id],
            "detail": item.model_dump(mode="json"),
        }
    raise ValueError(f"未知每日步骤: {name}")


def _merged_steps(previous: list[dict[str, Any]], new_step: dict[str, Any]) -> list[dict[str, Any]]:
    """按既有顺序替换同名步骤，保留其它已完成步骤。"""
    by_name = {str(step.get("name")): step for step in previous if isinstance(step, dict)}
    name = str(new_step["name"])
    existed = name in by_name
    by_name[name] = new_step
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for step in previous:
        key = str(step.get("name"))
        if key in by_name and key not in seen:
            ordered.append(by_name[key])
            seen.add(key)
    if not existed:
        ordered.append(new_step)
    return ordered


def _final_status(steps: list[dict[str, Any]]) -> str:
    """按 failed > partial/degraded > success 汇总父任务最终状态。"""
    statuses = [str(step.get("status")) for step in steps]
    if "failed" in statuses:
        return "failed"
    if any(status in ("partial", "degraded") for status in statuses):
        return "partial"
    return "success"


async def execute_daily_pipeline(
    session: AsyncSession,
    parent_id: int,
    *,
    context: DailyContext | None = None,
    config: DailyConfig | None = None,
    only_steps: list[str] | None = None,
    claim: DailyClaim | None = None,
) -> DailyRunSummary:
    """执行/续跑一条父任务；已成功/部分成功的步骤跳过。

    传入 claim 时会校验 owner 并在每步结束时续租；发现租约被接管立即停止，
    不再覆盖新执行器的父任务状态。
    """
    cfg = config or get_daily_config()
    run = await session.get(TaskRun, parent_id)
    if run is None:
        raise ValueError(f"daily_collect 父任务不存在: {parent_id}")
    payload = _payload(run)
    business_raw = payload.get("business_date")
    if not isinstance(business_raw, str):
        raise ValueError("daily_collect 父任务缺少 business_date")
    if claim is not None:
        if claim.parent_id != parent_id:
            raise ValueError("daily claim 与父任务不匹配")
        if payload.get("claim_owner") != claim.owner:
            raise ValueError("daily claim 已失效")
    owner = claim.owner if claim is not None else None
    business_date = date.fromisoformat(business_raw)
    steps = [step for step in payload.get("steps", []) if isinstance(step, dict)]
    own_context = context is None
    active_context = context or build_daily_context()
    selected_steps = list(only_steps) if only_steps else list(cfg.steps)
    deadline = datetime.now(UTC) + timedelta(minutes=cfg.max_daily_runtime_minutes)
    batch_token = claim.owner if claim is not None else f"daily:{parent_id}:{uuid4().hex}"
    token_handle = _BATCH_TOKEN.set(batch_token)
    try:
        for name in selected_steps:
            existing = next((step for step in steps if step.get("name") == name), None)
            if existing is not None and existing.get("status") in COMPLETED_STEP_STATUSES:
                continue
            remaining = (deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                step = {
                    "name": name,
                    "status": "failed",
                    "duration_ms": 0,
                    "task_run_ids": [],
                    "error": "daily_runtime_exceeded",
                }
                steps = _merged_steps(steps, step)
                payload["steps"] = steps
                if not await _save_payload(session, parent_id, payload, owner=owner):
                    return DailyRunSummary(
                        parent_id=parent_id,
                        business_date=business_date,
                        status="running",
                        steps=steps,
                        skipped=True,
                        lease_lost=True,
                    )
                break
            started = time.perf_counter()
            last_task_id = int(await session.scalar(select(func.max(TaskRun.id))) or 0)
            try:
                result = await asyncio.wait_for(
                    _run_step(session, name, business_date, active_context, cfg),
                    # 单步不能越过父任务总预算；剩余不足时按剩余时间截断。
                    timeout=min(float(cfg.step_timeout_seconds), max(0.1, remaining)),
                )
                step = {
                    "name": name,
                    "status": result["status"],
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "task_run_ids": result["task_run_ids"],
                    "detail": result["detail"],
                }
            except TimeoutError:
                step = {
                    "name": name,
                    "status": "failed",
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "task_run_ids": [],
                    "error": "step_timeout",
                }
                await _cleanup_child_runs(session, last_task_id, name, "step_timeout", batch_token)
            except Exception as exc:  # noqa: BLE001 - 单步失败不裸抛，写入父任务
                step = {
                    "name": name,
                    "status": "failed",
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "task_run_ids": [],
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
                await _cleanup_child_runs(
                    session,
                    last_task_id,
                    name,
                    f"interrupted: {type(exc).__name__}",
                    batch_token,
                )
            steps = _merged_steps(steps, step)
            payload["steps"] = steps
            if not await _save_payload(session, parent_id, payload, owner=owner):
                return DailyRunSummary(
                    parent_id=parent_id,
                    business_date=business_date,
                    status="running",
                    steps=steps,
                    skipped=True,
                    lease_lost=True,
                )
            if step["status"] == "failed":
                break
        final = _final_status(steps)
        completed = {
            str(step.get("name"))
            for step in steps
            if step.get("name") in cfg.steps and step.get("status") in COMPLETED_STEP_STATUSES
        }
        all_done = len(completed) == len(cfg.steps)
        incomplete = final != "failed" and not all_done
        saved_status = "running" if incomplete else final
        await session.rollback()
        run = await session.get(TaskRun, parent_id, with_for_update=True)
        if run is not None:
            if owner is not None:
                current = _payload(run).get("claim_owner")
                if current != owner:
                    logger.warning("daily claim lost before finalize parent=%s", parent_id)
                    await session.rollback()
                    return DailyRunSummary(
                        parent_id=parent_id,
                        business_date=business_date,
                        status="running",
                        steps=steps,
                        skipped=True,
                        lease_lost=True,
                    )
            run.status = saved_status
            run.finished_at = None if incomplete else datetime.now(UTC)
            payload["steps"] = steps
            if owner is not None:
                # 执行结束（无论成功/失败/子集）都释放租约；claim=None 的测试直调不触碰租约。
                payload.pop("claimed_at", None)
                payload.pop("claim_owner", None)
            run.error_message = json.dumps(payload, ensure_ascii=False, default=str)
            await session.commit()
        return DailyRunSummary(
            parent_id=parent_id,
            business_date=business_date,
            status=saved_status,
            steps=steps,
            incomplete=incomplete,
        )
    finally:
        _BATCH_TOKEN.reset(token_handle)
        if own_context:
            await close_daily_context(active_context)


async def fail_daily_job(
    session: AsyncSession, parent_id: int, error: str, *, owner: str | None = None
) -> None:
    """worker 兜底失败：保留已有 steps，只追加 fatal_error 并释放租约。

    传入 owner 时只在仍持有租约时写入，避免覆盖已被其它执行器接管的父任务。
    """
    await session.rollback()
    run = await session.get(TaskRun, parent_id, with_for_update=True)
    if run is None:
        return
    payload = _payload(run)
    if owner is not None and payload.get("claim_owner") != owner:
        logger.warning("daily claim lost in failure path parent=%s", parent_id)
        await session.rollback()
        return
    payload["fatal_error"] = error[:500]
    payload.pop("claimed_at", None)
    payload.pop("claim_owner", None)
    run.status = "failed"
    run.finished_at = datetime.now(UTC)
    run.error_message = json.dumps(payload, ensure_ascii=False, default=str)
    await session.commit()


async def run_daily_manual(
    session: AsyncSession,
    business_date: date,
    *,
    context: DailyContext | None = None,
    config: DailyConfig | None = None,
    only_steps: list[str] | None = None,
) -> DailyRunSummary:
    """CLI 人工触发：复用/创建父任务并执行。

    - 已 success/partial：直接返回 skipped；
    - 已 failed：重置为 running 后重跑（人工恢复路径）；
    - 正被 worker/其它 CLI 持有租约：返回 skipped，避免双执行；
    - 只跑 `--steps` 子集：执行完保持 running，后续可续跑剩余步骤。
    """
    run, created = await ensure_daily_job(session, business_date, source="cli", trigger="cli")
    cfg = config or get_daily_config()
    parent_id = int(run.id)
    if not created:
        if run.status in ("success", "partial"):
            return DailyRunSummary(
                parent_id=parent_id,
                business_date=business_date,
                status=str(run.status),
                steps=_payload(run).get("steps", []),
                skipped=True,
            )
        if run.status == "failed":
            reset_payload = _payload(run)
            reset_payload.pop("fatal_error", None)
            # failed 父任务不存在活跃执行者；清掉旧租约，人工恢复不必等 6 小时。
            reset_payload.pop("claimed_at", None)
            reset_payload.pop("claim_owner", None)
            # CAS：两个 CLI 同时重跑时只有一个能把 failed 改成 running，另一个跳过。
            result = await session.execute(
                update(TaskRun)
                .where(
                    TaskRun.id == parent_id,
                    TaskRun.status == "failed",
                    TaskRun.error_message == run.error_message,
                )
                .values(
                    status="running",
                    finished_at=None,
                    error_message=json.dumps(reset_payload, ensure_ascii=False, default=str),
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            if result.rowcount != 1:
                fresh = await session.get(TaskRun, parent_id, populate_existing=True)
                return DailyRunSummary(
                    parent_id=parent_id,
                    business_date=business_date,
                    status=str(fresh.status) if fresh is not None else "running",
                    steps=_payload(fresh).get("steps", []) if fresh is not None else [],
                    skipped=True,
                )
            # CAS 用了 synchronize_session=False，刷新内存对象避免旧 fatal_error 被 claim 写回。
            await session.refresh(run)
    claim = await claim_daily_job(
        session,
        owner="cli",
        parent_id=parent_id,
        lease_seconds=cfg.claim_lease_seconds,
    )
    if claim is None:
        fresh = await session.get(TaskRun, parent_id, populate_existing=True)
        return DailyRunSummary(
            parent_id=parent_id,
            business_date=business_date,
            status=str(fresh.status) if fresh is not None else "running",
            steps=_payload(fresh).get("steps", []) if fresh is not None else [],
            skipped=True,
        )
    return await execute_daily_pipeline(
        session, parent_id, context=context, config=cfg, only_steps=only_steps, claim=claim
    )


async def load_daily_status(session: AsyncSession, business_date: date) -> dict[str, Any] | None:
    """只读查询每日父任务状态（CLI status）。"""
    run = await get_daily_job(session, business_date)
    if run is None:
        return None
    payload = _payload(run)
    steps = [step for step in payload.get("steps", []) if isinstance(step, dict)]
    completed = {
        str(step.get("name")) for step in steps if step.get("status") in COMPLETED_STEP_STATUSES
    }
    return {
        "parent_id": int(run.id),
        "business_date": business_date.isoformat(),
        "status": run.status,
        "incomplete": run.status == "running" and len(completed) < len(get_daily_config().steps),
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "claimed_at": payload.get("claimed_at"),
        "claim_owner": payload.get("claim_owner"),
        "steps": steps,
    }
