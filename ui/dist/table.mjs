import { React, h, useState, Btn } from "./core.mjs";
import {
  fmtN, fmtSeen, fmtClock, fmtPct, fmtUSD, remainingOf,
  regionShort, planText, slotFor, predictionText, isNoKiro,
} from "./format.mjs";
import { PoolLine } from "./cards.mjs";

function oldReadingText(slot) {
  const r = slot && slot.reading;
  if (!r) return "还没读到";
  return "读不到 上次 " + fmtPct(r.percentage) + (r.seen_at ? " " + fmtClock(r.seen_at) : "");
}

function SlotCell(props) {
  const { account, region, slot, busy, onSwitch } = props;
  let text = "";
  let title = "";
  let blocked = false;
  let showBar = false;
  let remaining = null;

  if (account.same_login && !account.current) {
    text = "和使用中是同一个登录";
    title = text;
    blocked = true;
  } else if (account.duplicate_of) {
    text = "和「" + account.duplicate_of + "」是同一个账号，可以删掉";
    title = text;
    blocked = true;
  } else if (account.no_region) {
    text = "没选区域";
    title = "这份备份没选 Kiro 区域，切过去用不了";
    blocked = true;
  } else if (!slot) {
    text = "没开";
    title = "这个账号没开这个区域";
    blocked = true;
  } else if (isNoKiro(slot)) {
    text = "没开通 Kiro";
    title = "Kiro 说这个账号现在没开通 Kiro，切过去也用不了。去 Kiro 网站看看订阅。";
    blocked = true;
  } else if (account.login_expired) {
    text = oldReadingText(slot);
    title = "登录过期，先点这一行的「重新登录」。刚刚还能用的话，点「刷新全部额度」再试。";
    blocked = true;
  } else {
    const r = slot.reading;
    if (slot.error || !r) {
      text = oldReadingText(slot);
    } else if (slot.level === "near") {
      text = "快满 " + fmtPct(r.percentage);
      remaining = remainingOf(r);
      showBar = true;
    } else if (slot.level === "full") {
      text = "已用完";
      title = "这格已用完，切过去也用不了";
      showBar = true;
    } else if (slot.level === "over" && Number(slot.overage) > 0) {
      text = "超额 +" + fmtN(slot.overage) + " 约 " + fmtUSD(slot.overage_cost);
      showBar = true;
    } else if (slot.level === "over") {
      text = "已用完，超额开着";
      showBar = true;
    } else {
      text = "已用 " + fmtPct(r.percentage);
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
    remaining !== null ? h("span", { key: "left", className: "kf-cell-left" }, "剩 " + fmtN(remaining)) : null,
    canSwitch ? h("span", { key: "switch", className: "kf-cell-switch", "data-testid": "slot-switch" }, "切换") : null,
    current ? h("span", { key: "current", className: "kf-cell-current", "data-testid": "slot-current" }, "使用中") : null,
  ];
  const shared = { className, title: title || undefined, "data-testid": "auto-slot",
    "data-slot": account.name + "-" + region, "data-region": region };
  return canSwitch
    ? h("button", Object.assign({}, shared, { type: "button", disabled: busy,
        onClick: () => onSwitch(slot) }), children)
    : h("div", Object.assign({}, shared, { "aria-disabled": blocked || current || isFull || undefined }), children);
}

function ExpandedDetails(props) {
  const { account, slots } = props;
  return h("div", { className: "kf-account-details", "data-testid": "account-details" },
    h("div", { className: "kf-detail-identity" },
      h("span", null, "邮箱 ", h("b", null, account.email || "—")),
      h("span", null, "UIN ", h("b", { className: "kf-mono" }, account.uin || "—"))),
    ["us", "eu"].map((region) => {
      const slot = slotFor(slots, account.name, region);
      const r = slot && slot.reading;
      const error = slot && slot.error && slot.error.text;
      const forecast = predictionText(slot && slot.prediction);
      const prediction = slot && slot.prediction;
      const cost = slot && Number(slot.overage_cost) > 0 ? Number(slot.overage_cost) : 0;
      return h("div", { key: region, className: "kf-detail-region", "data-testid": "detail-" + region },
        h("div", { className: "kf-detail-title" }, region === "us" ? "美国" : "欧洲",
          r && r.plan ? h("span", { className: "kf-badge" }, planText(r.plan)) : null),
        slot
          ? h("div", null,
              r
                ? h("div", null,
                    h("div", null, "已用 " + fmtN(r.used) + " / " + fmtN(r.limit) + "（" + fmtPct(r.percentage) + "）"),
                    Number(r.overage_used || slot.overage) > 0
                      ? h("div", { className: "kf-credit-over" }, "超出 " + fmtN(r.overage_used || slot.overage)) : null,
                    cost > 0 ? h("div", { className: "kf-credit-over" },
                      "超额约 " + fmtUSD(cost) + "（估算，以账单为准）") : null,
                    r.seen_at ? h("div", { className: "kf-fine" }, "读取时间 " + fmtSeen(r.seen_at)) : null)
                : h("div", null, isNoKiro(slot) ? "没开通 Kiro" : "还没读到"),
              forecast ? h("div", { className: "kf-fine", "data-testid": "slot-prediction" }, forecast) : null,
              prediction && typeof prediction.used_24h === "number"
                ? h("div", { className: "kf-fine", "data-testid": "slot-usage-24h" },
                    "最近 24 小时用了 " + fmtN(prediction.used_24h)) : null,
              error ? h("div", { className: "kf-detail-error", "data-testid": "auto-slot-error" },
                "这次没读到：" + error) : null)
          : h("div", null, account.no_region ? "没选区域" : "没开"));
    }));
}

function AccountRow(props) {
  const { account, slots, busy, expanded, onExpand, onSwitch, menu, setMenu, onAction } = props;
  return h("div", { className: "kf-account", "data-testid": "account-row", "data-account": account.name },
    h("div", { className: "kf-account-row" + (account.current ? " cur" : "") },
      h("div", { className: "kf-account-name" },
        h("button", { type: "button", className: "kf-expander", onClick: onExpand,
          "aria-expanded": expanded, "data-testid": "account-expand" }, expanded ? "▾" : "▸"),
        h("button", { type: "button", className: "kf-name-button", title: account.email || "",
          onClick: onExpand, "data-testid": "account-name" }, account.name),
        account.duplicate_of ? h("span", { className: "kf-tag",
          title: "和「" + account.duplicate_of + "」是同一个账号，可以删掉" }, "重复") : null,
        account.login_expired ? h("span", { className: "kf-pill bad", "data-testid": "login-expired" }, "登录过期") : null),
      h(SlotCell, { account, region: "us", slot: slotFor(slots, account.name, "us"), busy, onSwitch }),
      h(SlotCell, { account, region: "eu", slot: slotFor(slots, account.name, "eu"), busy, onSwitch }),
      h("div", { className: "kf-account-actions" },
        account.login_expired && account.can_relogin && !account.current
          ? h(Btn, { quiet: true, onClick: () => onAction("relogin", account),
              "data-testid": "relogin-row" }, "重新登录") : null,
        h(Btn, { quiet: true, onClick: () => setMenu(menu === account.name ? null : account.name),
          "data-testid": "account-menu", "aria-label": account.name + " 的更多操作" }, "···"),
        menu === account.name
          ? h("div", { className: "kf-menu" },
              h("div", { className: "kf-mi", onClick: () => onAction("rename", account) }, "改名"),
              account.current ? h("div", { className: "kf-mi", onClick: () => onAction("region", account) }, "切换区域") : null,
              account.current ? h("div", { className: "kf-mi", onClick: () => onAction("save", account) }, "更新备份") : null,
              account.can_relogin && !account.current
                ? h("div", { className: "kf-mi", "data-testid": "relogin",
                    onClick: () => onAction("relogin", account) }, "重新登录") : null,
              h("div", { className: "kf-mi danger", onClick: () => onAction("remove", account) }, "删除备份"))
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
    poolView, today, poolBusy, onRefresh } = props;
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState(null);
  const counts = {
    all: accounts.length,
    usable: accounts.filter((a) => usable(a, slots)).length,
    attention: accounts.filter((a) => attention(a, slots)).length,
  };
  const needle = query.trim().toLowerCase();
  const showFilters = accounts.length >= 6 || filter !== "all" || !!needle;
  const visible = accounts.filter((a) => {
    if (filter === "usable" && !usable(a, slots)) return false;
    if (filter === "attention" && !attention(a, slots)) return false;
    return !needle || String(a.name || "").toLowerCase().includes(needle)
      || String(a.email || "").toLowerCase().includes(needle);
  });

  return h("section", { className: "kf-table-section" },
    showFilters
      ? h("div", { className: "kf-filters", "data-testid": "account-filters" },
          h("input", { className: "kf-input kf-search", value: query, placeholder: "搜名字或邮箱",
            onChange: (e) => setQuery(e.target.value), "data-testid": "account-search" }),
          [["all", "全部"], ["usable", "有额度"], ["attention", "要处理"]].map(([key, label]) =>
            h(Btn, { key: key, quiet: filter !== key, onClick: () => setFilter(key),
              "data-testid": "filter-" + key }, label + " " + counts[key])))
      : null,
    h("div", { className: "kf-table-heading" },
      h("div", { className: "kf-table-heading-left" },
        h("span", { className: "kf-sec-title" }, "已保存的账号 ",
          h("span", { className: "kf-count" }, listed ? accounts.length : "…")),
        h("span", { className: "kf-table-note" }, "每个区域的额度分开算")),
      h(PoolLine, { poolView, slots, today, poolBusy, onRefresh })),
    h("div", { className: "kf-table", "data-testid": "accounts-table" },
      h("div", { className: "kf-table-head" },
        h("span", null, "账号"), h("span", null, "美国"), h("span", null, "欧洲"), h("span", null, "操作")),
      !listed
        ? h("div", { className: "kf-empty" }, "正在读取账号…")
        : !accounts.length
          ? h("div", { className: "kf-empty" }, "还没有账号。点右上「登录新账号」，或点「备份当前」把当前登录存下来。")
          : !visible.length
            ? h("div", { className: "kf-empty" }, "没有符合筛选的账号")
            : visible.map((account) => h(AccountRow, {
                key: account.name, account, slots, busy,
                expanded: expanded === account.name,
                onExpand: () => setExpanded(expanded === account.name ? null : account.name),
                onSwitch, menu, setMenu, onAction,
              }))));
}

export { AccountTable, SlotCell, ExpandedDetails, oldReadingText };
