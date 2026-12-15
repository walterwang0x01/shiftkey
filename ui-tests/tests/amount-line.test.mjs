// 固定用量线输入框：显示当前值、填数字能保存、空 = 关闭、非法值不发请求。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, openMore, txt, type } from "./harness.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const posts = (app, path) => app.calls.filter((c) => c.method === "POST" && c.path === path);
const toast = (app) => txt(app.container.querySelector(".kf-toast"));

async function open(settings, post) {
  const app = await mountPage({
    "GET /settings": settings,
    "POST /settings": post || (() => ({ ok: true, msg: "已保存", settings })),
  });
  await openMore(app);
  await click(q(app, "auto-toggle"));
  assert.ok(q(app, "amount-line-input"), "输入框应在自动切换卡里");
  return app;
}

test("固定用量线：默认关，输入框是空的", async () => {
  const app = await open(SETTINGS);
  try {
    assert.equal(q(app, "amount-line-input").value, "");
    assert.match(txt(q(app, "auto-card")), /固定用量线/);
  } finally { await app.unmount(); }
});

test("固定用量线：显示已存的值", async () => {
  const app = await open({ ...SETTINGS, threshold_amount: 10000 });
  try {
    assert.equal(q(app, "amount-line-input").value, "10000");
  } finally { await app.unmount(); }
});

test("固定用量线：填数字点保存，发 threshold_amount 整数", async () => {
  const app = await open(SETTINGS, () => ({
    ok: true, msg: "已保存", settings: { ...SETTINGS, threshold_amount: 10000 } }));
  try {
    await type(q(app, "amount-line-input"), "10000");
    await click(q(app, "amount-line-save"));
    assert.deepEqual(posts(app, "/settings")[0].body, { threshold_amount: 10000 });
    assert.equal(toast(app), "已保存固定用量线");
    assert.equal(q(app, "amount-line-input").value, "10000");
  } finally { await app.unmount(); }
});

test("固定用量线：清空保存 = 关闭，发 null", async () => {
  const app = await open({ ...SETTINGS, threshold_amount: 10000 }, () => ({
    ok: true, msg: "已保存", settings: { ...SETTINGS, threshold_amount: null } }));
  try {
    await type(q(app, "amount-line-input"), "");
    await click(q(app, "amount-line-save"));
    assert.deepEqual(posts(app, "/settings")[0].body, { threshold_amount: null });
    assert.equal(q(app, "amount-line-input").value, "");
  } finally { await app.unmount(); }
});

test("固定用量线：非法值不发请求，显示原因", async () => {
  const app = await open(SETTINGS);
  try {
    for (const bad of ["abc", "0", "-5", "1.5", "1000001", "1e3"]) {
      await type(q(app, "amount-line-input"), bad);
      await click(q(app, "amount-line-save"));
      assert.match(txt(q(app, "amount-line-error")), /1 到 1000000/, bad);
    }
    assert.equal(posts(app, "/settings").length, 0, "非法值一条都不能发出去");
  } finally { await app.unmount(); }
});
