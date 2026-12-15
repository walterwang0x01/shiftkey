// 隐藏账号：hidden 里的账号默认不在表里，「显示隐藏的」能看到；「现在」卡不受影响。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt, type, byText } from "./harness.mjs";
import { LIST, POOL, BOB_US_ARN, ALICE_US_ARN } from "./fixtures.mjs";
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

// ---- 隐藏账号的管理：一键取消隐藏、菜单全可用、额度和报警不受影响 ----
const rd = (used) => ({ used, limit: 1000, percentage: used / 10, remaining: 1000 - used, seen_at: 1700000000 });
const mkPool = (bobLevel, bobUsed) => ({ ...POOL, slots: [
  { name: "alice", arn: ALICE_US_ARN, current: true, level: "ok", reading: rd(100) },
  { name: "bob", arn: BOB_US_ARN, current: false, level: bobLevel, reading: rd(bobUsed) },
] });
const hiddenBase = (extra = {}) => ({ "GET /list": LIST, "GET /pool": mkPool("ok", 777),
  "GET /settings": { ...SETTINGS, hidden: ["bob"] }, ...extra });
const bobRow = (app) => app.container.querySelector('[data-account="bob"]');
const openBobMenu = async (app) => {
  await click(q(app, "show-hidden"));
  await click(bobRow(app).querySelector('[data-testid="account-menu"]'));
};
const menuItem = (app, label) => byText(bobRow(app).querySelector(".kf-menu"), ".kf-mi", label);
const posted = (app, path) => app.calls.find((c) => c.method === "POST" && c.path === path);

test("一键取消隐藏：只有隐藏的行有这个按钮，点了等同菜单里的取消隐藏", async () => {
  const saved = [];
  const app = await mountPage(hiddenBase({
    "POST /settings": (b) => { saved.push(b); return { ok: true, msg: "ok", settings: { ...SETTINGS, ...b } }; } }));
  try {
    gone(q(app, "unhide-row"), "没显示隐藏的时候没有这个按钮");
    await click(q(app, "show-hidden"));
    gone(app.container.querySelector('[data-account="alice"] [data-testid="unhide-row"]'), "没隐藏的行没有");
    const btn = bobRow(app).querySelector('[data-testid="unhide-row"]');
    assert.equal(txt(btn), "取消隐藏");
    await click(btn);
    assert.deepEqual(saved, [{ hidden: [] }]);
  } finally { await app.unmount(); }
});

test("隐藏行的「切换」格子照常能点：确认后发 use-slot 请求", async () => {
  const app = await mountPage(hiddenBase({ "POST /use-slot": { ok: true, msg: "已切到「bob」美国" } }));
  try {
    await click(q(app, "show-hidden"));
    await click(bobRow(app).querySelector('[data-slot="bob-us"]'));
    const modal = app.container.querySelector(".kf-modal");
    assert.match(modal.textContent, /切到「bob」美国？/);
    await click(byText(modal, "button", "切换"));
    assert.deepEqual(posted(app, "/use-slot").body, { name: "bob", arn: BOB_US_ARN });
  } finally { await app.unmount(); }
});

test("隐藏行的菜单：改名、备注、额度曲线、删除备份都能用", async () => {
  const app = await mountPage(hiddenBase({
    "POST /rename": { ok: true, msg: "已改名" }, "POST /note": { ok: true, msg: "ok" },
    "GET /usage-curve": { ok: true, days: ["2026-12-13"], series: [] },
    "POST /remove": { ok: true, msg: "已删除" } }));
  const modalOf = () => app.container.querySelector(".kf-modal");
  try {
    await openBobMenu(app);
    await click(menuItem(app, "改名"));
    const input = modalOf().querySelector("input.kf-input");
    assert.equal(input.value, "bob");
    await type(input, "bob2");
    await click(byText(modalOf(), "button", "改名"));
    assert.deepEqual(posted(app, "/rename").body, { name: "bob", new_name: "bob2" });

    await click(bobRow(app).querySelector('[data-testid="account-menu"]'));
    await click(bobRow(app).querySelector('[data-testid="note-mi"]'));
    await type(q(app, "note-input"), "备用");
    await click(q(app, "note-save"));
    assert.deepEqual(posted(app, "/note").body, { name: "bob", note: "备用" });

    await click(bobRow(app).querySelector('[data-testid="account-menu"]'));
    await click(bobRow(app).querySelector('[data-testid="curve-mi"]'));
    assert.ok(modalOf(), "曲线弹窗出现");
    assert.ok(app.calls.some((c) => c.path === "/usage-curve?name=bob&days=7"));
    await click(q(app, "curve-close"));

    await click(bobRow(app).querySelector('[data-testid="account-menu"]'));
    await click(menuItem(app, "删除备份"));
    await click(byText(modalOf(), "button", "删除"));
    assert.deepEqual(posted(app, "/remove").body, { name: "bob" });
  } finally { await app.unmount(); }
});

test("隐藏的是当前账号：菜单里切换区域、更新备份还在", async () => {
  const app = await mountPage({ "GET /list": LIST, "GET /pool": POOL,
    "GET /settings": { ...SETTINGS, hidden: ["alice"] } });
  try {
    await click(q(app, "show-hidden"));
    const row = app.container.querySelector('[data-account="alice"]');
    await click(row.querySelector('[data-testid="account-menu"]'));
    const labels = [...row.querySelectorAll(".kf-menu .kf-mi")].map((e) => e.textContent);
    for (const l of ["切换区域", "更新备份", "取消隐藏", "删除备份"]) assert.ok(labels.includes(l), l);
  } finally { await app.unmount(); }
});

test("有隐藏账号时额度照常：「共 N 格」含它的格子，展开后是当前读数", async () => {
  const app = await mountPage(hiddenBase());
  try {
    assert.match(txt(q(app, "pool-counts")), /共 2 格/);
    await click(q(app, "show-hidden"));
    await click(bobRow(app).querySelector('[data-testid="account-expand"]'));
    assert.match(txt(bobRow(app).querySelector('[data-testid="detail-us"]')), /777/);
  } finally { await app.unmount(); }
});

test("被隐藏的账号要处理：「显示隐藏的」上有小标记，不改「要处理」计数；不需要处理就没有", async () => {
  const app = await mountPage(hiddenBase({ "GET /pool": mkPool("over", 1100) }));
  try {
    assert.match(txt(q(app, "hidden-attention")), /其中 1 个要处理/);
    assert.ok(q(app, "show-hidden").contains(q(app, "hidden-attention")));
    assert.match(txt(q(app, "filter-attention")), /要处理 0/);
  } finally { await app.unmount(); }
  const calm = await mountPage(hiddenBase());
  try { gone(q(calm, "hidden-attention")); } finally { await calm.unmount(); }
});
