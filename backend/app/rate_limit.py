"""匿名写接口的防刷小工具：客户端地址解析与 Redis 窗口计数闸。

设计要点：
- 转发头（x-forwarded-for 等）由请求方自填，默认一律不信任；只有部署在会改写该头的
  可信反向代理之后，才按配置的跳数取其中一跳。
- 窗口计数闸每次请求都确保计数键带过期时间（只在没有时设置，不续期），不会出现永不过期的
  计数器；缓存任何故障都放行。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def resolve_client_address(
    forwarded_for: str | None,
    peer_host: str | None,
    *,
    trusted_proxy_hops: int,
) -> str:
    """解析用于防刷的客户端地址原文（只在内存中参与哈希，不落库）。

    参数:
        forwarded_for: 请求头 x-forwarded-for 的原文；可为空。
        peer_host: 连接对端地址；可为空。
        trusted_proxy_hops: 可信反向代理跳数。0 表示不信任任何转发头。
    返回:
        客户端地址原文；无法得到时返回空串。
    异常:
        ValueError: 可信跳数不是零或正整数。
    """
    if (
        isinstance(trusted_proxy_hops, bool)
        or not isinstance(trusted_proxy_hops, int)
        or trusted_proxy_hops < 0
    ):
        raise ValueError("trusted_proxy_hops 必须是零或正整数")
    if trusted_proxy_hops > 0 and forwarded_for:
        hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
        if len(hops) >= trusted_proxy_hops:
            return hops[-trusted_proxy_hops]
    return peer_host or ""


async def window_allows(
    redis_client: Any,
    *,
    key: str,
    limit: int,
    window_seconds: int,
    gate: str,
) -> bool:
    """Redis 窗口计数闸：本窗口内第 limit 次之后返回 False。

    先 INCR，再用 EXPIRE ... NX 只在键还没有过期时间时补上（需要 Redis 7 及以上）：
    首次计数、上一次设置失败、或进程在两条命令之间中断，都会在下一次请求时自愈，
    不会留下永不过期的计数器；已有过期时间时不续期。
    窗口内第一次被拒时记录一条只含闸门名的告警，同一窗口内不再重复记录（避免被刷时日志刷屏）；
    若设置过期时间恰好失败在被拒的那次请求上（该请求按故障放行），本窗口之后的拒绝不再单独记
    这条告警，只剩一条降级告警。
    缓存的任何读写故障都放行并记录告警（可用性优先）。

    参数:
        redis_client: Redis 异步客户端。
        key: 计数键。
        limit: 窗口内允许的次数（正整数）。
        window_seconds: 窗口秒数（正整数）。
        gate: 闸门名，只用于告警日志（不含地址等可识别信息）。
    返回:
        True 表示放行。
    异常:
        ValueError: limit 或 window_seconds 不是正整数。
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit 必须是正整数")
    if (
        isinstance(window_seconds, bool)
        or not isinstance(window_seconds, int)
        or window_seconds < 1
    ):
        raise ValueError("window_seconds 必须是正整数")
    try:
        count = await redis_client.incr(key)
        await redis_client.expire(key, window_seconds, nx=True)
    except Exception as exc:  # noqa: BLE001 - 缓存故障不阻断主流程
        logger.warning("rate limit window degraded: %s", type(exc).__name__)
        return True
    if int(count) > limit:
        if int(count) == limit + 1:
            logger.warning("rate limit window blocked: gate=%s", gate)
        return False
    return True
