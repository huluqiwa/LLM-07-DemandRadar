/**
 * 后台簇审核发布 E2E（DR-043 GWT-1~5 关键链路）。
 *
 * 依赖 E2E 管理员凭据（E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD），未提供时跳过。
 * 用例会选取一个门禁满足的草稿簇：发布 → 编辑 → 前台不变 → 重新发布 → 前台立即变化 → 下架；
 * 最后把工作字段恢复为原值（版本号与历史快照会保留，重复运行仍可复用该草稿簇）。
 */
import { expect, test, type APIRequestContext } from "@playwright/test";


async function adminLogin(
  request: APIRequestContext,
  email: string,
  password: string,
): Promise<void> {
  const resp = await request.post("/api/auth/login", {
    headers: { "Content-Type": "application/json" },
    data: { email, password },
  });
  expect(resp.status(), "管理员 API 登录").toBe(200);
}

type ClusterRow = {
  id: number;
  title: string;
  status: string;
  evidence_count: number;
  product_count: number;
  gate_blockers: string[];
};

async function findClusters(
  request: APIRequestContext,
): Promise<{ ready: ClusterRow | null; blocked: ClusterRow | null }> {
  let ready: ClusterRow | null = null;
  let blocked: ClusterRow | null = null;
  const first = await request.get("/api/admin/clusters?status=draft&page=1&size=100");
  expect(first.status(), "读取草稿簇列表").toBe(200);
  const firstBody = (await first.json()) as {
    items: ClusterRow[];
    page: number;
    total_pages: number;
  };
  const inspect = (items: ClusterRow[]) => {
    for (const item of items) {
      if (item.gate_blockers.length === 0 && ready === null) {
        ready = item;
      }
      if (item.gate_blockers.length > 0 && blocked === null) {
        blocked = item;
      }
    }
  };
  inspect(firstBody.items);
  const totalPages = Math.min(firstBody.total_pages, 60);
  for (let page = 2; page <= totalPages && (ready === null || blocked === null); page += 1) {
    if (ready !== null && blocked !== null) {
      break;
    }
    const resp = await request.get(`/api/admin/clusters?status=draft&page=${page}&size=100`);
    expect(resp.status(), `读取草稿簇第 ${page} 页`).toBe(200);
    const body = (await resp.json()) as { items: ClusterRow[] };
    inspect(body.items);
  }
  return { ready, blocked };
}

test.describe("后台簇审核发布（DR-043）", () => {
  const adminEmail = process.env.E2E_ADMIN_EMAIL;
  const adminPassword = process.env.E2E_ADMIN_PASSWORD;

  test("门禁不足草稿：列表显示缺口，详情发布按钮置灰", async ({ page, request }) => {
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过簇审核用例");
    await adminLogin(request, adminEmail ?? "", adminPassword ?? "");
    const { blocked } = await findClusters(request);
    expect(blocked, "dev 库应存在门禁不足的草稿簇").not.toBeNull();
    if (!blocked) {
      return;
    }
    await page.goto("/login?next=/admin/clusters");
    await page.locator('[data-testid="login-email"]').fill(adminEmail ?? "");
    await page.locator('[data-testid="login-password"]').fill(adminPassword ?? "");
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin/clusters");
    await expect(page.locator('[data-testid="admin-clusters-page"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-cluster-list"]')).toContainText("门禁缺口");

    await page.goto(`/admin/clusters/${blocked.id}`);
    await expect(page.locator('[data-testid="admin-cluster-detail-page"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-cluster-publish"]')).toBeDisabled();
    await expect(page.locator('[data-testid="admin-cluster-gate-reasons"]')).toContainText(
      "发布门禁未满足",
    );
  });

  test("发布→编辑前台不变→重新发布前台立即变化→下架→恢复工作字段", async ({
    page,
    request,
  }) => {
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过簇审核用例");
    await adminLogin(request, adminEmail ?? "", adminPassword ?? "");
    const { ready } = await findClusters(request);
    test.skip(
      ready === null,
      "dev 库缺少门禁满足（证据≥5、产品≥3）的草稿簇；可先插入一条 5 证据/3 产品 draft 簇再跑本用例",
    );
    if (!ready) {
      return;
    }
    const clusterId = ready.id;
    const originalTitle = ready.title;
    const originalDetailResp = await request.get(`/api/admin/clusters/${clusterId}`);
    expect(originalDetailResp.status()).toBe(200);
    const originalDetail = (await originalDetailResp.json()) as {
      cluster: { title: string; one_liner: string | null; scene_tags: string[]; audience_tags: string[]; counter_evidence: string | null };
    };
    const stamp = Date.now();
    const newTitle = `e2e-审核簇-${stamp}`;
    const firstOneLiner = `e2e-新版一句话-${stamp}`;
    const secondOneLiner = `e2e-再改一句话-${stamp}`;

    await page.goto(`/login?next=/admin/clusters/${clusterId}`);
    await page.locator('[data-testid="login-email"]').fill(adminEmail ?? "");
    await page.locator('[data-testid="login-password"]').fill(adminPassword ?? "");
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === `/admin/clusters/${clusterId}`);
    await expect(page.locator('[data-testid="admin-cluster-status"]')).toContainText("draft");
    await expect(page.locator('[data-testid="admin-cluster-publish"]')).toBeEnabled();

    await page.locator('[data-testid="admin-cluster-title-input"]').fill(newTitle);
    await page.locator('[data-testid="admin-cluster-one-liner-input"]').fill(firstOneLiner);
    await page.locator('[data-testid="admin-cluster-save"]').click();
    await expect(page.locator('[data-testid="admin-cluster-message"]')).toContainText("已保存");

    await page.locator('[data-testid="admin-cluster-publish"]').click();
    await expect(page.locator('[data-testid="admin-cluster-status"]')).toContainText("published");
    await expect(page.locator('[data-testid="admin-cluster-message"]')).toContainText("已发布");

    // 发布后前台可见并预热前端页面 HTML 缓存
    await page.goto(`/cluster/${clusterId}`);
    await expect(page.locator('[data-testid="cluster-title"]')).toHaveText(newTitle);
    await expect(page.locator('[data-testid="cluster-one-liner"]')).toHaveText(firstOneLiner);

    // 发布后继续编辑工作字段：前台仍读旧快照
    await page.goto(`/admin/clusters/${clusterId}`);
    await page.locator('[data-testid="admin-cluster-one-liner-input"]').fill(secondOneLiner);
    await page.locator('[data-testid="admin-cluster-save"]').click();
    await expect(page.locator('[data-testid="admin-cluster-message"]')).toContainText("重新发布");
    await page.goto(`/cluster/${clusterId}`);
    await expect(page.locator('[data-testid="cluster-one-liner"]')).toHaveText(firstOneLiner);

    // 重新发布后前台立即变化（缓存失效钩子生效，不等 300s）
    await page.goto(`/admin/clusters/${clusterId}`);
    await page.locator('[data-testid="admin-cluster-publish"]').click();
    await expect(page.locator('[data-testid="admin-cluster-message"]')).toContainText("重新发布");
    await page.goto(`/cluster/${clusterId}`);
    await expect(page.locator('[data-testid="cluster-one-liner"]')).toHaveText(secondOneLiner);

    // 下架回草稿：前台 404
    await page.goto(`/admin/clusters/${clusterId}`);
    await page.locator('[data-testid="admin-cluster-unpublish"]').click();
    await expect(page.locator('[data-testid="admin-cluster-status"]')).toContainText("draft");
    const hidden = await page.goto(`/cluster/${clusterId}`);
    expect(hidden?.status(), "下架后需求卡应 404").toBe(404);

    // 恢复工作字段为原值（版本/历史快照保留，供下次复跑复用）
    const restore = await request.patch(`/api/admin/clusters/${clusterId}`, {
      headers: { "Content-Type": "application/json" },
      data: {
        title: originalTitle,
        one_liner: originalDetail.cluster.one_liner,
        scene_tags: originalDetail.cluster.scene_tags,
        audience_tags: originalDetail.cluster.audience_tags,
        counter_evidence: originalDetail.cluster.counter_evidence,
      },
    });
    expect(restore.status(), "恢复测试簇工作字段").toBe(200);
  });
});
