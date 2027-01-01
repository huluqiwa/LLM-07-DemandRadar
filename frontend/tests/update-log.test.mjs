// DR-045 更新日志格式化单测：页脚与后台共用同一 source 标签映射。
import assert from "node:assert/strict";
import { test } from "node:test";

import { formatSourceAdded } from "../lib/update-log.ts";

test("formatSourceAdded：已知 source 映射中文标签，未知 source 原样保留", () => {
  assert.equal(
    formatSourceAdded({
      appstore_review: 42,
      suggest_baidu: 3,
      baidu: 10,
      "360": 8,
      sogou: 5,
      bilibili: 2,
      other: 1,
    }),
    "App Store 评论 42 条、百度联想词 3 条、百度需求联想 10 条、360 需求联想 8 条、搜狗需求联想 5 条、B站需求联想 2 条、other 1 条",
  );
  // JSONB 会重排键；格式化必须按固定来源顺序输出，不能跟随对象键顺序。
  assert.equal(
    formatSourceAdded({ suggest_baidu: 3, appstore_review: 42 }),
    "App Store 评论 42 条、百度联想词 3 条",
  );
  assert.equal(formatSourceAdded({ appstore_review: 0 }), "App Store 评论 0 条");
  assert.equal(formatSourceAdded({}), "");
});
