// DR-045 更新日志格式化单测：页脚与后台共用同一 source 标签映射。
import assert from "node:assert/strict";
import { test } from "node:test";

import { formatSourceAdded } from "../lib/update-log.ts";

test("formatSourceAdded：已知 source 映射中文标签，未知 source 原样保留", () => {
  assert.equal(
    formatSourceAdded({ appstore_review: 42, suggest_baidu: 3, other: 1 }),
    "App Store 评论 42 条、百度联想词 3 条、other 1 条",
  );
  assert.equal(formatSourceAdded({ appstore_review: 0 }), "App Store 评论 0 条");
  assert.equal(formatSourceAdded({}), "");
});
