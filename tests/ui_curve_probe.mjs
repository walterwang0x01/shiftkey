// Usage chart probe: fake React (hooks kept per path) plus a fake backend that
// drops the query string before routing; the full url is kept in the call log.
// The chart, the legend and the table are plain functions, so most cases call
// them directly; the modal and the page go through the element expander.
import assert from "node:assert/strict";
import fs from "node:fs";

let nameSeq = 0;
const React = {
  Fragment: "Fragment",
  createElement(type, props, ...children) {
    return { type, props: props || {}, children: children.flat(Infinity).filter((v) => v !== null && v !== undefined && v !== false) };
  },
  useState(initial) {
    const c = cur, i = c.i++;
    if (!(i in c.state)) c.state[i] = initial;
    return [c.state[i], (v) => {
      c.state[i] = typeof v === "function" ? v(c.state[i]) : v;
      c.dirty = true;
    }];
  },
  useEffect(fn, deps) {
    const c = cur, i = c.i++;
    const old = c.deps[i];
    if (deps && old && deps.length === old.length && deps.every((d, k) => d === old[k])) return;
    c.deps[i] = deps;
    c.effects.push({ at: i, fn });
  },
  useCallback(fn) { return fn; },
  useRef(v) { const c = cur, i = c.i++; if (!(i in c.state)) c.state[i] = { current: v }; return c.state[i]; },
};
globalThis.window = { __kirocrew_modules: { react: React } };

// ---- fake backend ----
const calls = [];
const ts = Math.floor(Date.parse("2026-12-01T11:00:00Z") / 1000);
const ARN = (name) => "arn:aws:codewhisperer:us-east-1:123456789012:profile/" + name.toUpperCase();
const reading = (pct) => ({ used: pct * 10, limit: 1000, remaining: 1000 - pct * 10,
  percentage: pct, resets: "2026-12-15", plan: "KIRO POWER", overage_used: 0, seen_at: ts });
const account = (name) => ({
  name, note: "", email: name + ".user@example.com", region: "us-east-1",
  kiro_region: "us-east-1", kiro_label: "US us-east-1", profile: "KiroProfile-us-east-1",
  uin: "123456789012", current: name === "a", same_login: name === "a", can_relogin: true,
  duplicate_of: "", no_region: false, backup_locked: false, backup_state: "",
  login_expired: false,
});
const slot = (name, pct) => ({ name, email: name + ".user@example.com", arn: ARN(name),
  region: "us-east-1", current: name === "a", reading: reading(pct), full: false,
  level: "", overage: 0, prediction: null, overage_cost: 0, error: null });
const accounts = [account("a"), account("b")];
const slots = [slot("a", 10), slot("b", 20)];

const baseSettings = {
  threshold: 95, language: "zh", ui_lang: "zh", order: [], skip: [], pick: "order",
  update_check: false, feishu: { set: false },
};
let curveReply = { ok: true, name: "a", days: [], series: [] };
let holdCurve = false;      // 打开时 /usage-curve 的回包先不给，由用例自己放
const held = [];            // [{ days, resolve }]，按请求先后记下来
let replies = {
  "/list": { accounts, current_email: "a.user@example.com", current_region: "us-east-1",
    last_switch: null, switch_state: "ok" },
  "/running": { busy: false, sessions: [] },
  "/usage": { today: { credits: 1.5 } },
  "/credits": { available: true, used: 10, limit: 1000, percentage: 1, plan: "KIRO POWER" },
  "/crew-account": { available: true, signed_in: true },
  "/pool": { slots, enabled: true, threshold: 95, force_line: 98, status: "ok", detail: "",
    last_check: ts, pool_refreshed: ts, next: null, log: [] },
  "/settings": Object.assign({}, baseSettings),
  "/update": { current: "1.4.0" },
  "/regions": { regions: ["us-east-1", "eu-central-1"], current: "us-east-1" },
  "/diagnose": { items: [], total_seconds: 0 },
};
globalThis.fetch = (url, opt) => {
  const full = String(url);
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  const rest = full.replace("/apps/shiftkey/api", "");
  const path = rest.split("?")[0];
  const query = rest.includes("?") ? rest.slice(rest.indexOf("?") + 1) : "";
  calls.push({ path, query, url: full, body, method: (opt && opt.method) || "GET" });
  if (path === "/usage-curve") {
    if (holdCurve) {
      const days = Number(new URLSearchParams(query).get("days"));
      return new Promise((resolve) => { held.push({ days, resolve }); });
    }
    return Promise.resolve({ json: () => Promise.resolve(curveReply) });
  }
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const useSettings = (patch) => { replies = Object.assign({}, replies, { "/settings": Object.assign({}, baseSettings, patch || {}) }); };

const dist = new URL("../ui/dist/", import.meta.url);
const { t } = await import(new URL("i18n.mjs", dist));
const { CurveModal, UsageChart } = await import(new URL("curve.mjs", dist));
const { applyLanguage } = await import(new URL("i18n.mjs", dist));

// ---- element helpers ----
const tick = () => new Promise((r) => setTimeout(r, 0));
let cur = null;
const effectQueue = [];
const contexts = new Map();
const componentName = (fn) => fn.__probeName || (fn.__probeName = "fn" + (++nameSeq));

function expand(node, path) {
  if (node === null || node === undefined || typeof node === "string" || typeof node === "number") return node;
  if (Array.isArray(node)) return node.map((n, i) => expand(n, path + "/" + i));
  if (typeof node.type === "function") {
    const key = path + ":" + componentName(node.type);
    let ctx = contexts.get(key);
    if (!ctx) { ctx = { state: {}, deps: {}, effects: [], cleanups: {}, dirty: false, i: 0 }; contexts.set(key, ctx); }
    ctx.i = 0;
    cur = ctx;
    let sub;
    try { sub = node.type(Object.assign({}, node.props, { children: node.children })); } finally { cur = null; }
    if (ctx.effects.length) {
      effectQueue.push(...ctx.effects.map((entry) => ({ ctx, at: entry.at, fn: entry.fn })));
      ctx.effects = [];
    }
    return expand(sub, path + "(" + componentName(node.type) + ")");
  }
  return Object.assign({}, node, { children: expand(node.children, path + "/c") });
}

async function mount(component, props, rounds) {
  let tree = null;
  for (let i = 0; i < (rounds || 6); i++) {
    effectQueue.length = 0;
    tree = expand(React.createElement(component, props), "");
    const fx = [...effectQueue];
    for (const entry of fx) {
      // 同一个位置的 effect 重跑之前，先调上一次的清理函数，和真 React 一样
      const prev = entry.ctx.cleanups[entry.at];
      entry.ctx.cleanups[entry.at] = undefined;
      if (typeof prev === "function") prev();
      const back = entry.fn();
      entry.ctx.cleanups[entry.at] = typeof back === "function" ? back : undefined;
    }
    await tick(); await tick();
  }
  return tree;
}

function text(n, out) {
  out = out || [];
  if (n === null || n === undefined) return out;
  if (Array.isArray(n)) { n.forEach((x) => text(x, out)); return out; }
  if (typeof n === "string" || typeof n === "number") { out.push(String(n)); return out; }
  if (n.type === "style") return out;
  text(n.children, out);
  return out;
}
const textOf = (n) => text(n).join("");

function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => find(n, pred, out)); return out; }
  if (pred(node)) out.push(node);
  find(node.children, pred, out);
  return out;
}
const byType = (tree, type) => find(tree, (n) => n.type === type);
const byTestId = (tree, id) => find(tree, (n) => n.props && n.props["data-testid"] === id)[0];

const CJK = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
function assertEnglish(tree, label) {
  const all = textOf(tree);
  const hit = all.match(CJK);
  assert.ok(!hit, label + " has a CJK character "
    + (hit && hit[0].codePointAt(0).toString(16)) + " near: "
    + JSON.stringify(all.slice(Math.max(0, all.search(CJK) - 60), all.search(CJK) + 60)));
}

// ---- fixtures ----
const isoDay = (offset) => {
  const d = new Date(Date.UTC(2026, 10, 1) + offset * 86400000);
  return d.toISOString().slice(0, 10);
};
const daysOf = (n) => Array.from({ length: n }, (_, i) => isoDay(i));
const pt = (date, used, limit, pct, dayUsed) => ({ date, used, limit, pct,
  used_that_day: dayUsed === undefined ? null : dayUsed });
const seriesOf = (region, label, points) => ({ region, label, points });
const curveCalls = () => calls.filter((c) => c.path === "/usage-curve");

// 被挂住的回包：7 天和 30 天给不同的数，好看出哪一份最后留在页面上。
function curveReplyFor(days) {
  const list = Array.from({ length: days }, (_, i) => isoDay(i));
  const used = days === 30 ? 333 : 111;
  const points = list.map((date, i) => (i === list.length - 1
    ? pt(date, used, 1000, used / 10, used) : null));
  return { ok: true, name: "a", days: list, series: [seriesOf("us-east-1", "US us-east-1", points)] };
}

const release = (entry) => {
  entry.resolve({ json: () => Promise.resolve(curveReplyFor(entry.days)) });
};

function chartNode(series, days, name) {
  return UsageChart({ series, days, name: name || "a" });
}
const gridLabels = (svg) => find(svg, (n) => n.type === "text" && n.props && n.props["data-grid"])
  .map((n) => n.props["data-grid"]);
const gridLineY = (svg, value) => {
  const at = find(svg, (n) => n.type === "text" && n.props
    && n.props["data-grid"] === String(value))[0];
  assert.ok(at, "axis label " + value);
  const pair = find(svg, (n) => n.type === "line" && n.props
    && n.props.y1 === at.props.y - 3)[0];
  assert.ok(pair, "grid line for " + value);
  return Number(pair.props.y1);
};

switch (process.argv[2]) {
  case "first-request": {
    curveReply = { ok: true, name: "a b", days: daysOf(7), series: [] };
    await mount(CurveModal, { name: "a b", onClose() {} });
    const sent = curveCalls();
    assert.equal(sent.length, 1, "one request on open");
    assert.equal(sent[0].method, "GET", "the chart request is a GET");
    assert.ok(sent[0].url.endsWith("/usage-curve?name=a%20b&days=7"),
      "the name is escaped and days is 7: " + sent[0].url);
    break;
  }
  case "switch-days": {
    curveReply = { ok: true, name: "a", days: daysOf(7), series: [] };
    let tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.equal(byTestId(tree, "curve-7").props["aria-pressed"], true, "7 is pressed");
    assert.equal(byTestId(tree, "curve-30").props["aria-pressed"], false, "30 is not pressed");
    byTestId(tree, "curve-30").props.onClick();
    tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.ok(curveCalls().some((c) => c.query.includes("days=30")), "30 days requested");
    assert.equal(byTestId(tree, "curve-30").props["aria-pressed"], true, "30 is pressed now");
    assert.equal(byTestId(tree, "curve-7").props["aria-pressed"], false, "7 is not pressed");
    byTestId(tree, "curve-7").props.onClick();
    tree = await mount(CurveModal, { name: "a", onClose() {} });
    const last = curveCalls()[curveCalls().length - 1];
    assert.ok(last.query.includes("days=7"), "back to 7 days: " + last.url);
    assert.equal(byTestId(tree, "curve-7").props["aria-pressed"], true, "7 is pressed again");
    break;
  }
  case "gap": {
    const days = daysOf(5);
    const svg = chartNode([seriesOf("us-east-1", "US us-east-1", [
      pt(days[0], 100, 1000, 10, 10), pt(days[1], 200, 1000, 20, 10), null,
      pt(days[3], 300, 1000, 30, 10), pt(days[4], 400, 1000, 40, 10)])], days);
    assert.equal(byType(svg, "polyline").length, 2, "a missing day splits the line in two");
    assert.equal(byType(svg, "circle").length, 0, "no lone dots here");
    break;
  }
  case "single-dot": {
    const days = daysOf(3);
    const svg = chartNode([seriesOf("us-east-1", "US us-east-1",
      [null, pt(days[1], 100, 1000, 10, 10), null])], days);
    assert.equal(byType(svg, "polyline").length, 0, "one point is no line");
    assert.equal(byType(svg, "circle").length, 1, "one point is a dot");
    break;
  }
  case "two-regions": {
    const days = daysOf(3);
    const chart = chartNode([
      seriesOf("eu-central-1", "EU eu-central-1",
        [pt(days[0], 10, 1000, 1, 10), pt(days[1], 20, 1000, 2, 10), pt(days[2], 30, 1000, 3, 10)]),
      seriesOf("us-east-1", "US us-east-1",
        [pt(days[0], 40, 1000, 4, 40), pt(days[1], 50, 1000, 5, 10), pt(days[2], 60, 1000, 6, 10)]),
    ], days);
    const lines = byType(chart, "polyline");
    assert.equal(lines.length, 2, "two lines");
    assert.notEqual(lines[0].props.stroke, lines[1].props.stroke, "different colours");
    assert.notEqual(lines[0].props.strokeDasharray, lines[1].props.strokeDasharray,
      "different dash patterns");
    curveReply = { ok: true, name: "a", days, series: [
      seriesOf("eu-central-1", "EU eu-central-1",
        [pt(days[0], 10, 1000, 1, 10), pt(days[1], 20, 1000, 2, 10), pt(days[2], 30, 1000, 3, 10)]),
      seriesOf("us-east-1", "US us-east-1",
        [pt(days[0], 40, 1000, 4, 40), pt(days[1], 50, 1000, 5, 10), pt(days[2], 60, 1000, 6, 10)]),
    ] };
    const tree = await mount(CurveModal, { name: "a", onClose() {} });
    const legend = byTestId(tree, "curve-legend");
    assert.ok(legend, "there is a legend");
    assert.equal(textOf(legend), "EU eu-central-1US us-east-1",
      "the legend shows the labels from the backend, actual: " + textOf(legend));
    break;
  }
  case "axis": {
    const days = daysOf(2);
    const low = chartNode([seriesOf("us-east-1", "US us-east-1",
      [pt(days[0], 100, 1000, 40, 40), pt(days[1], 200, 1000, 80, 40)])], days);
    assert.equal(low.props["data-max"], "100", "80% keeps the top at 100");
    assert.deepEqual(gridLabels(low), ["0", "50", "100"], "three labelled lines");
    const high = chartNode([seriesOf("us-east-1", "US us-east-1",
      [pt(days[0], 1234, 1000, 123.4, 1234), null])], days);
    assert.equal(high.props["data-max"], "130", "123.4% lifts the top to 130");
    const hundred = gridLineY(high, 100);
    const zero = gridLineY(high, 0);
    const dot = byType(high, "circle")[0];
    assert.ok(dot, "the lone point is drawn");
    assert.ok(Number(dot.props.cy) < hundred, "the point sits above the 100% line");
    assert.ok(Number(dot.props.cy) >= 0, "the point stays inside the view box");
    assert.ok(hundred < zero, "100% sits above 0% in the view box");
    break;
  }
  case "day-labels": {
    const thirty = daysOf(30);
    const svg30 = chartNode([], thirty);
    const labels30 = find(svg30, (n) => n.type === "text" && n.props && n.props["data-day"])
      .map((n) => textOf(n));
    assert.deepEqual(labels30, [thirty[0].slice(5), thirty[14].slice(5), thirty[29].slice(5)],
      "30 days: first, 15th, last");
    const seven = daysOf(7);
    const svg7 = chartNode([], seven);
    const labels7 = find(svg7, (n) => n.type === "text" && n.props && n.props["data-day"])
      .map((n) => textOf(n));
    assert.deepEqual(labels7, [seven[0].slice(5), seven[3].slice(5), seven[6].slice(5)],
      "7 days: first, 4th, last");
    break;
  }
  case "table": {
    const days = daysOf(3);
    curveReply = { ok: true, name: "a", days, series: [seriesOf("us-east-1", "US us-east-1", [
      pt(days[0], 500, 1000, 50, 500),
      pt(days[1], 600, 1000, 60, null),
      pt(days[2], 700, 1000, 70, 100)])] };
    const tree = await mount(CurveModal, { name: "a", onClose() {} });
    const rows = byType(byTestId(tree, "curve-table"), "tr").slice(1);
    assert.equal(rows.length, 3, "one row per day");
    assert.equal(textOf(rows[0]).slice(0, 10), days[2], "newest first: " + textOf(rows[0]));
    assert.ok(textOf(rows[1]).includes("—"), "a null day use is a dash: " + textOf(rows[1]));
    const cell = t("curve.cell", { used: "500", limit: "1000", pct: "50" });
    const used = find(rows[2], (n) => n.type === "td")[3];
    assert.equal(textOf(used), cell, "the used cell matches t(curve.cell)");
    break;
  }
  case "empty": {
    curveReply = { ok: true, name: "a", days: daysOf(7), series: [] };
    const tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.equal(byType(tree, "svg").filter((n) => n.props.className !== "kf-ico").length, 0, "no chart without records");
    assert.ok(byTestId(tree, "curve-empty"), "the empty note is shown");
    assert.equal(textOf(byTestId(tree, "curve-empty")), t("curve.empty"));
    break;
  }
  case "error": {
    curveReply = { ok: false, msg: "X" };
    const tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.equal(byType(tree, "svg").filter((n) => n.props.className !== "kf-ico").length, 0, "no chart on failure");
    assert.ok(textOf(tree).includes("X"), "the message from the backend is shown");
    break;
  }
  case "note": {
    curveReply = { ok: true, name: "a", days: daysOf(2), series: [seriesOf("us-east-1",
      "US us-east-1", [pt(daysOf(2)[0], 10, 1000, 1, 10), pt(daysOf(2)[1], 20, 1000, 2, 10)])] };
    const withData = await mount(CurveModal, { name: "a", onClose() {} });
    assert.ok(textOf(withData).includes(t("curve.note")), "the note is there with data");
    curveReply = { ok: true, name: "a", days: daysOf(2), series: [] };
    const withoutData = await mount(CurveModal, { name: "a", onClose() {} });
    assert.ok(textOf(withoutData).includes(t("curve.note")), "and without data");
    break;
  }
  case "null-pct": {
    const days = daysOf(5);
    const points = [
      pt(days[0], 100, 1000, 10, 10),
      pt(days[1], 200, 1000, 20, 10),
      pt(days[2], 10, 0, null, 10),
      pt(days[3], 300, 1000, 30, 10),
      pt(days[4], 400, 1000, 40, 10)];
    const chart = chartNode([seriesOf("us-east-1", "US us-east-1", points)], days);
    assert.equal(byType(chart, "polyline").length, 2, "the null percentage day breaks the line");
    curveReply = { ok: true, name: "a", days, series: [seriesOf("us-east-1", "US us-east-1", points)] };
    const tree = await mount(CurveModal, { name: "a", onClose() {} });
    const rows = byType(byTestId(tree, "curve-table"), "tr").slice(1);
    const nullRow = rows[2];
    const plain = t("curve.cell_plain", { used: "10", limit: "0" });
    const used = find(nullRow, (n) => n.type === "td")[3];
    assert.equal(textOf(used), plain, "the plain cell matches t(curve.cell_plain)");
    assert.ok(!textOf(used).includes("null"), "no null in the table");
    break;
  }
  case "menu": {
    const { Page } = await import(new URL("page.mjs", dist));
    curveReply = { ok: true, name: "a", days: daysOf(7), series: [] };
    let tree = await mount(Page, {}, 6);
    const row = find(tree, (n) => n.props && n.props["data-account"] === "a")[0];
    assert.ok(row, "the account row is there");
    find(row, (n) => n.props && n.props["data-testid"] === "account-menu")[0].props.onClick();
    tree = await mount(Page, {}, 6);
    const item = byTestId(tree, "curve-mi");
    assert.ok(item, "the menu has the chart item");
    assert.equal(textOf(item), t("curve.menu"), "the item text");
    item.props.onClick();
    tree = await mount(Page, {}, 6);
    const title = find(tree, (n) => n.type === "h3")[0];
    assert.equal(textOf(title), t("curve.title", { name: "a" }), "the modal title");
    byTestId(tree, "curve-close").props.onClick();
    tree = await mount(Page, {}, 6);
    assert.ok(!byTestId(tree, "curve-close"), "close hides the modal");
    break;
  }
  case "english": {
    const { Page } = await import(new URL("page.mjs", dist));
    useSettings({ language: "en", ui_lang: "en" });
    applyLanguage("en");
    curveReply = { ok: true, name: "a", days: daysOf(3), series: [
      seriesOf("eu-central-1", "EU eu-central-1", [pt(daysOf(3)[0], 10, 1000, 1, 10),
        pt(daysOf(3)[1], 20, 1000, 2, 10), pt(daysOf(3)[2], 30, 1000, 3, 10)]),
      seriesOf("us-east-1", "US us-east-1", [pt(daysOf(3)[0], 40, 0, null, 40),
        pt(daysOf(3)[1], 50, 1000, 5, 10), null])] };
    let tree = await mount(Page, {}, 6);
    const row = find(tree, (n) => n.props && n.props["data-account"] === "a")[0];
    find(row, (n) => n.props && n.props["data-testid"] === "account-menu")[0].props.onClick();
    tree = await mount(Page, {}, 6);
    byTestId(tree, "curve-mi").props.onClick();
    tree = await mount(Page, {}, 6);
    assert.ok(byTestId(tree, "curve-close"), "the modal is open");
    assert.ok(byType(tree, "svg").filter((n) => n.props.className !== "kf-ico").length > 0, "the chart is drawn");
    assertEnglish(tree, "the English page with the chart open");
    break;
  }
  case "source": {
    const file = new URL("../ui/dist/curve.mjs", import.meta.url);
    const src = fs.readFileSync(file, "utf8");
    const lines = src.split("\n");
    assert.ok(lines.length <= 300, "curve.mjs is at most 300 lines, has " + lines.length);
    assert.ok(!CJK.test(src), "curve.mjs has no Hanzi or CJK punctuation");
    assert.ok(!/#[0-9a-fA-F]{3,8}\b/.test(src), "no hex colours");
    const colors = [...src.matchAll(/var\((--[a-z-]+)\)/g)].map((m) => m[1]);
    const allowed = new Set(["--accent", "--warn", "--ok", "--muted", "--border",
      "--card", "--text", "--danger", "--accent-subtle", "--bg-hover", "--bg-accent"]);
    colors.forEach((name) => assert.ok(allowed.has(name), "colour " + name + " is allowed"));
    assert.ok(colors.length > 0, "the chart uses the theme colours");
    const imports = [...src.matchAll(/from\s+"([^"]+)"/g)].map((m) => m[1]);
    imports.forEach((from) => assert.ok(from === "./core.mjs" || from === "./i18n.mjs",
      "import " + from + " is allowed"));
    break;
  }
  case "late-reply": {
    holdCurve = true;
    let tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.equal(held.length, 1, "the 7 day request is waiting");
    assert.equal(held[0].days, 7, "the first request asks for 7 days");
    byTestId(tree, "curve-30").props.onClick();
    tree = await mount(CurveModal, { name: "a", onClose() {} });
    assert.equal(held.length, 2, "the 30 day request is waiting too");
    assert.equal(held[1].days, 30, "the second request asks for 30 days");
    const seven = held[0], thirty = held[1];
    // 先放 30 天的回包，再放 7 天那份晚到的旧回包
    release(thirty);
    tree = await mount(CurveModal, { name: "a", onClose() {} });
    release(seven);
    tree = await mount(CurveModal, { name: "a", onClose() {} }, 8);
    holdCurve = false;
    const rows = byType(byTestId(tree, "curve-table"), "tr").slice(1);
    const table = textOf(byTestId(tree, "curve-table"));
    assert.equal(rows.length, 30, "the table shows the 30 day range, got " + rows.length);
    assert.ok(table.includes("333"), "the 30 day reading stays: " + table.slice(0, 120));
    assert.ok(!table.includes("111"), "the late 7 day reading is dropped");
    assert.equal(byTestId(tree, "curve-30").props["aria-pressed"], true, "30 is pressed");
    assert.equal(byTestId(tree, "curve-7").props["aria-pressed"], false, "7 is not pressed");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

console.log("curve probe passed: " + process.argv[2]);
process.exit(0);
