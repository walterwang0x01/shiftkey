// Usage chart of one account: a hand drawn SVG line chart plus a daily table.
// The chart function is pure: it takes the series and the days and returns SVG
// nodes. All words come from the i18n tables; this file has no copy of its own.
import { t } from "./i18n.mjs";
import { h, Btn, Modal, api, useState, useEffect } from "./core.mjs";

// One colour and one dash pattern per line, so lines differ without colour too.
const COLORS = ["var(--accent)", "var(--warn)", "var(--ok)", "var(--text-muted)"];
const DASHES = ["", "6 4", "3 3", "9 3 2 3"];

const WIDTH = 600;
const HEIGHT = 240;
const LEFT = 40;
const RIGHT = 12;
const TOP = 14;
const BOTTOM = 28;
const PLOT_W = WIDTH - LEFT - RIGHT;
const PLOT_H = HEIGHT - TOP - BOTTOM;

// 1000 stays "1000", 12.5 stays "12.5"; never a trailing ".0".
function num(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "";
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 10) / 10);
}

// Days that can be drawn: a day without a reading, or with no percentage
// (limit not above zero), breaks the line just like a missing day.
function drawable(series) {
  const out = [];
  series.points.forEach((point, index) => {
    if (point && typeof point.pct === "number") out.push({ index, pct: point.pct });
    else out.push(null);
  });
  return out;
}

function runs(series) {
  const out = [];
  let run = [];
  drawable(series).forEach((cell) => {
    if (cell) run.push(cell);
    else {
      if (run.length) out.push(run);
      run = [];
    }
  });
  if (run.length) out.push(run);
  return out;
}

function topOf(series) {
  let peak = 0;
  series.forEach((item) => {
    drawable(item).forEach((cell) => { if (cell) peak = Math.max(peak, cell.pct); });
  });
  return Math.max(100, Math.ceil(peak / 10) * 10);
}

function xAt(index, days) {
  if (days.length < 2) return LEFT + PLOT_W / 2;
  return LEFT + (PLOT_W * index) / (days.length - 1);
}

function yAt(pct, top) {
  return TOP + PLOT_H * (1 - pct / top);
}

function grid(top) {
  return [0, 50, 100].map((value) => {
    const y = yAt(value, top);
    return h("g", { key: "grid" + value },
      h("line", { x1: LEFT, y1: y, x2: LEFT + PLOT_W, y2: y, stroke: "var(--border)",
        strokeWidth: 1 }),
      h("text", { x: LEFT - 6, y: y + 3, textAnchor: "end", fontSize: 9,
        "data-grid": String(value), fill: "var(--text-muted)" }, String(value)));
  });
}

function axis(days, top) {
  const last = days.length - 1;
  const middle = Math.floor(last / 2);
  const marks = [0, middle, last].filter((index, at, all) => all.indexOf(index) === at);
  return marks.map((index) => h("text", { key: "day" + index, x: xAt(index, days),
    y: HEIGHT - 8, fontSize: 9, fill: "var(--text-muted)", "data-day": String(index),
    textAnchor: index === 0 ? "start" : index === last ? "end" : "middle" },
    String(days[index] || "").slice(5)));
}

function lineNode(series, at, days, top) {
  const color = COLORS[at % COLORS.length];
  const dash = DASHES[at % DASHES.length];
  const shape = { stroke: color, strokeWidth: 1.6, fill: "none",
    strokeDasharray: dash || undefined, strokeLinejoin: "round", strokeLinecap: "round" };
  return runs(series).map((run, index) => {
    if (run.length === 1) {
      const cell = run[0];
      return h("circle", { key: "dot" + index, cx: xAt(cell.index, days),
        cy: yAt(cell.pct, top), r: 2.5, fill: color, stroke: "none" });
    }
    const points = run.map((cell) => xAt(cell.index, days) + "," + yAt(cell.pct, top)).join(" ");
    return h("polyline", Object.assign({ key: "line" + index, points }, shape));
  });
}

// The chart itself: no fetching, no state, just nodes for the series it is given.
function UsageChart(props) {
  const { series, days, name } = props;
  const top = topOf(series);
  return h("svg", { viewBox: "0 0 " + WIDTH + " " + HEIGHT, width: "100%", role: "img",
    "data-max": String(top),
    "aria-label": t("curve.aria", { name, days: days.length }),
    style: { display: "block" } },
    grid(top),
    axis(days, top),
    series.map((item, at) => h("g", { key: "series" + at }, lineNode(item, at, days, top))));
}

function Legend(props) {
  return h("div", { "data-testid": "curve-legend",
    style: { display: "flex", flexWrap: "wrap", gap: "6px 16px",
      marginTop: "8px", fontSize: "11.5px", color: "var(--text-muted)" } },
    props.series.map((item, at) => h("span", { key: "legend" + at,
      style: { display: "inline-flex", alignItems: "center", gap: "6px" } },
      h("svg", { width: 22, height: 8, viewBox: "0 0 22 8", "aria-hidden": "true" },
        h("line", { x1: 0, y1: 4, x2: 22, y2: 4, strokeWidth: 2,
          stroke: COLORS[at % COLORS.length],
          strokeDasharray: DASHES[at % DASHES.length] || undefined })),
      h("span", null, item.label))));
}

function usedText(point) {
  if (point.pct === null || point.pct === undefined) {
    return t("curve.cell_plain", { used: num(point.used), limit: num(point.limit) });
  }
  return t("curve.cell", { used: num(point.used), limit: num(point.limit),
    pct: num(point.pct) });
}

function Table(props) {
  const { series, days } = props;
  const head = ["curve.col_date", "curve.col_region", "curve.col_day", "curve.col_used"];
  const rows = [];
  for (let index = days.length - 1; index >= 0; index -= 1) {
    series.forEach((item) => rows.push({ index, item }));
  }
  const cell = { padding: "4px 8px", borderTop: "1px solid var(--border)",
    textAlign: "left", fontWeight: 400 };
  return h("table", { "data-testid": "curve-table",
    style: { width: "100%", borderCollapse: "collapse", marginTop: "10px",
      fontSize: "11.5px", fontVariantNumeric: "tabular-nums" } },
    h("thead", null, h("tr", null, head.map((key) => h("th", { key,
      style: { padding: "4px 8px", textAlign: "left", fontWeight: 500,
        color: "var(--text-muted)" } }, t(key))))),
    h("tbody", null, rows.map((row, at) => {
      const point = row.item.points[row.index];
      return h("tr", { key: "row" + at },
        h("td", { style: cell }, String(days[row.index] || "")),
        h("td", { style: cell }, row.item.label),
        h("td", { style: cell },
          point && point.used_that_day !== null && point.used_that_day !== undefined
            ? num(point.used_that_day) : "—"),
        h("td", { style: cell }, point ? usedText(point) : "—"));
    })));
}

function CurveModal(props) {
  const [days, setDays] = useState(7);
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    setData(null);
    setErr("");
    api("/usage-curve?name=" + encodeURIComponent(props.name) + "&days=" + days).then((r) => {
      if (!alive) return;
      if (r && r.ok) setData(r);
      else setErr((r && r.msg) || "");
    });
    return () => { alive = false; };
  }, [props.name, days]);

  const series = (data && data.series) || [];
  const dates = (data && data.days) || [];
  const hasData = series.some((item) => item.points.some((point) => point));
  const toggle = { display: "inline-flex", gap: "6px", alignItems: "center" };

  return h(Modal, { onClose: props.onClose },
    h("h3", null, t("curve.title", { name: props.name })),
    h("div", { style: toggle },
      h("button", { type: "button", className: "kf-btn" + (days === 7 ? " solid" : ""),
        "data-testid": "curve-7", "aria-pressed": days === 7,
        onClick: () => setDays(7) }, t("curve.days7")),
      h("button", { type: "button", className: "kf-btn" + (days === 30 ? " solid" : ""),
        "data-testid": "curve-30", "aria-pressed": days === 30,
        onClick: () => setDays(30) }, t("curve.days30"))),
    err ? h("div", { className: "kf-err", "data-testid": "curve-error" }, err) : null,
    data && !hasData
      ? h("div", { className: "kf-empty", "data-testid": "curve-empty" }, t("curve.empty"))
      : null,
    data && hasData
      ? h("div", null,
          h(UsageChart, { series, days: dates, name: props.name }),
          h(Legend, { series }),
          h(Table, { series, days: dates }))
      : null,
    h("div", { className: "kf-fine" }, t("curve.note")),
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose, "data-testid": "curve-close" }, t("md220"))));
}

export { CurveModal, UsageChart };
