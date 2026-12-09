// 自动切换的「切换顺序」列表：上下挪、跳过、恢复默认顺序；保存交给页面的 saveSettings。
import { t } from "./i18n.mjs";
import { h, Btn } from "./core.mjs";

function slotKey(slot) {
  return (slot.email || "").toLowerCase() + "|" + slot.arn;
}

function orderRows(slots, order, skip) {
  const known = new Set(slots.map(slotKey));
  const seq = order.filter((k) => known.has(k))
    .concat(slots.map(slotKey).filter((k) => !order.includes(k)));
  return seq.map((key, i) => ({ key, i, skipped: skip.includes(key),
    slot: slots.find((s) => slotKey(s) === key) }));
}

function OrderList({ slots, order, skip, pick, next, save }) {
  const rows = orderRows(slots, order, skip);
  const currentKey = (slots.filter((s) => s.current).map(slotKey)[0]) || "";
  const nextKey = next ? slotKey(next) : "";
  const seq = rows.map((row) => row.key);
  const move = (i, delta) => {
    const j = i + delta;
    if (j < 0 || j >= rows.length) return;
    const next = seq.slice();
    [next[i], next[j]] = [next[j], next[i]];
    save({ order: next, skip });
  };
  const toggleSkip = (key) => save({ order, skip: skip.includes(key)
    ? skip.filter((k) => k !== key) : skip.concat([key]) });
  const reset = () => save({ order: [], skip: [] }, t("p012"));
  return h("div", null,
    rows.length
      ? h("div", { className: "kf-order-list", "data-testid": "order-list" },
          rows.map((row) => h("div", { key: row.key,
            className: "kf-order-row" + (row.key === currentKey ? " cur" : "") },
            h("span", { className: "kf-order-name" },
              (row.slot && row.slot.name) || "—",
              h("span", { className: "kf-badge" }, (row.slot && row.slot.region) || ""),
              row.key === currentKey
                ? h("span", { className: "kf-badge", "data-testid": "order-now" }, t("order_list.now"))
                : null,
              row.key === nextKey
                ? h("span", { className: "kf-badge", "data-testid": "order-next" }, t("c088"))
                : null),
            h("span", { className: "kf-actions" },
              h(Btn, { disabled: row.i === 0, onClick: () => move(row.i, -1),
                "data-testid": "order-up-" + row.i, "aria-label": t("p053") }, "↑"),
              h(Btn, { disabled: row.i === rows.length - 1,
                onClick: () => move(row.i, 1),
                "data-testid": "order-down-" + row.i, "aria-label": t("p054") }, "↓"),
              h("label", { className: "kf-order-skip" },
                h("input", { type: "checkbox", checked: row.skipped,
                  onChange: () => toggleSkip(row.key),
                  "data-testid": "order-skip-" + row.i }),
                t("p055"))))))
      : h("div", { className: "kf-fine" }, t("p056")),
    (pick === "order" || !pick)
      ? h("div", { className: "kf-fine", "data-testid": "order-ring-hint" }, t("order_list.ring_hint"))
      : null,
    h("div", { className: "kf-actions", style: { marginTop: "8px" } },
      h(Btn, { onClick: reset, "data-testid": "order-reset" }, t("p057"))));
}

export { OrderList };
