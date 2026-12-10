// 自动切换的「切换顺序」列表：上下挪、跳过、用到 100%、恢复默认顺序；保存交给页面的 saveSettings。
import { t } from "./i18n.mjs";
import { h, Btn, useState } from "./core.mjs";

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

function OrderList({ slots, order, skip, full, pick, next, save }) {
  const rows = orderRows(slots, order, skip);
  const currentKey = (slots.filter((s) => s.current).map(slotKey)[0]) || "";
  const nextKey = next ? slotKey(next) : "";
  const [dragKey, setDragKey] = useState("");
  const [overKey, setOverKey] = useState("");
  const dragIndex = (key) => seq.indexOf(key);
  const seq = rows.map((row) => row.key);
  const move = (i, delta) => {
    const j = i + delta;
    if (j < 0 || j >= rows.length) return;
    const next = seq.slice();
    [next[i], next[j]] = [next[j], next[i]];
    save({ order: next, skip });
  };
  const fullKeys = full || [];
  const toggleSkip = (key) => save({ order, skip: skip.includes(key)
    ? skip.filter((k) => k !== key) : skip.concat([key]) });
  const toggleFull = (key) => save({ full_use: fullKeys.includes(key)
    ? fullKeys.filter((k) => k !== key) : fullKeys.concat([key]) });
  const reset = () => save({ order: [], skip: [] }, t("p012"));
  const startDrag = (e, key) => {
    setDragKey(key);
    if (e && e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", key);
    }
  };
  const dragOver = (e, key) => {
    if (e && e.preventDefault) e.preventDefault();
    if (e && e.dataTransfer) e.dataTransfer.dropEffect = "move";
    setOverKey(key);
  };
  const dropAt = (e, key) => {
    if (e && e.preventDefault) e.preventDefault();
    const from = dragIndex(dragKey), to = dragIndex(key);
    setDragKey("");
    setOverKey("");
    if (from < 0 || to < 0 || from === to) return;
    const next = seq.slice();
    next.splice(from, 1);
    next.splice(to, 0, dragKey);
    save({ order: next, skip });
  };
  const endDrag = () => { setDragKey(""); setOverKey(""); };
  const lineOf = (key) => {
    if (!dragKey || dragKey === key || key !== overKey) return "";
    const from = dragIndex(dragKey), to = dragIndex(key);
    if (from < 0 || to < 0) return "";
    return from < to ? " drop-below" : " drop-above";
  };
  return h("div", null,
    rows.length
      ? h("div", { className: "kf-order-list", "data-testid": "order-list" },
          rows.map((row) => h("div", { key: row.key, draggable: true,
            className: "kf-order-row" + (row.key === currentKey ? " cur" : "")
              + (row.key === dragKey ? " dragging" : "") + lineOf(row.key),
            "data-testid": "order-row-" + row.i,
            onDragStart: (e) => startDrag(e, row.key),
            onDragOver: (e) => dragOver(e, row.key),
            onDrop: (e) => dropAt(e, row.key),
            onDragEnd: endDrag },
            h("span", { className: "kf-order-handle", "aria-hidden": true,
              "data-testid": "order-handle-" + row.i }, "\u22ee\u22ee"),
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
                t("p055")),
              h("label", { className: "kf-order-skip" },
                h("input", { type: "checkbox", checked: fullKeys.includes(row.key),
                  onChange: () => toggleFull(row.key),
                  "data-testid": "order-full-" + row.i }),
                t("order_list.full_use"))))))
      : h("div", { className: "kf-fine" }, t("p056")),
    (pick === "order" || !pick)
      ? h("div", { className: "kf-fine", "data-testid": "order-ring-hint" }, t("order_list.ring_hint"))
      : null,
    rows.length
      ? h("div", { className: "kf-fine", "data-testid": "order-drag-hint" }, t("order_list.drag_hint"))
      : null,
    rows.length
      ? h("div", { className: "kf-fine", "data-testid": "order-full-hint" }, t("order_list.full_hint"))
      : null,
    h("div", { className: "kf-actions", style: { marginTop: "8px" } },
      h(Btn, { onClick: reset, "data-testid": "order-reset" }, t("p057"))));
}

export { OrderList };
