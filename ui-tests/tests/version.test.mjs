// 账号页页脚常显当前版本号。接口：GET /update
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, gone, txt } from "./harness.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);

test("有 current：页脚显示版本行，含版本号", async () => {
  const app = await mountPage({ "GET /update": { current: "1.8.0", latest: "1.8.0", newer: false } });
  try {
    assert.ok(q(app, "app-version"), "应渲染版本行");
    assert.match(txt(q(app, "app-version")), /1\.8\.0/);
  } finally { await app.unmount(); }
});

test("current 为空：不显示版本行", async () => {
  const app = await mountPage({ "GET /update": { current: "", latest: "", newer: false } });
  try {
    gone(q(app, "app-version"));
  } finally { await app.unmount(); }
});
