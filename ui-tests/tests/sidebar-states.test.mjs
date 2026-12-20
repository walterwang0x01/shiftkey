// 侧边栏 v2 新增的显示：读不到账号（带重试）、没有账号、弹窗按 Esc 关。只改显示，不改接口。
import { test } from "node:test";
import assert from "node:assert/strict";
import { act } from "react";
import { mountPage, click, flush, gone, txt, seq } from "./harness.mjs";
import { LIST } from "./fixtures.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const listCalls = (app) => app.calls.filter((c) => c.method === "GET" && c.path === "/list").length;

test("/list 没回账号：显示「读不到账号」，点重试再读一次，读到后错误消失", async () => {
  const app = await mountPage({ "GET /list": seq({ ok: false, msg: "boom" }, LIST) });
  try {
    assert.ok(q(app, "list-error"), "读不到时显示错误块");
    assert.match(txt(q(app, "list-error")), /读不到账号/);
    const before = listCalls(app);
    await click(q(app, "list-retry"));
    assert.equal(listCalls(app), before + 1, "重试只是再 GET 一次 /list");
    gone(q(app, "list-error"), "读到账号后错误块不在了");
    assert.ok(q(app, "account-row"));
  } finally { await app.unmount(); }
});

test("没有账号：显示空状态标题和原来的提示，不显示错误", async () => {
  const app = await mountPage({});
  try {
    gone(q(app, "list-error"));
    const table = txt(q(app, "accounts-table"));
    assert.match(table, /还没有账号/);
    assert.match(table, /登录新账号/);
  } finally { await app.unmount(); }
});

test("弹窗：按 Esc 关闭", async () => {
  const app = await mountPage({});
  try {
    await click(q(app, "login-new"));
    assert.ok(document.querySelector(".kf-modal"), "登录弹窗开了");
    await act(async () => {
      document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    await flush();
    gone(document.querySelector(".kf-modal"), "Esc 之后弹窗关了");
  } finally { await app.unmount(); }
});
