// k6 首页压测脚本（DR-031 GWT-3）
// 默认：200 VU 持续 5 分钟，每次请求后停留 1 秒模拟真实用户阅读节奏。
// 可用环境变量覆盖：HOME_URL / VUS / DURATION / SLEEP_SECONDS。
import http from 'k6/http';
import { check, sleep } from 'k6';

const HOME_URL = __ENV.HOME_URL || 'http://127.0.0.1:3000/';
const VUS = Number(__ENV.VUS || 200);
const DURATION = __ENV.DURATION || '5m';
const SLEEP_SECONDS = Number(__ENV.SLEEP_SECONDS ?? 1);
// 高并发压测时丢弃响应体，避免压测机（k6 单进程）解析 70KB HTML 成为瓶颈；
// 首页内容断言由单独的低并发冒烟覆盖。
const DISCARD_BODIES = __ENV.DISCARD_BODIES === '1';

export const options = {
  discardResponseBodies: DISCARD_BODIES,
  scenarios: {
    homepage: {
      executor: 'constant-vus',
      vus: VUS,
      duration: DURATION,
      gracefulStop: '30s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.005'],
    http_req_duration: ['p(95)<1500'],
    checks: ['rate>0.995'],
  },
};

export default function () {
  const res = http.get(HOME_URL, { tags: { name: 'home' } });
  const validators = {
    'status is 200': (r) => r.status === 200,
  };
  if (!DISCARD_BODIES) {
    validators['homepage renders cluster cards'] = (r) =>
      typeof r.body === 'string' && r.body.includes('data-testid="cluster-card"');
    validators['homepage shows data cutoff'] = (r) =>
      typeof r.body === 'string' && r.body.includes('数据截止');
  }
  check(res, validators);
  if (SLEEP_SECONDS > 0) {
    sleep(SLEEP_SECONDS);
  }
}