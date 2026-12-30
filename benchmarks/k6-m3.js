// k6 M3 收口压测脚本（首页 / 竞品档案页 / 需求卡页 / 搜索结果页 / 搜索 API）
// 用 SCENARIO 选择场景：home | profile | cluster | search_ssr | search_api
// 默认：200 VU 持续 5 分钟，每次请求后停留 1 秒模拟真实用户阅读节奏。
// 可用环境变量覆盖：FRONTEND_BASE / API_BASE / VUS / DURATION / SLEEP_SECONDS /
// DISCARD_BODIES / PRODUCT_IDS / CLUSTER_IDS。
// 阈值依据 docs/design.md §12：SSR 首屏 P95 ≤ 1500ms、搜索 API P95 ≤ 800ms、错误率 ≤ 0.5%。
import http from 'k6/http';
import { check, sleep } from 'k6';

const SCENARIO = __ENV.SCENARIO || 'home';
const FRONTEND = __ENV.FRONTEND_BASE || 'http://frontend:3000';
const API = __ENV.API_BASE || 'http://api:8000';
const VUS = Number(__ENV.VUS || 200);
const DURATION = __ENV.DURATION || '5m';
const SLEEP_SECONDS = Number(__ENV.SLEEP_SECONDS ?? 1);
// 高并发压测时丢弃响应体，避免压测机解析 HTML 成为瓶颈；
// 内容断言由低并发冒烟（DISCARD_BODIES=0）与 Playwright E2E 覆盖。
const DISCARD_BODIES = __ENV.DISCARD_BODIES === '1';

// dev 库 50 款启用产品 / 30 个已发布簇（清单见 docs/milestone-M2-closure.md §2.2），可按环境覆盖。
const PRODUCT_IDS = __ENV.PRODUCT_IDS
  ? __ENV.PRODUCT_IDS.split(',')
  : Array.from({ length: 50 }, (_, i) => String(i + 1));
const CLUSTER_IDS = (
  __ENV.CLUSTER_IDS ||
  '1,9,17,18,30,32,57,88,94,216,416,639,1946,1947,2022,2045,2050,2073,2201,2502,2518,2528,2760,2818,3299,3332,3357,3867,4081,4213'
).split(',');

// 三类意图各一个查询；URL 编码写死，避免脚本文件编码差异。
// verify = 「记账 广告」（验证假设）、explore = 「记账」（宽泛探索）、fallback = asdfgh（低分兜底）。
const QUERIES = [
  {
    name: 'search_verify',
    q: '%E8%AE%B0%E8%B4%A6%20%E5%B9%BF%E5%91%8A',
    ssrMarker: 'data-testid="search-conclusion"',
    intent: 'verify_hypothesis',
    intentSource: 'scored',
  },
  {
    name: 'search_explore',
    q: '%E8%AE%B0%E8%B4%A6',
    ssrMarker: 'data-testid="search-track-judgment"',
    intent: 'explore',
    intentSource: 'scored',
  },
  {
    name: 'search_fallback',
    q: 'asdfgh',
    ssrMarker: 'data-testid="search-conclusion-fallback"',
    intent: 'verify_hypothesis',
    intentSource: 'fallback',
  },
];

const SSR_THRESHOLDS = {
  http_req_failed: ['rate<0.005'],
  http_req_duration: ['p(95)<1500'],
  checks: ['rate>0.995'],
};
// 搜索 API：总体与三类意图各自 P95 ≤ 800ms（兜底查询会触发可降级的向量补充召回，TD-062 观测点）。
const API_THRESHOLDS = {
  http_req_failed: ['rate<0.005'],
  http_req_duration: ['p(95)<800'],
  'http_req_duration{name:search_verify}': ['p(95)<800'],
  'http_req_duration{name:search_explore}': ['p(95)<800'],
  'http_req_duration{name:search_fallback}': ['p(95)<800'],
  checks: ['rate>0.995'],
};

export const options = {
  discardResponseBodies: DISCARD_BODIES && SCENARIO !== 'search_api',
  scenarios: {
    load: {
      executor: 'constant-vus',
      vus: VUS,
      duration: DURATION,
      gracefulStop: '30s',
    },
  },
  thresholds: SCENARIO === 'search_api' ? API_THRESHOLDS : SSR_THRESHOLDS,
};

// 按 VU 自身的迭代序号轮流取值，让 200 VU 分散打到不同产品 / 簇 / 查询上。
function pick(items) {
  return items[__ITER % items.length];
}

function hasMarker(res, marker) {
  return typeof res.body === 'string' && res.body.includes(marker);
}

// 请求在发出前就失败（如参数非法）时 k6 不记 http 指标，延迟与错误率阈值会“空通过”，
// 所以每个场景都显式断言确实收到了响应。
const RECEIVED = { 'response received': (r) => r.status !== 0 };

function runHome() {
  const res = http.get(`${FRONTEND}/`, { tags: { name: 'home' } });
  const validators = { ...RECEIVED, 'status is 200': (r) => r.status === 200 };
  if (!DISCARD_BODIES) {
    validators['homepage renders cluster cards'] = (r) =>
      hasMarker(r, 'data-testid="cluster-card"');
    validators['homepage shows data cutoff'] = (r) => hasMarker(r, 'data-testid="data-cutoff"');
  }
  check(res, validators);
}

function runProfile() {
  const id = pick(PRODUCT_IDS);
  // 带响应体的内容检查阶段交替访问档案首页与主题下钻页（?theme=unclassified），
  // 后者能同时验证“证据区块未降级”（theme-evidence-degraded 不出现）。
  const withTheme = __ITER % 2 === 1;
  const url = withTheme
    ? `${FRONTEND}/product/${id}?theme=unclassified`
    : `${FRONTEND}/product/${id}`;
  const res = http.get(url, { tags: { name: 'profile' } });
  const validators = { ...RECEIVED, 'status is 200': (r) => r.status === 200 };
  if (!DISCARD_BODIES) {
    validators['profile renders header'] = (r) => hasMarker(r, 'data-testid="profile-header"');
    validators['profile evidence not degraded'] = (r) =>
      !hasMarker(r, 'data-testid="theme-evidence-degraded"');
  }
  check(res, validators);
}

function runCluster() {
  const id = pick(CLUSTER_IDS);
  const res = http.get(`${FRONTEND}/cluster/${id}`, { tags: { name: 'cluster' } });
  const validators = { ...RECEIVED, 'status is 200': (r) => r.status === 200 };
  if (!DISCARD_BODIES) {
    validators['cluster renders top blocks'] = (r) =>
      hasMarker(r, 'data-testid="cluster-top-blocks"');
    // 证据接口失败时 cluster-top-blocks 仍在，但会出现 evidence-degraded；一并断言
    validators['cluster evidence not degraded'] = (r) =>
      !hasMarker(r, 'data-testid="evidence-degraded"');
  }
  check(res, validators);
}

function runSearchSsr() {
  const query = pick(QUERIES);
  const res = http.get(`${FRONTEND}/search?q=${query.q}`, { tags: { name: query.name } });
  const validators = { ...RECEIVED, 'status is 200': (r) => r.status === 200 };
  if (!DISCARD_BODIES) {
    validators['search page renders expected block'] = (r) => hasMarker(r, query.ssrMarker);
    validators['search page not degraded'] = (r) =>
      !hasMarker(r, 'data-testid="search-degraded"');
  }
  check(res, validators);
}

function runSearchApi() {
  const query = pick(QUERIES);
  // 响应头为 JSON 时 k6 默认自动解析，无需显式 responseType（k6 不支持 'json' 取值）。
  const res = http.get(`${API}/api/search?q=${query.q}`, { tags: { name: query.name } });
  check(res, {
    ...RECEIVED,
    'status is 200': (r) => r.status === 200,
    'intent matches expectation': (r) => r.json('intent') === query.intent,
    'intent source matches expectation': (r) => r.json('intent_source') === query.intentSource,
  });
}

const RUNNERS = {
  home: runHome,
  profile: runProfile,
  cluster: runCluster,
  search_ssr: runSearchSsr,
  search_api: runSearchApi,
};

if (!Object.prototype.hasOwnProperty.call(RUNNERS, SCENARIO)) {
  throw new Error(`unknown SCENARIO: ${SCENARIO}`);
}

export default function () {
  RUNNERS[SCENARIO]();
  sleep(SLEEP_SECONDS);
}
