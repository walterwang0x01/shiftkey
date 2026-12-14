// 账号备注：行末菜单 -> 备注 -> 弹窗。接口：POST /note { name, note }
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, type, gone, txt } from "./harness.mjs";
import { POOL } from "./fixtures.mjs";

const LIST = {
  accounts: [
    { name: "alice", email: "alice@example.com", current: true, note: "公司号" },
    { name: "bob", email: "bob@example.com", current: false },
  ],
  current_email: "alice@example.com", current_region: "us-east-1",
};
const base = { "GET /list": LIST, "GET /pool": POOL };

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const rowOf = (app, name) => app.container.querySelector(`[data-account="${name}"]`);
const modalOf = (app) => app.container.querySelector(".kf-modal");
const lastPost = (app) => app.calls.filter((c) => c.method === "POST" && c.path === "/note").at(-1);

async function openNote(app, name) {
  await click(rowOf(app, name).querySelector('[data-testid="account-menu"]'));
  await click(rowOf(app, name).querySelector('[data-testid="note-mi"]'));
  assert.ok(modalOf(app), "备注弹窗应出现");
}

test("列表里账号有备注就显示标签，没有就不显示", async () => {
  const app = await mountPage(base);
  try {
    assert.equal(txt(rowOf(app, "alice").querySelector('[data-testid="account-note"]')), "公司号");
    gone(rowOf(app, "bob").querySelector('[data-testid="account-note"]'));
  } finally { await app.unmount(); }
});

test("新加备注成功：弹窗标题带账号名，输入框空，保存发 name 和 note，弹窗关闭并刷新列表", async () => {
  const app = await mountPage({ ...base, "POST /note": { ok: true, msg: "已保存备注" } });
  try {
    await openNote(app, "bob");
    assert.match(txt(modalOf(app).querySelector("h3")), /「bob」的备注/);
    assert.equal(q(app, "note-input").value, "");
    assert.equal(q(app, "note-input").maxLength, 30);
    gone(q(app, "note-clear"), "没有备注时没有「删掉备注」");
    await type(q(app, "note-input"), "个人号");
    const before = app.calls.filter((c) => c.path === "/list").length;
    await click(q(app, "note-save"));
    assert.deepEqual(lastPost(app).body, { name: "bob", note: "个人号" });
    gone(modalOf(app));
    assert.equal(app.calls.filter((c) => c.path === "/list").length, before + 1);
  } finally { await app.unmount(); }
});

test("保存失败：弹窗留着，显示后端原因，保存按钮恢复可点", async () => {
  const app = await mountPage({ ...base,
    "POST /note": { ok: false, msg: "备注最多 30 个字，不能换行" } });
  try {
    await openNote(app, "bob");
    await type(q(app, "note-input"), "x");
    await click(q(app, "note-save"));
    assert.ok(modalOf(app), "失败时弹窗还在");
    assert.equal(txt(modalOf(app).querySelector(".kf-err")), "备注最多 30 个字，不能换行");
    assert.equal(q(app, "note-save").disabled, false);
    assert.equal(q(app, "note-input").value, "x");
  } finally { await app.unmount(); }
});

test("改已有备注：输入框先填着旧备注；点「删掉备注」发空字符串并关闭弹窗", async () => {
  const app = await mountPage({ ...base, "POST /note": { ok: true, msg: "已删掉备注" } });
  try {
    await openNote(app, "alice");
    assert.equal(q(app, "note-input").value, "公司号");
    await click(q(app, "note-clear"));
    assert.deepEqual(lastPost(app).body, { name: "alice", note: "" });
    gone(modalOf(app));
  } finally { await app.unmount(); }
});

test("点取消：不发请求，弹窗关闭", async () => {
  const app = await mountPage(base);
  try {
    await openNote(app, "bob");
    await type(q(app, "note-input"), "写了一半");
    await click(q(app, "note-cancel"));
    gone(modalOf(app));
    gone(app.calls.find((c) => c.method === "POST" && c.path === "/note"));
  } finally { await app.unmount(); }
});

test("在输入框里按回车等于保存", async () => {
  const app = await mountPage({ ...base, "POST /note": { ok: true } });
  try {
    await openNote(app, "bob");
    await type(q(app, "note-input"), "回车保存");
    const { act } = await import("react");
    await act(async () => {
      q(app, "note-input").dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    assert.deepEqual(lastPost(app).body, { name: "bob", note: "回车保存" });
  } finally { await app.unmount(); }
});
