// 按钮显示可自定义：pinned_tools 决定谁常驻、谁收进「更多」。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, byText } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const ALL = ["save", "import", "export", "regions", "usage-export", "diagnose", "auto", "alerts"];
const base = (pinned) => ({ "GET /list": LIST, "GET /pool": POOL,
  "GET /settings": pinned === undefined ? SETTINGS : { ...SETTINGS, pinned_tools: pinned } });

test("没有 pinned_tools（老后台）：分法和从前一样", async () => {
  const app = await mountPage(base());
  try {
    const tools = q(app, "tools");
    for (const l of ["备份当前", "导入", "导出"]) assert.ok(byText(tools, "button", l), l);
    assert.ok(q(app, "more-toggle"));
    gone(q(app, "diagnose-open"));
  } finally { await app.unmount(); }
});

test("自定义：自检和提醒常驻，导入收进更多", async () => {
  const app = await mountPage(base(["save", "export", "diagnose", "alerts"]));
  try {
    const tools = q(app, "tools");
    assert.ok(tools.contains(q(app, "diagnose-open")));
    assert.ok(tools.contains(q(app, "alerts-toggle")));
    gone(byText(tools, "button", "导入"), "导入不在常驻行");
    await click(q(app, "more-toggle"));
    assert.ok(byText(q(app, "more-tools"), "button", "导入"), "导入在更多里");
    assert.ok(q(app, "more-tools").contains(q(app, "auto-toggle")));
  } finally { await app.unmount(); }
});

test("全部勾成常驻：不画「更多」按钮", async () => {
  const app = await mountPage(base(ALL));
  try {
    gone(q(app, "more-toggle"), "没有更多按钮");
    gone(q(app, "more-tools"));
    for (const id of ["usage-export-open", "diagnose-open", "auto-toggle", "alerts-toggle"]) {
      assert.ok(q(app, "tools").contains(q(app, id)), id + " 常驻");
    }
    assert.ok(byText(q(app, "tools"), "button", "切换区域"));
  } finally { await app.unmount(); }
});

test("提醒常驻时，收起更多不会把提醒面板收掉", async () => {
  const app = await mountPage(base(["save", "import", "export", "alerts"]));
  try {
    await click(q(app, "alerts-toggle"));
    await click(q(app, "more-toggle"));
    await click(q(app, "more-toggle"));
    assert.ok(q(app, "alerts-card"), "常驻工具的面板不受更多影响");
  } finally { await app.unmount(); }
});

test("自定义面板：勾选后按固定顺序保存 pinned_tools", async () => {
  const saved = [];
  const app = await mountPage({ ...base(), "POST /settings": (b) => { saved.push(b); return { ok: true, msg: "ok",
    settings: { ...SETTINGS, ...b } }; } });
  try {
    await click(q(app, "more-toggle"));
    await click(q(app, "pin-open"));
    assert.ok(q(app, "pin-panel"));
    assert.equal(q(app, "pin-save").checked, true);
    assert.equal(q(app, "pin-diagnose").checked, false);
    await click(q(app, "pin-diagnose"));
    const body = saved.find((b) => b.pinned_tools);
    assert.deepEqual(body.pinned_tools, ["save", "import", "export", "diagnose"]);
    assert.ok(q(app, "tools").contains(q(app, "diagnose-open")), "勾上后马上常驻");
    await click(q(app, "pin-export"));
    assert.deepEqual(saved.filter((b) => b.pinned_tools).pop().pinned_tools, ["save", "import", "diagnose"]);
  } finally { await app.unmount(); }
});
