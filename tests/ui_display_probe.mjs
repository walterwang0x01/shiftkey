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
const { poolCounts, NextCard, PoolLine, Ring } = await import(new URL("cards.mjs", dist));
const { SlotCell } = await import(new URL("table.mjs", dist));
const { h } = await import(new URL("core.mjs", dist));
const { fmtN, poolReady, isNoKiro, predictionText } = await import(new URL("format.mjs", dist));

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
    assert.equal(Ring(bar.props).props["aria-valuenow"], 98);
    const fillOf = (node) => {
      const ring = Ring(node.props);
      const walk = (n) => {
        if (!n || typeof n !== "object") return null;
        if (Array.isArray(n)) { for (const x of n) { const f = walk(x); if (f) return f; } return null; }
        if (n.props && n.props.className === "kf-ring-fill") return n;
        return walk(n.children);
      };
      return walk(ring);
    };
    const len = 2 * Math.PI * 46;
    assert.ok(Math.abs(fillOf(bar).props.strokeDashoffset - len * 0.02) < 1e-6, "已用 98%：环填 98%");
    // 没读数：没有进度条；没有下一格：也没有
    assert.equal(find(NextCard({ next: { ...slot("", 0, false), name: "x" }, busy: false, onSwitch() {} }), "next-bar"), null);
    assert.equal(find(NextCard({ next: null, busy: false, onSwitch() {} }), "next-bar"), null);
    // 边界：超过 100 画满
    const big = NextCard({ next: { ...slot("over"), name: "x", reading: reading(130) }, busy: false, onSwitch() {} });
    assert.equal(Ring(find(big, "next-bar").props).props["aria-valuenow"], 100);
    assert.equal(fillOf(find(big, "next-bar")).props.strokeDashoffset, 0);
    break;
  }

    case "lang": {
    const { ZH } = await import(new URL("i18n-zh.mjs", dist));
    const { EN } = await import(new URL("i18n-en.mjs", dist));
    const zk = Object.keys(ZH), ek = Object.keys(EN);
    assert.equal(zk.length, ek.length, `键数量不同 zh=${zk.length} en=${ek.length}`);
    const onlyZ = zk.filter((k) => !(k in EN));
    const onlyE = ek.filter((k) => !(k in ZH));
    assert.deepEqual(onlyZ, [], "只有中文有的键: " + onlyZ);
    assert.deepEqual(onlyE, [], "只有英文有的键: " + onlyE);
    const paramRe = /\{(\w+)\}/g;
    for (const k of zk) {
      const zp = new Set([...ZH[k].matchAll(paramRe)].map((m) => m[1]));
      const ep = new Set([...EN[k].matchAll(paramRe)].map((m) => m[1]));
      assert.deepEqual([...ep].sort(), [...zp].sort(), `键 ${k} 的参数不一致`);
      assert.doesNotMatch(EN[k], /[\u4e00-\u9fff]/, `键 ${k} 的英文里还有汉字: ${EN[k]}`);
    }
    // 中文关键文案与 1.1.0 原文逐字一致
    for (const [k, expect] of [
      ["p032", "管理你的 Kiro 登录，随时切换账号和区域"],
      ["p065", "把飞书群机器人的地址填进来，提醒会同时发到群里。地址就是钥匙，谁拿到都能往你的群里发消息。机器人设了关键词的话，关键词用 ShiftKey。"],
      ["xc15", "自动切换关着，到 {line}% 也不会自己切"],
      ["xp08", "每 10 分钟读一次额度。某一格到 {line}%、用完或开始超额时，在 Kiro Crew 右上角的铃铛里提醒你；推送不出去时改用系统通知。"],
      ["c090", "切过去"],
      ["t135", "已保存的账号 "],
    ]) {
      assert.equal(ZH[k], expect, `键 ${k} 的中文和 1.1.0 原文不一致`);
    }
    console.log("lang-ok");
    break;
  }
  case "prediction": {
    const { applyLanguage } = await import(new URL("i18n.mjs", dist));
    const nowSec = Math.floor(Date.now() / 1000);
    const p = { status: "estimate", estimate_at: nowSec + 3600, seconds_remaining: 3600,
      line: 90, window_hours: 2, used_24h: 100 };
    applyLanguage("zh");
    const zhText = predictionText(p);
    assert.ok(zhText.includes("按最近 2 小时的速度"), zhText);
    assert.ok(zhText.includes("到 90%"), zhText);
    applyLanguage("en");
    const enText = predictionText(p);
    assert.ok(enText.includes("2"), enText);
    assert.ok(enText.includes("90"), enText);
    assert.doesNotMatch(enText, /[\u4e00-\u9fff]/, enText);
    break;
  }
  default:
    throw new Error("unknown probe: " + process.argv[2]);
}

console.log("ui display probe passed: " + process.argv[2]);
