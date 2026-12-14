// 账号表的搜索和筛选：6 个账号时才出现筛选栏（见 ui/dist/table.mjs）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, type, gone, txt } from "./harness.mjs";

const arn = (n) => `arn:aws:codewhisperer:us-east-1:111111111111:profile/${n}`;
const acct = (name, extra = {}) => ({ name, email: `${name}@corp.example.com`, current: false, ...extra });
const slot = (name, pct, level = "ok") => ({ name, arn: arn(name.toUpperCase()), current: false, level,
  reading: { used: pct * 10, limit: 1000, percentage: pct, remaining: 1000 - pct * 10, seen_at: 1700000000 } });

// a1~a4 有额度；a5 登录过期；a6 超额。所以：全部 6、有额度 4、要处理 2。
const LIST6 = {
  accounts: [acct("a1", { current: true }), acct("a2"), acct("a3", { email: "chen@other.example.com" }),
    acct("a4"), acct("a5", { login_expired: true }), acct("a6")],
  current_email: "a1@corp.example.com", current_region: "us-east-1",
};
const POOL6 = {
  slots: [slot("a1", 10), slot("a2", 20), slot("a3", 30), slot("a4", 40), slot("a5", 10), slot("a6", 100, "over")],
  enabled: false, pool_refreshing: false,
};
const base = { "GET /list": LIST6, "GET /pool": POOL6 };

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const names = (app) => [...app.container.querySelectorAll('[data-testid="account-row"]')]
  .map((r) => r.getAttribute("data-account"));

test("账号少于 6 个：不显示筛选栏", async () => {
  const app = await mountPage({
    "GET /list": { ...LIST6, accounts: LIST6.accounts.slice(0, 5) }, "GET /pool": POOL6,
  });
  try {
    gone(q(app, "account-filters"));
    assert.equal(names(app).length, 5);
  } finally { await app.unmount(); }
});

test("6 个账号：显示筛选栏，三个按钮带数量（全部 6 / 有额度 4 / 要处理 2）", async () => {
  const app = await mountPage(base);
  try {
    assert.ok(q(app, "account-filters"));
    assert.equal(txt(q(app, "filter-all")), "全部 6");
    assert.equal(txt(q(app, "filter-usable")), "有额度 4");
    assert.equal(txt(q(app, "filter-attention")), "要处理 2");
    assert.deepEqual(names(app), ["a1", "a2", "a3", "a4", "a5", "a6"]);
  } finally { await app.unmount(); }
});

test("搜名字：输入 a3 只剩 a3；按邮箱搜 chen 也找到 a3；大小写和首尾空格不影响", async () => {
  const app = await mountPage(base);
  try {
    await type(q(app, "account-search"), "A3");
    assert.deepEqual(names(app), ["a3"]);
    await type(q(app, "account-search"), "  chen ");
    assert.deepEqual(names(app), ["a3"]);
    await type(q(app, "account-search"), "corp.example");
    assert.equal(names(app).length, 5, "a3 的邮箱是 other.example.com，不含 corp");
    assert.ok(!names(app).includes("a3"));
  } finally { await app.unmount(); }
});

test("搜不到：表里显示「没有符合筛选的账号」；清空搜索框后全部回来", async () => {
  const app = await mountPage(base);
  try {
    await type(q(app, "account-search"), "nobody");
    assert.deepEqual(names(app), []);
    assert.match(txt(q(app, "accounts-table")), /没有符合筛选的账号/);
    await type(q(app, "account-search"), "");
    assert.equal(names(app).length, 6);
  } finally { await app.unmount(); }
});

test("点「有额度」：只剩 a1~a4；点「要处理」：只剩 a5 和 a6；点「全部」恢复", async () => {
  const app = await mountPage(base);
  try {
    await click(q(app, "filter-usable"));
    assert.deepEqual(names(app), ["a1", "a2", "a3", "a4"]);
    await click(q(app, "filter-attention"));
    assert.deepEqual(names(app), ["a5", "a6"]);
    await click(q(app, "filter-all"));
    assert.equal(names(app).length, 6);
  } finally { await app.unmount(); }
});

test("筛选和搜索一起用：「有额度」加搜 a2 只剩 a2；「要处理」加搜 a2 没有结果", async () => {
  const app = await mountPage(base);
  try {
    await click(q(app, "filter-usable"));
    await type(q(app, "account-search"), "a2");
    assert.deepEqual(names(app), ["a2"]);
    await click(q(app, "filter-attention"));
    assert.deepEqual(names(app), []);
    assert.match(txt(q(app, "accounts-table")), /没有符合筛选的账号/);
  } finally { await app.unmount(); }
});

test("筛选后账号变少：筛选栏不消失（否则没法点回「全部」）", async () => {
  const app = await mountPage(base);
  try {
    await click(q(app, "filter-attention"));
    assert.ok(q(app, "account-filters"));
    assert.equal(names(app).length, 2);
    assert.equal(txt(q(app, "filter-all")), "全部 6", "数量不随筛选变");
  } finally { await app.unmount(); }
});
