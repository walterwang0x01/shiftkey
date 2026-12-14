import { test, mock } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, choose, tick, seq, gone, txt, openMore } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";

const CURVE = { ok: true, days: ["2026-12-12", "2026-12-13"], series: [
  { label: "美国", points: [null, { used: 300, limit: 1000, pct: 30, used_that_day: 50 }] },
] };

async function openCurve(app) {
  await click(app.container.querySelector('[data-testid="account-menu"]'));
  await click(app.container.querySelector('[data-testid="curve-mi"]'));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "额度曲线弹窗应出现");
  return modal;
}

const base = { "GET /list": LIST, "GET /pool": POOL };

test("用量导出成功：选上个月，请求带 range，显示行数和路径", async () => {
  const app = await mountPage({
    "POST /usage-export": { ok: true, rows: 12, path: "/Users/me/Downloads/usage.csv" },
  });
  try {
    await openMore(app);
    await click(app.container.querySelector('[data-testid="usage-export-open"]'));
    await choose(app.container.querySelector('[data-testid="usage-export-range"]'), "last_month");
    await click(byText(app.container.querySelector(".kf-modal"), "button", "导出"));
    const post = app.calls.find((c) => c.method === "POST" && c.path === "/usage-export");
    assert.deepEqual(post.body, { range: "last_month" });
    assert.match(txt(app.container.querySelector(".kf-modal")), /已导出 12 行。文件路径：/);
    assert.equal(txt(app.container.querySelector('[data-testid="usage-export-path"]')),
      "/Users/me/Downloads/usage.csv");
  } finally { await app.unmount(); }
});

test("用量导出失败：显示后端的错误文字", async () => {
  const app = await mountPage({
    "POST /usage-export": { ok: false, msg: "导出失败" },
  });
  try {
    await openMore(app);
    await click(app.container.querySelector('[data-testid="usage-export-open"]'));
    await click(byText(app.container.querySelector(".kf-modal"), "button", "导出"));
    assert.equal(txt(app.container.querySelector(".kf-modal .kf-err")), "导出失败");
  } finally { await app.unmount(); }
});

test("额度曲线成功：显示表格里的数，点 30 天会按 30 天重新读", async () => {
  const app = await mountPage({ ...base, "GET /usage-curve": CURVE });
  try {
    const modal = await openCurve(app);
    const table = modal.querySelector('[data-testid="curve-table"]');
    assert.ok(table);
    assert.match(table.textContent, /300 \/ 1000（30%）/);
    assert.match(table.textContent, /2026-12-13/);
    const first = app.calls.find((c) => c.path.startsWith("/usage-curve"));
    assert.equal(first.path, "/usage-curve?name=alice&days=7");
    await click(modal.querySelector('[data-testid="curve-30"]'));
    assert.ok(app.calls.some((c) => c.path === "/usage-curve?name=alice&days=30"));
  } finally { await app.unmount(); }
});

test("额度曲线失败：显示后端的错误文字，没有表格", async () => {
  const app = await mountPage({ ...base, "GET /usage-curve": { ok: false, msg: "读不到额度" } });
  try {
    const modal = await openCurve(app);
    assert.equal(txt(modal.querySelector('[data-testid="curve-error"]')), "读不到额度");
    gone(modal.querySelector('[data-testid="curve-table"]'));
  } finally { await app.unmount(); }
});

test("额度曲线没有记录：显示「这段时间还没有记录」", async () => {
  const app = await mountPage({ ...base,
    "GET /usage-curve": { ok: true, days: ["2026-12-13"], series: [{ label: "美国", points: [null] }] } });
  try {
    const modal = await openCurve(app);
    assert.equal(txt(modal.querySelector('[data-testid="curve-empty"]')), "这段时间还没有记录");
  } finally { await app.unmount(); }
});

test("额度刷新轮询：刷新中每 2 秒查一次，查到完成后按钮恢复", async () => {
  mock.timers.enable({ apis: ["setInterval", "setTimeout"] });
  const app = await mountPage({
    ...base,
    "GET /pool": seq(
      { ...POOL, pool_refreshing: true },
      { ...POOL, pool_refreshing: true },
      { ...POOL, pool_refreshing: false },
    ),
  });
  try {
    const btn = () => app.container.querySelector('[data-testid="pool-refresh"]');
    assert.equal(txt(btn()), "刷新中…");
    assert.equal(app.calls.filter((c) => c.path === "/pool").length, 1);
    await tick(mock, 2000);
    assert.equal(app.calls.filter((c) => c.path === "/pool").length, 2);
    assert.equal(txt(btn()), "刷新中…");
    await tick(mock, 2000);
    assert.equal(app.calls.filter((c) => c.path === "/pool").length, 3);
    assert.equal(txt(btn()), "刷新");
  } finally { await app.unmount(); mock.timers.reset(); }
});
