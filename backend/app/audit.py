"""只追加审计日志（JSON Lines）。

用途：登录成功/失败/锁定、刷新、登出、注册、`/api/admin` 越权拦截等安全相关事件。
约束：
- 只追加，不修改/删除；一行一个 JSON 对象；
- 不含邮箱明文、密码、令牌、Cookie、原始 IP 等敏感信息（用户只记 user_id）；
- 写入失败只记 warning，不阻断业务请求；
- 路径由 `config/auth.yaml` 的 `audit_log_path` 提供，相对路径解析到 `runtime_root()`
  （测试可用 `APP_RUNTIME_DIR`）。
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auth_config import AuthConfig, get_auth_config
from app.paths import resolve_runtime_path

logger = logging.getLogger("demand_radar.audit")
_AUDIT_WRITE_LOCK = threading.Lock()


def audit_log_path(config: AuthConfig | None = None) -> Path:
    """返回当前生效的审计日志文件路径。"""
    cfg = config or get_auth_config()
    return resolve_runtime_path(cfg.audit_log_path)


def account_deletion_log_path(config: AuthConfig | None = None) -> Path:
    """返回当前生效的用户删除记录文件路径（配置 `account_deletion_log_path`）。"""
    cfg = config or get_auth_config()
    return resolve_runtime_path(cfg.account_deletion_log_path)


def write_account_deletion_record(
    *,
    favorites_deleted: int,
    feedback_deleted: int,
    sessions_revoked: int,
    watch_deleted: int,
    config: AuthConfig | None = None,
) -> dict[str, Any]:
    """追加一行用户删除记录（只含时间与条目数，不含 user_id/邮箱/IP/令牌）。

    参数:
        favorites_deleted: 清除的收藏条数。
        feedback_deleted: 清除的反馈条数。
        sessions_revoked: 清除/撤销的会话条数。
        watch_deleted: 清除的监控订阅条数（一期未写业务，正常为 0）。
        config: 可选配置覆盖（测试用）。
    返回:
        写入的记录字典；写入失败只记 warning，不抛异常。
    """
    record: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(),
        "favorites_deleted": int(favorites_deleted),
        "feedback_deleted": int(feedback_deleted),
        "sessions_revoked": int(sessions_revoked),
        "watch_deleted": int(watch_deleted),
    }
    try:
        target = account_deletion_log_path(config)
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _AUDIT_WRITE_LOCK, target.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        logger.warning("account deletion record append failed err=%s", type(exc).__name__)
    return record


def read_account_deletion_records(config: AuthConfig | None = None) -> list[dict[str, Any]]:
    """读取全部用户删除记录（测试与只读核查用；文件不存在返回空列表）。"""
    target = account_deletion_log_path(config)
    if not target.exists():
        return []
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for raw_line in raw_text.splitlines():
        if not raw_line.strip():
            continue
        try:
            item = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def write_audit_event(
    event: str,
    *,
    result: str,
    user_id: int | None = None,
    role: str | None = None,
    method: str | None = None,
    path: str | None = None,
    reason: str | None = None,
    trace_id: str | None = None,
    config: AuthConfig | None = None,
) -> None:
    """追加一条审计事件到 JSONL 文件。

    参数:
        event: 事件名（如 login_success / login_failure / admin_access_denied）。
        result: success / denied / locked 等结果。
        user_id: 相关的用户主键（不记邮箱）。
        role: 用户角色（user / admin）。
        method: HTTP 方法（有请求上下文时）。
        path: 请求路径（不包含查询串/令牌）。
        reason: 机器可读原因（如 invalid_credentials / not_admin）。
        trace_id: 请求级追踪编号。
        config: 可选配置覆盖（测试用）。
    """
    record: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(),
        "event": event,
        "result": result,
        "user_id": user_id,
        "role": role,
        "method": method,
        "path": path,
        "reason": reason,
        "trace_id": trace_id,
    }
    try:
        target = audit_log_path(config)
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _AUDIT_WRITE_LOCK, target.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        logger.warning("audit append failed event=%s err=%s", event, type(exc).__name__)


def read_audit_events(config: AuthConfig | None = None) -> list[dict[str, Any]]:
    """读取全部审计事件（测试与只读核查用；文件不存在返回空列表）。"""
    target = audit_log_path(config)
    if not target.exists():
        return []
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for raw_line in raw_text.splitlines():
        if not raw_line.strip():
            continue
        try:
            item = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events
