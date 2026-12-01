import assert from "node:assert/strict";

const React = {
  Fragment: "Fragment",
  createElement(type, props, ...children) {
    return { type, props: props || {}, children: children.flat(Infinity).filter((v) => v !== null && v !== undefined && v !== false) };
  },
  useState(initial) { return [initial, () => {}]; },
  useEffect() {},
  useCallback(fn) { return fn; },
  useRef(value) { return { current: value }; },
};
globalThis.window = { __kirocrew_modules: { react: React } };

const dist = new URL("../ui/dist/", import.meta.url);
const { poolCounts, NextCard, PoolLine } = await import(new URL("cards.mjs", dist));
const { SlotCell } = await import(new URL("table.mjs", dist));
const { h } = await import(new URL("core.mjs", dist));
const { fmtN, poolReady, isNoKiro } = await import(new URL("format.mjs", dist));

function text(node) {
  if (node === null || node === undefined) return "";
  if (Array.isArray(node)) return node.map(text).join("");
  if (typeof node === "string" || typeof node === "number") return String(node);
  return text(node.children);
}

function hasClass(node, name) {
  if (!node || typeof node !== "object") return false;
  if (Array.isArray(node)) return node.some((item) => hasClass(item, name));
  if (String((node.props && node.props.className) || "").split(" ").includes(name)) return true;
  return hasClass(node.children, name);
}

const account = {
  name: "test.user", email: "test.user@example.com", current: false, same_login: false,
  duplicate_of: "", no_region: false, login_expired: false,
};

const reading = (percentage) => ({
  used: percentage * 10, limit: 1000, remaining: Math.max(0, 1000 - percentage * 10),
  percentage, resets: "2026-12-01", plan: "KIRO POWER", overage: "disabled",
  overage_used: 0, seen_at: 1764558000,
});

function slot(level, overage = 0, hasReading = true) {
  return { name: "test.user", arn: "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA",
    level, overage, reading: hasReading ? reading(level === "near" ? 98 : 50) : null };
}

switch (process.argv[2]) {
  case "pool": {
    const counts = poolCounts([
      slot("", 0),
      slot("near", 0),
      slot("full", 0),
      slot("over", 0),
      slot("over", 153),
      slot("", 0, false),
    ]);
    assert.deepEqual(counts, { usable: 1, near: 1, usedUp: 2, over: 1, unread: 1, noKiro: 0 });
    break;
  }
  case "grid": {
    const fullSlot = { ...slot("full"), reading: reading(100) };
    const full = SlotCell({ account, region: "us", slot: fullSlot, busy: false, onSwitch: () => {} });
    assert.equal(full.type, "div");
    assert.ok(!text(full).includes("切换"));
    assert.equal(full.props.title, "这格已用完，切过去也用不了");
    assert.ok(hasClass(full, "kf-mini-bar"));

    const overageSlot = slot("over", 0);
    const overage = SlotCell({ account, region: "us", slot: overageSlot, busy: false, onSwitch: () => {} });
    assert.equal(overage.type, "button");
    assert.ok(text(overage).includes("切换"));
    assert.ok(hasClass(overage, "kf-mini-bar"));
    break;
  }
  case "number": {
    assert.equal(fmtN(9830.59), "9,831");
    assert.equal(fmtN(169.41), "169");
    break;
  }
  case "ready": {
    assert.equal(poolReady({ slots: [] }), true, "带 slots 数组算到了");
    assert.equal(poolReady({ slots: [{ name: "test.user" }] }), true, "没有 enabled 也要算到了");
    assert.equal(poolReady(null), false, "null 不算");
    assert.equal(poolReady({}), false, "空对象不算");
    assert.equal(poolReady({ enabled: true }), false, "只有 enabled 不算");
    assert.equal(poolReady({ slots: "x" }), false, "slots 不是数组不算");
    break;
  }
  case "nokiro": {
    const err = (kind) => ({ kind, text: "x" });
    const dead = { ...slot("", 0, false), error: err("no_kiro") };
    // 正常：没开通的格不能点，灰色，title 固定
    const cell = SlotCell({ account, region: "us", slot: dead, busy: false, onSwitch: () => {} });
    assert.equal(cell.type, "div");
    assert.equal(text(cell), "没开通 Kiro");
    assert.ok(hasClass(cell, "blocked"));
    assert.equal(cell.props.title, "Kiro 说这个账号现在没开通 Kiro，切过去也用不了。去 Kiro 网站看看订阅。");
    // 出错：别的错误还是「还没读到」，能点
    const other = { ...slot("", 0, false), error: err("network") };
    const o = SlotCell({ account, region: "us", slot: other, busy: false, onSwitch: () => {} });
    assert.equal(o.type, "button");
    assert.ok(text(o).includes("还没读到"));
    // 边界：只看 kind，文字写成没开通但 kind 不对不算；没有 error 也不算
    assert.equal(isNoKiro({ error: { kind: "other", text: "没开通 Kiro" } }), false);
    assert.equal(isNoKiro({ error: { text: "没开通 Kiro" } }), false);
    assert.equal(isNoKiro({}), false);
    assert.equal(isNoKiro(null), false);
    // 汇总：单独计数，不进还没读到
    const counts = poolCounts([dead, dead, other, slot("", 0)]);
    assert.equal(counts.noKiro, 2);
    assert.equal(counts.unread, 1);
    assert.equal(counts.usable, 1);
    const line = PoolLine({ poolView: null, slots: [dead, other], today: null, poolBusy: false, onRefresh() {} });
    assert.ok(text(line).includes("没开通 1"));
    assert.ok(text(line).includes("还没读到 1"));
    const only = PoolLine({ poolView: null, slots: [dead], today: null, poolBusy: false, onRefresh() {} });
    assert.ok(!text(only).includes("还没读到"));
    break;
  }
  case "nextbar": {
    const find = (node, id) => {
      if (!node || typeof node !== "object") return null;
      if (Array.isArray(node)) { for (const n of node) { const f = find(n, id); if (f) return f; } return null; }
      if (node.props && node.props["data-testid"] === id) return node;
      return find(node.children, id);
    };
    const near = { ...slot("near"), name: "x", reading: reading(98) };
    const card = NextCard({ next: near, busy: false, onSwitch() {} });
    assert.ok(hasClass(card, "level-near"));
    const bar = find(card, "next-bar");
    assert.ok(bar);
    assert.equal(bar.children[0].props.style.width, "98%");
    // 没读数：没有进度条；没有下一格：也没有
    assert.equal(find(NextCard({ next: { ...slot("", 0, false), name: "x" }, busy: false, onSwitch() {} }), "next-bar"), null);
    assert.equal(find(NextCard({ next: null, busy: false, onSwitch() {} }), "next-bar"), null);
    // 边界：超过 100 画满
    const big = NextCard({ next: { ...slot("over"), name: "x", reading: reading(130) }, busy: false, onSwitch() {} });
    assert.equal(find(big, "next-bar").children[0].props.style.width, "100%");
    break;
  }
  default:
    throw new Error("unknown probe: " + process.argv[2]);
}

console.log("ui display probe passed: " + process.argv[2]);
