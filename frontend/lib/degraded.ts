/**
 * 详情页“降级页”判定（Hotfix C 复审补测，D17-P5）。
 *
 * 页面级 HTML 缓存按 `degraded` 标志决定只缓存降级 TTL（默认 5 秒）还是完整 TTL；
 * 整页接口失败与下钻/证据区块接口失败都必须算作降级，否则短暂的证据接口故障会被
 * 当成正常页缓存几分钟。这里抽成纯函数方便单测直接覆盖两种判定。
 */

/** 档案页：带主题下钻且证据接口失败（null）时为部分降级；整页失败由页面单独标记。 */
export function isProfilePageDegraded(
  activeTheme: string | null,
  evidence: unknown | null,
): boolean {
  return activeTheme !== null && evidence === null;
}

/** 需求卡页：证据接口失败（null）即为部分降级；整页失败由页面单独标记。 */
export function isClusterPageDegraded(evidence: unknown | null): boolean {
  return evidence === null;
}
