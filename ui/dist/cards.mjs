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
    parts.push("已用 " + fmtPct(reading.percentage));
  }
  if (Number(over) > 0) parts.push("超出 " + fmtN(over));
  if (reading.resets) parts.push(shortDate(reading.resets) + " 重置");
  if (reading.seen_at) parts.push(fmtClock(reading.seen_at) + " 读取");
  return parts.join(" · ");
}

function ReminderLines(props) {
  const { accounts, slots, poolView, running, drift, auto, onRelogin, onAttention } = props;
  const items = [];
  const overCount = slots.filter((s) => s.level === "over").length;
  if (overCount) {
    items.push(h("div", { key: "overage", className: "kf-reminder warn", "data-testid": "overage-reminder" },
      "超额 " + overCount + " 格 · 本月约 " + fmtUSD(poolView && poolView.overage_total) + "（估算）"));
  }

  const expired = accounts.filter((a) => a.login_expired);
  if (expired.length) {
    items.push(h("div", { key: "expired", className: "kf-reminder bad", "data-testid": "expired-reminder" },
      h("span", null, "登录过期 " + expired.length + " 个"),
      expired.slice(0, 3).map((a) => a.can_relogin && !a.current
        ? h(Btn, { key: a.name, quiet: true, onClick: () => onRelogin(a),
            "data-testid": "relogin-reminder-" + a.name }, "重新登录 " + a.name)
        : h("span", { key: a.name, className: "kf-reminder-note" }, "在终端跑 kiro-cli login")),
      expired.length > 3
        ? h(Btn, { key: "more", quiet: true, onClick: onAttention,
            "data-testid": "expired-more" }, "还有 " + (expired.length - 3) + " 个")
        : null));
  }

  if (running.busy) {
    const count = (running.sessions || []).length;
    const reason = count ? count + " 个任务在运行" : (running.reason || "读不到运行状态……");
    items.push(h("div", { key: "busy", className: "kf-reminder warn", "data-testid": "running-reminder" },
      reason + (reason.includes("检查中") ? "" : "，先不能切")));
  }
  if (drift) {
    items.push(h("div", { key: "drift", className: "kf-reminder bad", "data-testid": "drift-reminder" },
      "切换没有生效"));
  }
  const autoLabels = { error: "自动切换出错", all_full: "全都快满了", waiting: "等空下来再切" };
  if (auto && autoLabels[auto.status]) {
    items.push(h("div", { key: "auto", className: "kf-reminder " + (auto.status === "waiting" ? "warn" : "bad"),
      "data-testid": "auto-reminder" }, autoLabels[auto.status] + (auto.detail ? "：" + auto.detail : "")));
  }
  return items.length ? h("div", { className: "kf-reminders", "data-testid": "reminders" }, items) : null;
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
    h("div", { className: "kf-card-label" }, "现在",
      h("span", { className: "kf-badge" }, name),
      h("span", { className: "kf-badge" }, region),
      plan ? h("span", { className: "kf-badge" }, plan) : null),
    has
      ? h("div", null,
          h("div", { className: "kf-big", "data-testid": "current-remaining" },
            "剩 ", fmtN(remainingOf(c)), h("small", null, " / " + fmtN(c.limit))),
          h("div", { className: "kf-bar", role: "progressbar", "aria-label": "额度已用 " + fmtPct(percentage),
              "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.min(100, Math.round(percentage)) },
            h("div", { className: "kf-bar-fill",
              style: { width: Math.min(100, Math.max(0, percentage)) + "%" } })),
          h("div", { className: "kf-fine", "data-testid": "current-meta" }, readingSummary(c, over)),
          forecast ? h("div", { className: "kf-fine", "data-testid": "current-prediction" }, forecast) : null,
          stale
            ? h("div", { className: "kf-warn" }, "这次没读到：" + stale
                + (c.seen_at ? "。上面是 " + fmtSeen(c.seen_at) + " 读到的数。" : ""))
            : null,
          crew ? h("div", { className: "kf-fine", "data-testid": "current-crew-same" },
            "Kiro Crew 也在用这一格 · ",
            h("a", { className: "kf-link",
              href: crew.settings_route || "/settings/agent?highlight=agent.kiro-sign-in" },
              "去 Crew 设置")) : null)
      : h("div", { className: "kf-big" }, "—",
          h("small", null, (credits && credits.reason) || "正在读取额度…")));
}

function NextCard(props) {
  const { next, enabled, threshold, busy, onSwitch } = props;
  const r = next && next.reading;
  const level = (next && next.level) || "";
  const percentage = Number((r && r.percentage) || 0);
  const line = String(threshold || 95);
  return h("section", { className: "kf-card kf-next" + (level ? " level-" + level : ""),
      "data-testid": "next-card" },
    h("div", { className: "kf-card-label" }, "下一个",
      next ? h("span", { className: "kf-badge" }, next.name) : null,
      next ? h("span", { className: "kf-badge" }, regionShort(next)) : null),
    next
      ? h("div", null,
          h("div", { className: "kf-next-line" },
            h("div", { className: "kf-big", "data-testid": "next-remaining" },
              "剩 ", fmtN(remainingOf(r)), h("small", null, " / " + (r ? fmtN(r.limit) : "—"))),
            h(Btn, { disabled: busy, onClick: () => onSwitch(next), "data-testid": "next-switch" }, "切过去")),
          r ? h("div", { className: "kf-bar", role: "progressbar", "data-testid": "next-bar",
              "aria-label": "额度已用 " + fmtPct(percentage),
              "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.min(100, Math.round(percentage)) },
            h("div", { className: "kf-bar-fill",
              style: { width: Math.min(100, Math.max(0, percentage)) + "%" } })) : null,
          readingSummary(r) ? h("div", { className: "kf-fine", "data-testid": "next-meta" },
            readingSummary(r)) : null)
      : h("div", { className: "kf-next-empty", "data-testid": "next-empty" }, "没有可用的格"),
    h("div", { className: "kf-fine" }, enabled
      ? "自动切换开着，到 " + line + "% 会切到这里"
      : "自动切换关着，到 " + line + "% 也不会自己切"));
}

function CrewLine(props) {
  const crew = props.crew;
  const ok = !!(crew && crew.available);
  const signed = ok && crew.signed_in;
  const route = (crew && crew.settings_route) || "/settings/agent?highlight=agent.kiro-sign-in";
  return h("section", { className: "kf-linecard kf-crew-line", "data-testid": "crew-account-card" },
    h("div", { className: "kf-crew-main" },
      h("div", null, "Crew 用的邮箱 ",
        h("b", { "data-testid": "crew-account-email" }, !crew || crew.loading ? "正在读取…"
          : !ok ? "—" : !signed ? (crew.reason || "Crew 现在没有能用的 Kiro 登录") : (crew.email || "读不到邮箱")),
        signed && crew.region_label ? h("span", { className: "kf-badge" }, regionText(crew.region_label)) : null,
        signed && crew.matches_cli === true ? h("span", { className: "kf-pill good" }, "和 kiro-cli 同一个号") : null,
        signed && crew.matches_cli === false ? h("span", { className: "kf-pill warn" }, "和 kiro-cli 不是同一个号") : null),
      signed && crew.matches_cli === false
        ? h("div", { className: "kf-fine" }, "Crew 用它自己的登录时，要去 Crew 设置里换。") : null,
      signed && crew.matches_target === false && crew.target_email
        ? h("div", { className: "kf-warn", "data-testid": "crew-account-mismatch" },
            "上次切换到「" + crew.target_email + "」，Crew 还在用「" + (crew.email || "—")
            + "」。过一分钟还是这样，说明 Crew 用的是它自己的登录，要换就点右边的按钮。") : null),
    signed && typeof crew.used === "number"
      ? h("span", { className: "kf-crew-credits", "data-testid": "crew-account-credits" },
          "Crew 读到 " + fmtN(crew.used) + " / " + fmtN(crew.limit) + "（" + fmtPct(crew.percentage) + "）"
          + (crew.stale ? "，上次读数" : "")) : null,
    h("a", { className: "kf-btn", href: route, "data-testid": "crew-account-settings-link" }, "去 Crew 设置切换"));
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
  const parts = ["共 " + slots.length + " 格"];
  if (counts.usable) parts.push("能用 " + counts.usable);
  if (counts.near) parts.push("快满 " + counts.near);
  if (counts.usedUp) parts.push("已用完 " + counts.usedUp);
  if (counts.over) parts.push("超额 " + counts.over);
  if (counts.noKiro) parts.push("没开通 " + counts.noKiro);
  if (counts.unread) parts.push("还没读到 " + counts.unread);
  return h("div", { className: "kf-pool-line", "data-testid": "pool-summary" },
    h("span", { "data-testid": "pool-counts" }, parts.join(" · ")),
    h("span", null, "合计剩 " + fmtN(left)),
    h("span", null, "今天 Kiro Crew 用了 " + usedToday),
    h("span", null, poolView && poolView.pool_refreshed ? fmtClock(poolView.pool_refreshed) + " 刷新" : "还没刷新"),
    h(Btn, { disabled: !poolView || poolBusy, onClick: onRefresh, "data-testid": "pool-refresh" },
      poolBusy ? "刷新中…" : "刷新"));
}

export { ReminderLines, CurrentCard, NextCard, CrewLine, PoolLine, poolCounts };
