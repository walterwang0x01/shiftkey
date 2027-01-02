// 模型网关弹窗（P1）：多厂商账号表 + 添加 + 巡检/签到/删除。
// 只调 /api/bridge* 路由；凭据只在添加表单里进一次，之后不再显示、不再返回。
import { t } from "./i18n.mjs";
import { React, h, useState, useEffect, api, Btn, Modal, Field } from "./core.mjs";

function StatusChip(props) {
  const s = props.status;
  return h("span", { className: "kf-chip", "data-testid": "bridge-status-" + s },
    t("bridge.status_" + s));
}

export function BridgeModal(props) {
  const [view, setView] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [working, setWorking] = useState(false);
  const [vendor, setVendor] = useState("workbuddy");
  const [label, setLabel] = useState("");
  const [identity, setIdentity] = useState("");
  const [credText, setCredText] = useState("");
  const [confirmId, setConfirmId] = useState("");

  const load = () => api("/bridge", {}).then((r) => {
    setView(r);
    return r;
  });
  useEffect(() => { load(); }, []);

  const act = (path, body, done) => {
    setErr("");
    setMsg("");
    setWorking(true);
    api(path, body).then((r) => {
      setWorking(false);
      if (r.msg) setMsg(r.msg);
      if (!r.ok && r.msg) setErr(r.msg);
      return load().then(() => done && done(r));
    }, (e) => {
      setWorking(false);
      setErr(String(e));
    });
  };

  const add = () => {
    let credential = null;
    try {
      credential = JSON.parse(credText);
    } catch (e) {
      setErr(t("bridge.cred_json_bad"));
      return;
    }
    act("/bridge/account/add", { vendor, label, identity, credential }, (r) => {
      if (r.ok) { setLabel(""); setIdentity(""); setCredText(""); }
    });
  };

  const rows = (view && view.accounts) || [];
  const vendors = (view && view.vendors) || [];
  const events = (view && view.events) || [];

  return h(Modal, { onClose: props.onClose },
    h("h3", null, t("bridge.title")),
    h("p", { className: "kf-fine" }, t("bridge.intro")),
    rows.length
      ? h("table", { className: "kf-table", "data-testid": "bridge-table" },
          h("thead", null, h("tr", null,
            h("th", null, t("bridge.col_account")),
            h("th", null, t("bridge.col_status")),
            h("th", null, t("bridge.col_quota")),
            h("th", null, t("bridge.col_checkin")),
            h("th", null, ""))),
          h("tbody", null, rows.map((a) => h("tr", { key: a.id },
            h("td", null, a.vendor + " / " + a.label,
              a.identity ? h("div", { className: "kf-fine" }, a.identity) : null),
            h("td", null, h(StatusChip, { status: a.status })),
            h("td", null, a.quota && a.quota.total
              ? (a.quota.used + " / " + a.quota.total + (a.quota_stale ? t("bridge.stale") : ""))
              : "—"),
            h("td", null, a.checkin && a.checkin.date
              ? (a.checkin.date + (a.checkin.ok ? t("bridge.checkin_ok") : t("bridge.checkin_todo")))
              : "—"),
            h("td", null,
              h(Btn, { key: "ins", quiet: true, disabled: working,
                onClick: () => act("/bridge/inspect", { id: a.id }) }, t("bridge.inspect")),
              h(Btn, { key: "chk", quiet: true, disabled: working,
                onClick: () => act("/bridge/checkin", { id: a.id, dry_run: true }) }, t("bridge.checkin")),
              confirmId === a.id
                ? h(Btn, { key: "del", quiet: true, disabled: working,
                    onClick: () => act("/bridge/account/remove", { id: a.id }, () => setConfirmId("")) },
                    t("bridge.remove_sure"))
                : h(Btn, { key: "del", quiet: true, disabled: working,
                    onClick: () => setConfirmId(a.id) }, t("bridge.remove")))))))
      : h("p", { className: "kf-fine", "data-testid": "bridge-empty" }, t("bridge.empty")),
    err ? h("div", { className: "kf-err" }, err) : null,
    msg ? h("p", { className: "kf-fine" }, msg) : null,
    h("h4", null, t("bridge.add_title")),
    h(Field, { label: t("bridge.vendor") },
      h("select", { className: "kf-input", value: vendor,
        onChange: (e) => setVendor(e.target.value), "data-testid": "bridge-vendor" },
        vendors.map((v) => h("option", { key: v.name, value: v.name },
          v.name + (v.enabled ? "" : t("bridge.vendor_disabled")))))),
    h(Field, { label: t("bridge.label") },
      h("input", { className: "kf-input", value: label,
        onChange: (e) => setLabel(e.target.value), "data-testid": "bridge-label" })),
    h(Field, { label: t("bridge.identity") },
      h("input", { className: "kf-input", value: identity,
        onChange: (e) => setIdentity(e.target.value), placeholder: "uid / email" })),
    h(Field, { label: t("bridge.cred_json") },
      h("textarea", { className: "kf-input", rows: 4, value: credText,
        onChange: (e) => setCredText(e.target.value), "data-testid": "bridge-cred",
        placeholder: '{"accessToken": "...", "refreshToken": "..."}' })),
    h("p", { className: "kf-fine" }, t("bridge.p1_note")),
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose }, t("bridge.close")),
      h(Btn, { solid: true, disabled: working || !label || !credText, onClick: add,
        "data-testid": "bridge-add" }, t("bridge.add"))),
    events.length
      ? h("details", null,
          h("summary", { className: "kf-fine" }, t("bridge.events")),
          events.map((e, i) => h("div", { key: i, className: "kf-fine" },
            "[" + (e.ok ? "ok" : "fail") + "] " + e.kind + ": " + e.detail)))
      : null));
}
