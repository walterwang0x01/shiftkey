import { React, h, useState, Btn } from "./core.mjs";
import {
  fmtN, fmtSeen, fmtClock, fmtPct, fmtUSD, remainingOf,
  regionShort, planText, slotFor, predictionText, isNoKiro,
} from "./format.mjs";
import { PoolLine } from "./cards.mjs";
import { t } from "./i18n.mjs";

function oldReadingText(slot) {
  const r = slot && slot.reading;
  if (!r) return t("t103");
  return t("xt01", { pct: fmtPct(r.percentage), clock: r.seen_at ? fmtClock(r.seen_at) : "" });
}

function SlotCell(props) {
  const { account, region, slot, busy, onSwitch, dim } = props;
  let text = "";
  let title = "";
  let blocked = false;
  let showBar = false;
  let remaining = null;

  if (account.same_login && !account.current) {
    text = t("t104");
    title = text;
    blocked = true;
  } else if (account.duplicate_of) {
    text = t("xt02", { name: account.duplicate_of });
    title = text;
    blocked = true;
  } else if (account.no_region) {
    text = t("t105");
    title = t("t106");
    blocked = true;
  } else if (!slot) {
    text = t("t107");
    title = t("t108");
    blocked = true;
  } else if (isNoKiro(slot)) {
    text = t("t109");
    title = t("t110");
    blocked = true;
  } else if (account.login_expired) {
    text = oldReadingText(slot);
    title = t("t111");
    blocked = true;
  } else {
    const r = slot.reading;
    if (slot.error || !r) {
      text = oldReadingText(slot);
    } else if (slot.level === "near") {
      text = t("xt03", { pct: fmtPct(r.percentage) });
      remaining = remainingOf(r);
      showBar = true;
    } else if (slot.level === "full") {
      text = t("t112");
      title = t("t113");
      showBar = true;
    } else if (slot.level === "over" && Number(slot.overage) > 0) {
      text = t("xt04", { over: fmtN(slot.overage), cost: fmtUSD(slot.overage_cost) });
      showBar = true;
    } else if (slot.level === "over") {
      text = t("t114");
      showBar = true;
    } else {
      text = t("xt05", { pct: fmtPct(r.percentage) });
      remaining = remainingOf(r);
      showBar = true;
    }
  }

  const current = !!(slot && slot.current);
  const isFull = !!(slot && slot.level === "full");
  const canSwitch = !!slot && !blocked && !current && !isFull;
  const className = "kf-grid-cell kf-grid-" + region + (blocked ? " blocked" : "")
    + (current ? " current" : "") + (slot && slot.level ? " level-" + slot.level : "");
  const children = [
    showBar ? h("span", { key: "bar", className: "kf-mini-bar", "aria-hidden": "true" },
      h("span", { style: { width: Math.min(100, Math.max(0, Number(slot.reading.percentage || 0))) + "%" } })) : null,
    h("span", { key: "text", className: "kf-cell-text" }, text),
    remaining !== null ? h("span", { key: "left", className: "kf-cell-left" }, t("xt06", { count: fmtN(remaining) })) : null,
    canSwitch ? h("span", { key: "switch", className: "kf-cell-switch", "data-testid": "slot-switch" }, t("t115")) : null,
    current ? h("span", { key: "current", className: "kf-cell-current", "data-testid": "slot-current" }, t("t116")) : null,
  ];
  const shared = { className, title: title || undefined, "data-testid": "auto-slot",
    "data-slot": account.name + "-" + region, "data-region": region,
    style: dim ? { opacity: 0.5 } : undefined };
  return canSwitch
    ? h("button", Object.assign({}, shared, { type: "button", disabled: busy,
        onClick: () => onSwitch(slot) }), children)
    : h("div", Object.assign({}, shared, { "aria-disabled": blocked || current || isFull || undefined }), children);
}

function ExpandedDetails(props) {
  const { account, slots } = props;
  return h("div", { className: "kf-account-details", "data-testid": "account-details" },
    h("div", { className: "kf-detail-identity" },
      h("span", null, t("t117"), h("b", null, account.email || "—")),
      h("span", null, "UIN ", h("b", { className: "kf-mono" }, account.uin || "—"))),
    ["us", "eu"].map((region) => {
      const slot = slotFor(slots, account.name, region);
      const r = slot && slot.reading;
      const error = slot && slot.error && slot.error.text;
      const forecast = predictionText(slot && slot.prediction);
      const prediction = slot && slot.prediction;
      const cost = slot && Number(slot.overage_cost) > 0 ? Number(slot.overage_cost) : 0;
      return h("div", { key: region, className: "kf-detail-region", "data-testid": "detail-" + region },
        h("div", { className: "kf-detail-title" }, region === "us" ? t("t118") : t("t119"),
          r && r.plan ? h("span", { className: "kf-badge" }, planText(r.plan)) : null),
        slot
          ? h("div", null,
              r
                ? h("div", null,
                    h("div", null, t("xt07", { used: fmtN(r.used), limit: fmtN(r.limit), pct: fmtPct(r.percentage) })),
                    Number(r.overage_used || slot.overage) > 0
                      ? h("div", { className: "kf-credit-over" }, t("xt08", { over: fmtN(r.overage_used || slot.overage) })) : null,
                    cost > 0 ? h("div", { className: "kf-credit-over" },
                      t("xt09", { cost: fmtUSD(cost) })) : null,
                    r.seen_at ? h("div", { className: "kf-fine" }, t("xt10", { clock: fmtSeen(r.seen_at) })) : null)
                : h("div", null, isNoKiro(slot) ? t("t120") : t("t121")),
              forecast ? h("div", { className: "kf-fine", "data-testid": "slot-prediction" }, forecast) : null,
              prediction && typeof prediction.used_24h === "number"
                ? h("div", { className: "kf-fine", "data-testid": "slot-usage-24h" },
                    t("xt11", { count: fmtN(prediction.used_24h) })) : null,
              error ? h("div", { className: "kf-detail-error", "data-testid": "auto-slot-error" },
                t("xc12", { text: error })) : null)
          : h("div", null, account.no_region ? t("t122") : t("t123")));
    }));
}

function AccountRow(props) {
  const { account, slots, busy, expanded, onExpand, onSwitch, menu, setMenu, onAction, hidden } = props;
  return h("div", { className: "kf-account", "data-testid": "account-row", "data-account": account.name },
    h("div", { className: "kf-account-row" + (account.current ? " cur" : "") },
      h("div", { className: "kf-account-name", style: hidden ? { opacity: 0.5 } : undefined },
        h("button", { type: "button", className: "kf-expander", onClick: onExpand,
          "aria-expanded": expanded, "data-testid": "account-expand" }, expanded ? "▾" : "▸"),
        h("button", { type: "button", className: "kf-name-button", title: account.email || "",
          onClick: onExpand, "data-testid": "account-name" }, account.name),
        account.note ? h("span", { className: "kf-badge", "data-testid": "account-note" },
          account.note) : null,
        hidden ? h("span", { className: "kf-tag", "data-testid": "hidden-tag" }, t("hidden.tag")) : null,
        account.duplicate_of ? h("span", { className: "kf-tag",
          title: t("xt02", { name: account.duplicate_of }) }, t("xt12")) : null,
        account.login_expired ? h("span", { className: "kf-pill bad", "data-testid": "login-expired" }, t("t124")) : null,
        account.backup_locked ? h("span", { className: "kf-pill bad", "data-testid": "backup-locked" },
          account.backup_state === "unavailable" ? t("xt15") : t("xt14")) : null),
      h(SlotCell, { account, region: "us", slot: slotFor(slots, account.name, "us"), busy, onSwitch, dim: hidden }),
      h(SlotCell, { account, region: "eu", slot: slotFor(slots, account.name, "eu"), busy, onSwitch, dim: hidden }),
      h("div", { className: "kf-account-actions" },
        hidden ? h(Btn, { quiet: true, onClick: () => onAction("hide", account),
          "data-testid": "unhide-row" }, t("hidden.unhide")) : null,
        account.login_expired && account.can_relogin && !account.current
          ? h(Btn, { quiet: true, onClick: () => onAction("relogin", account),
              "data-testid": "relogin-row" }, t("t125")) : null,
        h(Btn, { quiet: true, onClick: () => setMenu(menu === account.name ? null : account.name),
          "data-testid": "account-menu", "aria-label": t("xt13", { name: account.name }) }, "···"),
        menu === account.name
          ? h("div", { className: "kf-menu" },
              h("div", { className: "kf-mi", onClick: () => onAction("rename", account) }, t("t126")),
              h("div", { className: "kf-mi", "data-testid": "note-mi",
                onClick: () => onAction("note", account) }, t("note.menu")),
              h("div", { className: "kf-mi", "data-testid": "hide-mi",
                onClick: () => onAction("hide", account) }, hidden ? t("hidden.unhide") : t("hidden.hide")),
              h("div", { className: "kf-mi", "data-testid": "curve-mi",
                onClick: () => onAction("curve", account) }, t("curve.menu")),
              account.current ? h("div", { className: "kf-mi", onClick: () => onAction("region", account) }, t("t127")) : null,
              account.current ? h("div", { className: "kf-mi", onClick: () => onAction("save", account) }, t("t128")) : null,
              account.can_relogin && !account.current
                ? h("div", { className: "kf-mi", "data-testid": "relogin",
                    onClick: () => onAction("relogin", account) }, t("t129")) : null,
              h("div", { className: "kf-mi danger", onClick: () => onAction("remove", account) }, t("t130")))
          : null)),
    expanded ? h(ExpandedDetails, { account, slots }) : null);
}

function usable(account, slots) {
  if (account.login_expired || account.duplicate_of || account.no_region) return false;
  return slots.some((s) => s.name === account.name && s.reading && Number(s.reading.percentage) < 95);
}

function attention(account, slots) {
  return account.login_expired || slots.some((s) => s.name === account.name && s.level === "over");
}

function AccountTable(props) {
  const { accounts, listed, slots, busy, onSwitch, menu, setMenu, onAction, filter, setFilter,
    poolView, today, poolBusy, onRefresh, hidden = [] } = props;
  const [query, setQuery] = useState("");
  const [showHidden, setShowHidden] = useState(false);
  const [expanded, setExpanded] = useState(null);
  const hiddenCount = accounts.filter((a) => hidden.includes(a.name)).length;
  const hiddenAttn = accounts.filter((a) => hidden.includes(a.name) && attention(a, slots)).length;
  const shown = showHidden ? accounts : accounts.filter((a) => !hidden.includes(a.name));
  const counts = {
    all: shown.length,
    usable: shown.filter((a) => usable(a, slots)).length,
    attention: shown.filter((a) => attention(a, slots)).length,
  };
  const needle = query.trim().toLowerCase();
  const showFilters = accounts.length >= 6 || hiddenCount > 0 || filter !== "all" || !!needle;
  const visible = shown.filter((a) => {
    if (filter === "usable" && !usable(a, slots)) return false;
    if (filter === "attention" && !attention(a, slots)) return false;
    return !needle || String(a.name || "").toLowerCase().includes(needle)
      || String(a.email || "").toLowerCase().includes(needle);
  });

  return h("section", { className: "kf-table-section" },
    showFilters
      ? h("div", { className: "kf-filters", "data-testid": "account-filters" },
          h("input", { className: "kf-input kf-search", value: query, placeholder: t("t131"),
            onChange: (e) => setQuery(e.target.value), "data-testid": "account-search" }),
          [["all", t("t132")], ["usable", t("t133")], ["attention", t("t134")]].map(([key, label]) =>
            h(Btn, { key: key, quiet: filter !== key, onClick: () => setFilter(key),
              "data-testid": "filter-" + key }, label + " " + counts[key])),
          hiddenCount ? h(Btn, { quiet: !showHidden, onClick: () => setShowHidden(!showHidden),
            "data-testid": "show-hidden" }, t("hidden.show", { count: hiddenCount }),
            hiddenAttn ? h("span", { className: "kf-pill bad", "data-testid": "hidden-attention",
              style: { marginLeft: 6 } }, t("hidden.attention", { count: hiddenAttn })) : null) : null)
      : null,
    h("div", { className: "kf-table-heading" },
      h("div", { className: "kf-table-heading-left" },
        h("span", { className: "kf-sec-title" }, t("t135"),
          h("span", { className: "kf-count" }, listed ? accounts.length : "…")),
        h("span", { className: "kf-table-note" }, t("t136"))),
      h(PoolLine, { poolView, slots, today, poolBusy, onRefresh })),
    h("div", { className: "kf-table", "data-testid": "accounts-table" },
      h("div", { className: "kf-table-head" },
        h("span", null, t("t137")), h("span", null, t("t138")), h("span", null, t("t139")), h("span", null, t("t140"))),
      !listed
        ? h("div", { className: "kf-empty" }, t("t141"))
        : !accounts.length
          ? h("div", { className: "kf-empty" }, t("t142"))
          : !visible.length
            ? h("div", { className: "kf-empty" }, t("t143"))
            : visible.map((account) => h(AccountRow, {
                key: account.name, account, slots, busy,
                expanded: expanded === account.name,
                onExpand: () => setExpanded(expanded === account.name ? null : account.name),
                onSwitch, menu, setMenu, onAction, hidden: hidden.includes(account.name),
              }))));
}

export { AccountTable, SlotCell, ExpandedDetails, oldReadingText };
