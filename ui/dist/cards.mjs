import { t } from "./i18n.mjs";
import { h, Btn, Ico } from "./core.mjs";
import {
  fmtN, fmtSeen, fmtClock, fmtPct, fmtUSD, remainingOf,
  regionText, regionShort, planText, predictionText, isNoKiro,
} from "./format.mjs";

function shortDate(value) {
  const match = String(value || "").match(/^\d{4}-(\d{2})-(\d{2})$/);
  return match ? match[1] + "-" + match[2] : String(value || "");
}

// 固定用量线 >= 月额度的 95% 就算接近总额（只用来提示，不参与切换）。
function nearTotal(amount, limit) {
  const a = Number(amount), l = Number(limit);
  return Number.isFinite(a) && a > 0 && Number.isFinite(l) && l > 0 && a >= l * 0.95;
}

// 当前号还差多少到线；读不到数就返回 null，不编数字。
function gapText(amount, line, reading) {
  const rounded = (v) => Math.round(v * 100) / 100;
  let gap = null;
  if (amount) {
    const used = reading && reading.used;
    if (typeof used === "number" && Number.isFinite(used)) gap = Number(amount) - used;
  } else if (reading && reading.percentage !== undefined && reading.percentage !== null) {
    const pct = Number(reading.percentage);
    if (Number.isFinite(pct)) gap = Number(line) - pct;
  }
  if (gap === null) return null;
  if (gap <= 0) return t("line.reached");
  return amount ? t("line.gap", { gap: fmtN(rounded(gap)) })
    : t("line.gap_pct", { gap: String(rounded(gap)) });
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

// 每条提醒：左边一个图标，右边是文字和按钮（body）。
function reminder(key, tone, icon, attrs, ...body) {
  return h("div", Object.assign({ key, className: "kf-reminder " + tone }, attrs),
    h(Ico, { n: icon }), h("div", { className: "kf-reminder-body" }, body));
}

function ReminderLines(props) {
  const { accounts, slots, poolView, running, drift, auto, onRelogin, onAttention } = props;
  const items = [];
  const overCount = slots.filter((s) => s.level === "over").length;
  if (overCount) {
    items.push(reminder("overage", "warn", "alert", { "data-testid": "overage-reminder" },
      t("xc05", { count: overCount, cost: fmtUSD(poolView && poolView.overage_total) })));
  }

  const expired = accounts.filter((a) => a.login_expired);
  if (expired.length) {
    items.push(reminder("expired", "bad", "lock", { "data-testid": "expired-reminder" },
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
    items.push(reminder("busy", "warn", "clock", { "data-testid": "running-reminder" },
      // 自动切换开着时，忙就是等，不会问；「先问你」只属于手动切换（点按钮时弹确认框）。
      text + (running.checking || (auto && auto.enabled) ? "" : t("cards.ask_suffix"))));
  }
  if (drift) {
    items.push(reminder("drift", "bad", "x", { "data-testid": "drift-reminder" }, t("c079")));
  }
  const autoLabels = { error: t("c080"), all_full: t("c081"), waiting: t("c082") };
  if (auto && autoLabels[auto.status]) {
    items.push(reminder("auto", auto.status === "waiting" ? "warn" : "bad", "pulse",
      { "data-testid": "auto-reminder" }, autoLabels[auto.status] + (auto.detail ? t("p100") + auto.detail : "")));
  }
  return items.length ? h("div", { className: "kf-reminders", "data-testid": "reminders" }, items) : null;
}
// 额度条：只画外观，数字由调用方另放。
function Meter(props) {
  const { percentage, label } = props;
  const pct = Math.min(100, Math.max(0, percentage));
  return h("span", { className: "kf-bar", role: "progressbar", "data-testid": props["data-testid"], "aria-label": label,
      "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.min(100, Math.round(percentage)) },
    h("span", { className: "kf-bar-fill", style: { width: pct + "%" } }));
}

function CurrentCard(props) {
  const { data, credits, currentSlot, crew, loading, onLogin, onSave } = props;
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
  const label = h("div", { className: "kf-card-label" }, h("span", { className: "kf-dot on" }), t("c083"));

  if (loading) {
    return h("section", { className: "kf-card kf-now", "data-testid": "current-card", "aria-busy": "true" },
      label, h("span", { className: "kf-skel", style: { width: "40%", marginTop: "12px" } }),
      h("span", { className: "kf-skel lg", style: { margin: "16px 0 12px" } }),
      h("span", { className: "kf-skel", style: { height: "6px" } }));
  }
  return h("section", { className: "kf-card kf-now" + (level ? " level-" + level : ""),
      "data-testid": "current-card" },
    label,
    has
      ? h("div", null,
          h("div", { className: "kf-hero-name" }, h("b", null, name),
            h("span", { className: "kf-badge" }, region),
            plan ? h("span", { className: "kf-badge" }, plan) : null),
          h("div", { className: "kf-big", "data-testid": "current-remaining" },
            h("small", null, t("c084")), fmtN(remainingOf(c)), h("small", null, " / " + fmtN(c.limit))),
          h(Meter, { percentage, label: t("xc11", { pct: fmtPct(percentage) }) }),
          h("div", { className: "kf-fine kf-hero-note", "data-testid": "current-meta" }, readingSummary(c, over)),
          forecast ? h("div", { className: "kf-fine kf-hero-note", "data-testid": "current-prediction" },
            h(Ico, { n: "clock", s: 13 }), forecast) : null,
          stale
            ? h("div", { className: "kf-warn kf-hero-note" }, t("xc12", { text: stale })
                + (c.seen_at ? t("xc13", { clock: fmtSeen(c.seen_at) }) : ""))
            : null,
          crew ? h("div", { className: "kf-fine kf-hero-note", "data-testid": "current-crew-same" },
            h(Ico, { n: "check", s: 13 }), t("c085"),
            h("a", { className: "kf-link",
              href: crew.settings_route || "/settings/agent?highlight=agent.kiro-sign-in" },
              t("c086"))) : null)
      : !data.current_email
        ? h("div", { className: "kf-nologin", "data-testid": "current-empty" },
            h("div", { className: "kf-nologin-dash" }, "—"),
            h("b", null, t("ui2.nologin_title")), h("p", null, t("ui2.nologin_text")),
            h("div", { className: "kf-actions" },
              h(Btn, { solid: true, i: "plus", onClick: onLogin, "data-testid": "current-empty-login" }, t("xl08")),
              h(Btn, { onClick: onSave, "data-testid": "current-empty-save" }, t("p039"))))
        : h("div", { className: "kf-big" }, "—",
            h("small", null, (credits && credits.reason) || t("c087"))));
}

function NextCard(props) {
  const { next, enabled, threshold, busy, onSwitch, amount, current } = props;
  const r = next && next.reading;
  const level = (next && next.level) || "";
  const percentage = Number((r && r.percentage) || 0);
  // 当前格勾了「用到 100%」时，后端把它的线放在 next.switch_at 里
  const line = String((next && next.switch_at) || threshold || 95);
  const cur = current && current.reading;
  const gap = gapText(amount, line, cur);
  return h("section", { className: "kf-card kf-next" + (level ? " level-" + level : ""),
      "data-testid": "next-card" },
    h("div", { className: "kf-card-label" }, t("c088")),
    next
      ? h("div", null,
          h("div", { className: "kf-who" },
            h("div", { className: "kf-who-name" }, h("b", null, next.name), h("span", null, regionShort(next))),
            h(Btn, { disabled: busy, onClick: () => onSwitch(next), i: "swap", "data-testid": "next-switch" }, t("c090"))),
          h("div", { className: "kf-next-sub" },
            r ? h(Meter, { percentage, label: t("xc11", { pct: fmtPct(percentage) }), "data-testid": "next-bar" }) : null,
            h("span", { "data-testid": "next-remaining" }, t("c089"), fmtN(remainingOf(r)),
              r ? " / " + fmtN(r.limit) : " / —")),
          readingSummary(r) ? h("div", { className: "kf-fine", "data-testid": "next-meta" },
            readingSummary(r)) : null)
      : h("div", { className: "kf-next-empty", "data-testid": "next-empty" }, t("c091")),
    h("div", { className: "kf-fine", "data-testid": "next-line" }, amount
      ? t(enabled ? "line.amount_on" : "line.amount_off", { amount: fmtN(amount) })
      : (enabled ? t("xc14", { line }) : t("xc15", { line }))),
    gap ? h("div", { className: "kf-fine", "data-testid": "next-gap" }, gap) : null,
    amount && nearTotal(amount, cur && cur.limit)
      ? h("div", { className: "kf-warn", "data-testid": "line-near-total" }, t("line.near_total")) : null);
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
  // 每个计数前面一个状态色点；文字仍是「共 N 格 · 能用 N · …」一整句。
  const legend = [["ok", counts.usable, "xc19"], ["warn", counts.near, "xc20"], ["bad", counts.usedUp, "xc21"],
    ["bad", counts.over, "xc22"], ["off", counts.noKiro, "xc23"], ["off", counts.unread, "xc24"]];
  const parts = [t("xc18", { count: slots.length })];
  for (const [tone, count, key] of legend) {
    if (count) parts.push(" · ", h("span", { key, className: "kf-lg " + tone }, t(key, { count })));
  }
  return h("div", { className: "kf-pool-line", "data-testid": "pool-summary" },
    h("span", { "data-testid": "pool-counts" }, parts),
    h("span", null, h("span", null, t("xc25", { count: fmtN(left) })), " · ",
      h("span", null, t("xc26", { count: usedToday })), " · ",
      h("span", null, poolView && poolView.pool_refreshed ? t("xc27", { clock: fmtClock(poolView.pool_refreshed) }) : t("xc28"))),
    h(Btn, { disabled: !poolView || poolBusy, onClick: onRefresh, i: "refresh", quiet: true, "data-testid": "pool-refresh" },
      poolBusy ? t("c101") : t("c102")));
}
export { nearTotal, ReminderLines, Meter, CurrentCard, NextCard, CrewLine, PoolLine, poolCounts };
