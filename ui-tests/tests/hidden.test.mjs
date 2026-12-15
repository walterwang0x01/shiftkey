// 隐藏账号：hidden 里的账号默认不在表里，「显示隐藏的」能看到；「现在」卡不受影响。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const names = (app) => [...app.container.querySelectorAll('[data-testid="account-row"]')]
  .map((r) => r.getAttribute("data-account"));
const all = LIST.accounts.map((a) => a.name);
const other = LIST.accounts.find((a) => !a.current).name;

test("隐藏后表格不显示；点「显示隐藏的」能看到并带「已隐藏」", async () => {
  const app = await mountPage({ "GET /list": LIST, "GET /pool": POOL,
    "GET /settings": { ...SETTINGS, hidden: [other] } });
  try {
    assert.ok(!names(app).includes(other), "默认不显示");
    assert.equal(names(app).length, all.length - 1);
    assert.match(txt(q(app, "show-hidden")), /显示隐藏的 \(1\)/);
    await click(q(app, "show-hidden"));
    assert.deepEqual(names(app), all);
    assert.equal(app.container.querySelectorAll('[data-testid="hidden-tag"]').length, 1);
  } finally { await app.unmount(); }
});

test("没有隐藏的账号：不画「显示隐藏的」；菜单点「隐藏这个账号」保存 hidden", async () => {
  const saved = [];
  const app = await mountPage({ "GET /list": LIST, "GET /pool": POOL, "GET /settings": SETTINGS,
    "POST /settings": (b) => { saved.push(b); return { ok: true, msg: "ok", settings: { ...SETTINGS, ...b } }; } });
  try {
    gone(q(app, "show-hidden"));
    await click(app.container.querySelector('[data-testid="account-menu"]'));
    await click(q(app, "hide-mi"));
    assert.equal(saved.length, 1);
    assert.equal(saved[0].hidden.length, 1);
    assert.ok(!names(app).includes(saved[0].hidden[0]), "保存后这行消失");
  } finally { await app.unmount(); }
});

test("已隐藏的账号：菜单显示「取消隐藏」，点了把它移出 hidden", async () => {
  const saved = [];
  const app = await mountPage({ "GET /list": LIST, "GET /pool": POOL,
    "GET /settings": { ...SETTINGS, hidden: [other] },
    "POST /settings": (b) => { saved.push(b); return { ok: true, msg: "ok", settings: { ...SETTINGS, ...b } }; } });
  try {
    await click(q(app, "show-hidden"));
    const row = app.container.querySelector(`[data-account="${other}"]`);
    await click(row.querySelector('[data-testid="account-menu"]'));
    assert.equal(txt(q(app, "hide-mi")), "取消隐藏");
    await click(q(app, "hide-mi"));
    assert.deepEqual(saved, [{ hidden: [] }]);
  } finally { await app.unmount(); }
});

test("隐藏行只调暗名字和额度格，「···」所在的操作区祖先链没有透明度", async () => {
  const app = await mountPage({ "GET /list": LIST, "GET /pool": POOL,
    "GET /settings": { ...SETTINGS, hidden: [other] } });
  try {
    await click(q(app, "show-hidden"));
    const row = app.container.querySelector(`[data-account="${other}"]`);
    const dimmed = (el) => el.style && el.style.opacity !== "" && Number(el.style.opacity) < 1;
    for (let el = row.querySelector('[data-testid="account-menu"]'); el && el !== app.container; el = el.parentElement) {
      assert.ok(!dimmed(el), "操作区不该被调暗: " + el.className);
    }
    assert.ok(dimmed(row.querySelector(".kf-account-name")), "名字要调暗");
    assert.ok([...row.querySelectorAll('[data-testid="auto-slot"]')].every(dimmed), "额度格要调暗");
  } finally { await app.unmount(); }
});
