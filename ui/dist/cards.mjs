import { t } from "./i18n.mjs";
import { h, Btn } from "./core.mjs";
import {
  fmtN, fmtSeen, fmtClock, fmtPct, fmtUSD, remainingOf,
  regionText, regionShort, planText, predictionText, isNoKiro,
} from "./format.mjs";

function shortDate(value) {
  const match = String(value || "").match(/^\d{4}-(\d{2})-(\d{2})$/);
  return match ? match[1] + "-" + match[2] : String(value || "");
}

function readingSummary(reading, over) {
  if (!reading) return "";
  const parts = [];
  if (reading.percentage !== undefined && reading.percentage !== null) {
    parts.push(t("xc01", { pct: fmtPct(reading.percentage) }));
  }
  if (Number(over) > 0) parts.push(t("xc02", { over: fmtN(over) }));
  if (reading.resets) parts.push(t("xc03", { date: shortDate(reading.resets) }));
  if (reading.seen_at) parts.push(t("xc04", { clock: fmtClock(reading.seen_at) }));
  return parts.join(" · ");
}

function ReminderLines(props) {
  const { accounts, slots, poolView, running, drift, auto, onRelogin, onAttention } = props;
  const items = [];
  const overCount = slots.filter((s) => s.level === "over").length;
  if (overCount) {
    items.push(h("div", { key: "overage", className: "kf-reminder warn", "data-testid": "overage-reminder" },
      t("xc05", { count: overCount, cost: fmtUSD(poolView && poolView.overage_total) })));
  }

  const expired = accounts.filter((a) => a.login_expired);
  if (expired.length) {
    items.push(h("div", { key: "expired", className: "kf-reminder bad", "data-testid": "expired-reminder" },
      h("span", null, t("xc06", { count: expired.length })),
      expired.slice(0, 3).map((a) => a.can_relogin && !a.current
        ? h(Btn, { key: a.name, quiet: true, onClick: () => onRelogin(a),
            "data-testid": "relogin-reminder-" + a.name }, t("xc07", { name: a.name }))
        : h("span", { key: a.name, className: "kf-reminder-note" }, t("c076"))),
      expired.length > 3
        ? h(Btn, { key: "more", quiet: true, onClick: onAttention,
            "data-testid": "expired-more" }, t("xc08", { count: expired.length - 3 }))
        : null));
  }

  if (running.busy) {
    // 说法按后台给的 kind 出，不拿翻译后的文字比；个数用 running.running。
    // 页面刚打开时的「检查中」是初始值自己填的（checking 标记），不接后半句。
    const kind = running.kind || "";
    const count = Number(running.running || 0) || (running.sessions || []).length;
    let text;
    if (kind === "unseen") text = t("cards.unseen_line");
    else if (kind === "running") text = t("xc09", { count });
    else text = running.reason || t("xc10");
    items.push(h("div", { key: "busy", className: "kf-reminder warn", "data-testid": "running-reminder" },
      text + (running.checking ? "" : t("cards.ask_suffix"))));
  }
  if (drift) {
    items.push(h("div", { key: "drift", className: "kf-reminder bad", "data-testid": "drift-reminder" },
      t("c079")));
  }
  const autoLabels = { error: t("c080"), all_full: t("c081"), waiting: t("c082") };
  if (auto && autoLabels[auto.status]) {
    items.push(h("div", { key: "auto", className: "kf-reminder " + (auto.status === "waiting" ? "warn" : "bad"),
      "data-testid": "auto-reminder" }, autoLabels[auto.status] + (auto.detail ? t("p100") + auto.detail : "")));
  }
  return items.length ? h("div", { className: "kf-reminders", "data-testid": "reminders" }, items) : null;
}

const RING_R = 46;
const RING_LEN = 2 * Math.PI * RING_R;

// 环形进度：只画外观，数字由调用方放在 children 里（环中间）。
function Ring(props) {
  const { percentage, label, children } = props;
  const pct = Math.min(100, Math.max(0, percentage));
  return h("div", { className: "kf-ring", role: "progressbar", "data-testid": props["data-testid"], "aria-label": label,
      "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.min(100, Math.round(percentage)) },
    h("svg", { className: "kf-ring-svg", viewBox: "0 0 112 112", "aria-hidden": "true" },
      h("circle", { className: "kf-ring-track", cx: 56, cy: 56, r: RING_R, fill: "none", strokeWidth: 10 }),
      h("circle", { className: "kf-ring-fill", cx: 56, cy: 56, r: RING_R, fill: "none", strokeWidth: 10,
        strokeLinecap: "round", strokeDasharray: RING_LEN, strokeDashoffset: RING_LEN * (1 - pct / 100),
        transform: "rotate(-90 56 56)" })),
    h("div", { className: "kf-ring-center" }, children));
}

function CurrentCard(props) {
  const { data, credits, currentSlot, crew } = props;
  const old = currentSlot && currentSlot.reading;
  const useCredits = !!(credits && credits.available);
  const c = useCredits ? credits : (old || {});
  const has = useCredits || !!old;
  const account = (data.accounts || []).find((a) => a.current);
  const name = (account && account.name) || c.email || data.current_email || "—";
  const region = currentSlot ? regionShort(currentSlot)
    : regionText((credits && credits.label) || data.current_kiro_label) || "—";
  const plan = planText(c.plan);
  const percentage = Number(c.percentage || 0);
  const over = useCredits ? Number(c.overage || 0) : Number(c.overage_used || (currentSlot && currentSlot.overage) || 0);
  const stale = (credits && credits.stale) || (currentSlot && currentSlot.error && currentSlot.error.text) || "";
  const forecast = predictionText(currentSlot && currentSlot.prediction);
  const level = (currentSlot && currentSlot.level) || "";

  return h("section", { className: "kf-card kf-now" + (level ? " level-" + level : ""),
      "data-testid": "current-card" },
    h("div", { className: "kf-card-label" }, t("c083"),
      h("span", { className: "kf-badge" }, name),
      h("span", { className: "kf-badge" }, region),
      plan ? h("span", { className: "kf-badge" }, plan) : null),
    has
      ? h("div", { className: "kf-dash" },
          h(Ring, { percentage, label: t("xc11", { pct: fmtPct(percentage) }) },
            h("div", { className: "kf-big", "data-testid": "current-remaining" },
              h("small", null, t("c084")), fmtN(remainingOf(c)), h("small", null, " / " + fmtN(c.limit)))),
          h("div", { className: "kf-dash-side" },
            h("div", { className: "kf-pct" }, fmtPct(percentage)),
          h("div", { className: "kf-fine", "data-testid": "current-meta" }, readingSummary(c, over)),
          forecast ? h("div", { className: "kf-fine", "data-testid": "current-prediction" }, forecast) : null,
          stale
            ? h("div", { className: "kf-warn" }, t("xc12", { text: stale })
                + (c.seen_at ? t("xc13", { clock: fmtSeen(c.seen_at) }) : ""))
            : null,
          crew ? h("div", { className: "kf-fine", "data-testid": "current-crew-same" },
            t("c085"),
            h("a", { className: "kf-link",
              href: crew.settings_route || "/settings/agent?highlight=agent.kiro-sign-in" },
              t("c086"))) : null))
      : h("div", { className: "kf-big" }, "—",
          h("small", null, (credits && credits.reason) || t("c087"))));
}

function NextCard(props) {
  const { next, enabled, threshold, busy, onSwitch } = props;
  const r = next && next.reading;
  const level = (next && next.level) || "";
  const percentage = Number((r && r.percentage) || 0);
  // 当前格勾了「用到 100%」时，后端把它的线放在 next.switch_at 里
  const line = String((next && next.switch_at) || threshold || 95);
  return h("section", { className: "kf-card kf-next" + (level ? " level-" + level : ""),
      "data-testid": "next-card" },
    h("div", { className: "kf-card-label" }, t("c088"),
      next ? h("span", { className: "kf-badge" }, next.name) : null,
      next ? h("span", { className: "kf-badge" }, regionShort(next)) : null),
    next
      ? h("div", { className: "kf-dash" },
          r ? h(Ring, { percentage, label: t("xc11", { pct: fmtPct(percentage) }), "data-testid": "next-bar" },
            h("div", { className: "kf-big", "data-testid": "next-remaining" },
              h("small", null, t("c089")), fmtN(remainingOf(r)), h("small", null, " / " + fmtN(r.limit))))
            : h("div", { className: "kf-big", "data-testid": "next-remaining" },
              t("c089"), fmtN(remainingOf(r)), h("small", null, " / —")),
          h("div", { className: "kf-dash-side" },
            r ? h("div", { className: "kf-pct" }, fmtPct(percentage)) : null,
            readingSummary(r) ? h("div", { className: "kf-fine", "data-testid": "next-meta" },
              readingSummary(r)) : null,
            h(Btn, { disabled: busy, onClick: () => onSwitch(next), "data-testid": "next-switch" }, t("c090"))))
      : h("div", { className: "kf-next-empty", "data-testid": "next-empty" }, t("c091")),
    h("div", { className: "kf-fine" }, enabled
      ? t("xc14", { line })
      : t("xc15", { line })));
}

function CrewLine(props) {
  const crew = props.crew;
  const ok = !!(crew && crew.available);
  const signed = ok && crew.signed_in;
  const route = (crew && crew.settings_route) || "/settings/agent?highlight=agent.kiro-sign-in";
  return h("section", { className: "kf-linecard kf-crew-line", "data-testid": "crew-account-card" },
    h("div", { className: "kf-crew-main" },
      h("div", null, t("c092"),
        h("b", { "data-testid": "crew-account-email" }, !crew || crew.loading ? t("c093")
          : !ok ? "—" : !signed ? (crew.reason || t("c094")) : (crew.email || t("c095"))),
        signed && crew.region_label ? h("span", { className: "kf-badge" }, regionText(crew.region_label)) : null,
        signed && crew.matches_cli === true ? h("span", { className: "kf-pill good" }, t("c096")) : null,
        signed && crew.matches_cli === false ? h("span", { className: "kf-pill warn" }, t("c097")) : null),
      signed && crew.matches_cli === false
        ? h("div", { className: "kf-fine" }, t("c098")) : null,
      signed && crew.matches_target === false && crew.target_email
        ? h("div", { className: "kf-warn", "data-testid": "crew-account-mismatch" },
            t("xc16", { target: crew.target_email, email: crew.email || "—" })) : null),
    signed && typeof crew.used === "number"
      ? h("span", { className: "kf-crew-credits", "data-testid": "crew-account-credits" },
          t("xc17", { used: fmtN(crew.used), limit: fmtN(crew.limit), pct: fmtPct(crew.percentage) })
          + (crew.stale ? t("c099") : "")) : null,
    h("a", { className: "kf-btn", href: route, "data-testid": "crew-account-settings-link" }, t("c100")));
}

function poolCounts(slots) {
  const counts = { usable: 0, near: 0, usedUp: 0, over: 0, unread: 0, noKiro: 0 };
  for (const slot of slots || []) {
    if (isNoKiro(slot)) {
      counts.noKiro += 1;
    } else if (!slot.reading) {
      counts.unread += 1;
    } else if (slot.level === "near") {
      counts.near += 1;
    } else if (slot.level === "full" || (slot.level === "over" && Number(slot.overage) === 0)) {
      counts.usedUp += 1;
    } else if (slot.level === "over") {
      counts.over += 1;
    } else {
      counts.usable += 1;
    }
  }
  return counts;
}

function PoolLine(props) {
  const { poolView, slots, today, poolBusy, onRefresh } = props;
  const counts = poolCounts(slots);
  const seen = slots.filter((s) => s.reading);
  const left = seen.reduce((sum, s) => sum + remainingOf(s.reading), 0);
  const usedToday = today && typeof today.credits === "number" ? fmtN(Math.round(today.credits * 100) / 100) : "—";
  const parts = [t("xc18", { count: slots.length })];
  if (counts.usable) parts.push(t("xc19", { count: counts.usable }));
  if (counts.near) parts.push(t("xc20", { count: counts.near }));
  if (counts.usedUp) parts.push(t("xc21", { count: counts.usedUp }));
  if (counts.over) parts.push(t("xc22", { count: counts.over }));
  if (counts.noKiro) parts.push(t("xc23", { count: counts.noKiro }));
  if (counts.unread) parts.push(t("xc24", { count: counts.unread }));
  return h("div", { className: "kf-pool-line", "data-testid": "pool-summary" },
    h("span", { "data-testid": "pool-counts" }, parts.join(" · ")),
    h("span", null, t("xc25", { count: fmtN(left) })),
    h("span", null, t("xc26", { count: usedToday })),
    h("span", null, poolView && poolView.pool_refreshed ? t("xc27", { clock: fmtClock(poolView.pool_refreshed) }) : t("xc28")),
    h(Btn, { disabled: !poolView || poolBusy, onClick: onRefresh, "data-testid": "pool-refresh" },
      poolBusy ? t("c101") : t("c102")));
}

export { ReminderLines, Ring, CurrentCard, NextCard, CrewLine, PoolLine, poolCounts };
