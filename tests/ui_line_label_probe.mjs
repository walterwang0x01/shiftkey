// 切换线显示探针：卡片按实际生效的线写、还差多少、接近总额的黄字、自动切换开着时不写「先问你」。
// 只看显示；切换逻辑不在这里。假 React，直接调组件函数。
import assert from "node:assert/strict";

const React = {
  Fragment: "Fragment",
  createElement(type, props, ...children) {
    return { type, props: props || {}, children: children.flat(Infinity).filter((v) => v !== null && v !== undefined && v !== false) };
  },
  useState(initial) { return [initial, () => {}]; },
  useEffect() {},
  useCallback(fn) { return fn; },
  useRef(v) { return { current: v }; },
};
globalThis.window = { __kirocrew_modules: { react: React } };

const dist = new URL("../ui/dist/", import.meta.url);
const { NextCard, ReminderLines } = await import(new URL("cards.mjs", dist));
const { AmountLine } = await import(new URL("amount-line.mjs", dist));
const { predictionText } = await import(new URL("format.mjs", dist));
const { applyLanguage } = await import(new URL("i18n.mjs", dist));

function text(n) {
  if (n === null || n === undefined) return "";
  if (Array.isArray(n)) return n.map(text).join("");
  if (typeof n === "string" || typeof n === "number") return String(n);
  return text(n.children);
}
function byId(node, id, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => byId(n, id, out)); return out; }
  if (node.props && node.props["data-testid"] === id) out.push(node);
  byId(node.children, id, out);
  return out;
}
const one = (tree, id) => byId(tree, id)[0];

const cur = (used, limit, pct) => ({ reading: { used, limit, percentage: pct, remaining: limit - used } });
const next = { name: "b", arn: "x/B", reading: { used: 100, limit: 10000, percentage: 1, remaining: 9900 }, switch_at: 90 };
const card = (extra) => NextCard(Object.assign({ next, enabled: true, threshold: 90, busy: false,
  onSwitch() {}, amount: null, current: cur(9800, 10000, 98) }, extra));

switch (process.argv[2]) {
  case "line-amount": {
    applyLanguage("zh");
    assert.equal(text(one(card({ amount: 10000 }), "next-line")), "自动切换开着，用到 10,000 会切到这里");
    assert.ok(!text(one(card({ amount: 10000 }), "next-line")).includes("90%"), "不再写 90%");
    assert.equal(text(one(card({ amount: 8000 }), "next-line")), "自动切换开着，用到 8,000 会切到这里", "数字取真实设置");
    applyLanguage("en");
    assert.equal(text(one(card({ amount: 10000 }), "next-line")),
      "Automatic switching is on; at 10,000 used it switches here");
    break;
  }
  case "line-percent": {
    applyLanguage("zh");
    assert.equal(text(one(card({}), "next-line")), "自动切换开着，到 90% 会切到这里");
    applyLanguage("en");
    assert.equal(text(one(card({}), "next-line")), "Automatic switching is on; at 90% it switches here");
    break;
  }
  case "gap": {
    applyLanguage("zh");
    assert.equal(text(one(card({ amount: 10000, current: cur(9980, 10000, 99.8) }), "next-gap")), "还差 20");
    assert.equal(text(one(card({ current: cur(8000, 10000, 80) }), "next-gap")), "还差 10%");
    applyLanguage("en");
    assert.equal(text(one(card({ amount: 10000, current: cur(9980, 10000, 99.8) }), "next-gap")), "20 to go");
    break;
  }
  case "gap-unreadable": {
    applyLanguage("zh");
    assert.ok(!one(card({ amount: 10000, current: null }), "next-gap"), "没当前格就不显示");
    assert.ok(!one(card({ amount: 10000, current: { reading: {} } }), "next-gap"), "读不到已用量就不显示");
    assert.ok(!one(card({ current: { reading: { used: 5 } } }), "next-gap"), "百分比读不到就不显示");
    break;
  }
  case "near-total": {
    applyLanguage("zh");
    const warn = one(card({ amount: 10000 }), "line-near-total");
    assert.equal(text(warn), "这条线接近或等于总额，每 10 分钟才查一次，可能来不及切就用完");
    assert.ok(one(card({ amount: 9500 }), "line-near-total"), "刚好 95% 也提示");
    assert.ok(!one(card({ amount: 9400 }), "line-near-total"), "低于 95% 不提示");
    assert.ok(!one(card({}), "line-near-total"), "没设固定用量线不提示");
    applyLanguage("en");
    assert.ok(text(one(card({ amount: 10000 }), "line-near-total")).startsWith("This line is at or near the total"));
    break;
  }
  case "near-total-settings": {
    applyLanguage("zh");
    const slots = [{ reading: { limit: 10000 } }];
    const hint = (amount, s) => one(AmountLine({ cfg: { threshold_amount: amount }, save() {}, slots: s }),
      "amount-line-near-total");
    assert.ok(hint(10000, slots), "等于总额，设置页提示");
    assert.ok(!hint(5000, slots), "不接近不提示");
    assert.ok(!hint(null, slots), "没设不提示");
    assert.ok(!hint(10000, [{ reading: null }]), "读不到额度不提示");
    break;
  }
  case "forecast-amount": {
    const p = { status: "estimate", estimate_at: 1800000000, seconds_remaining: 7200, window_hours: 2, line: 95 };
    applyLanguage("zh");
    assert.match(predictionText({ ...p, amount: 10000 }), /约 .* 用到 10,000（还有 2 小时）/);
    assert.ok(!/95%/.test(predictionText({ ...p, amount: 10000 })), "固定线不写百分比");
    assert.match(predictionText(p), /到 95%（还有/, "没设固定线：原文");
    applyLanguage("en");
    assert.match(predictionText({ ...p, amount: 10000 }), /to reach 10,000 used \(/);
    assert.match(predictionText(p), /to 95% \(/);
    break;
  }
  case "busy-suffix": {
    const props = (auto) => ({ accounts: [], slots: [], poolView: null,
      running: { busy: true, reason: "r", sessions: [] }, drift: null, auto, onRelogin() {}, onAttention() {} });
    const busy = (auto) => text(one(ReminderLines(props(auto)), "running-reminder"));
    applyLanguage("zh");
    assert.equal(busy({ enabled: true }), "r", "自动切换开着：不写先问你");
    assert.equal(busy({ enabled: false }), "r，切换前会先问你", "没开自动：手动切换才会问，照旧");
    assert.equal(busy(null), "r，切换前会先问你");
    break;
  }
  default:
    throw new Error("未知用例：" + process.argv[2]);
}
console.log("line label probe passed: " + process.argv[2]);
process.exit(0);
