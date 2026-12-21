// 侧边栏 v2 新增的显示：读不到账号（带重试）、没有账号、弹窗按 Esc 关。只改显示，不改接口。
import { test } from "node:test";
import assert from "node:assert/strict";
import { act } from "react";
import { mountPage, click, flush, gone, txt, seq } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";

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

test("没登录：顶卡写明没有登录，两个按钮走原来的动作；空列表有三个按钮", async () => {
  const app = await mountPage({ "POST /save": { ok: true, msg: "已保存" } });
  try {
    const card = txt(q(app, "current-empty"));
    assert.match(card, /kiro-cli 现在没有登录/);
    assert.ok(q(app, "crew-account-card"), "Crew 邮箱行还在");
    await click(q(app, "current-empty-save"));
    assert.ok(app.calls.some((c) => c.method === "POST" && c.path === "/save"), "备份当前走 /save");
    await click(q(app, "empty-login"));
    assert.ok(document.querySelector(".kf-modal"), "登录新账号打开登录弹窗");
    await act(async () => {
      document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    await flush();
    await click(q(app, "empty-import"));
    assert.ok(document.querySelector(".kf-modal"), "导入打开导入弹窗");
    assert.ok(q(app, "empty-save"));
  } finally { await app.unmount(); }
});

test("切换确认框：标题有图标，带灰色提示块；提示条有图标", async () => {
  const next = POOL.slots[1];
  const app = await mountPage({ "GET /list": LIST, "GET /pool": { ...POOL, next },
    "POST /use-slot": { ok: true, msg: "已切换" } });
  try {
    await click(q(app, "next-switch"));
    const modal = document.querySelector(".kf-modal");
    assert.ok(modal.querySelector("h3 .kf-iconbadge svg"), "标题前有圆形图标");
    assert.match(txt(modal.querySelector(".kf-callout")), /切换改的是 kiro-cli 的登录，开着的终端聊天要重新打开/);
    await click([...modal.querySelectorAll("button")].find((b) => b.textContent.trim() === "切换"));
    assert.ok(document.querySelector(".kf-toast svg"), "提示条前有图标");
  } finally { await app.unmount(); }
});
test("Crew 忙确认框：按钮顺序是「取消」「仍要切换」", async () => {
  const next = POOL.slots[1];
  const app = await mountPage({ "GET /list": LIST, "GET /pool": { ...POOL, next },
    "POST /use-slot": { ok: false, busy: true, kind: "running", running: 1, sessions: [{ title: "t" }] } });
  try {
    await click(q(app, "next-switch"));
    const modal = document.querySelector(".kf-modal");
    await click([...modal.querySelectorAll("button")].find((b) => b.textContent.trim() === "切换"));
    const ids = [...document.querySelectorAll('.kf-modal [data-testid^="crew-confirm-"]')]
      .map((b) => b.getAttribute("data-testid"));
    assert.deepEqual(ids, ["crew-confirm-cancel", "crew-confirm-force"]);
  } finally { await app.unmount(); }
});