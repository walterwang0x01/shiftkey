import {
  React, h, useState, useEffect,
  CRON_NOTICE, api, toBase64, Btn, Ico, modalTitle, Modal, Field, fmtN, fmtSeen,
} from "./core.mjs";
import { regionShort } from "./format.mjs";
import { t } from "./i18n.mjs";

// 区域那一行下面的额度：没看到过就直说，不显示数字
function regionCredit(p) {
  const c = p.credits;
  if (!c || typeof c.used !== "number" || typeof c.limit !== "number") {
    return h("div", { className: "kf-line" }, t("md203"));
  }
  return h("div", null,
    h("div", { className: "kf-line" }, t("md204"), h("b", null, fmtN(c.used) + " / " + fmtN(c.limit)),
      c.resets ? t("xm01", { resets: c.resets }) : ""),
    h("div", { className: "kf-line", style: { marginTop: "0" } },
      t("xm02", { clock: fmtSeen(c.seen_at) }) + (p.active ? "" : t("xm03"))));
}

// ---------- 切换 Kiro 区域 ----------
// 同一个账号的美国、欧洲是它的两个 Kiro 区域：后台在伪终端里替你操作 kiro-cli 的选择列表，不用重新登录
function RegionModal(props) {
  const [list, setList] = useState(null);       // null = 还在读
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [working, setWorking] = useState("");   // 正在切过去的那个区域的 ARN

  useEffect(() => {
    let alive = true;
    api("/profiles").then((r) => {
      if (!alive) return;
      setList((r && r.profiles) || []);
      setMsg(r && !r.ok ? (r.msg || t("md205")) : "");
    });
    return () => { alive = false; };
  }, []);

  const pick = (p) => {
    setErr("");
    setWorking(p.arn);
    api("/profile", { arn: p.arn }).then((r) => {
      setWorking("");
      if (r.ok) { props.onToast(r.notice || r.msg || t("md206"), true); props.onClose(); props.onChanged(); }
      else if (r.busy && r.kind) props.onBlocked("/profile", { arn: p.arn }, r);
      else if (r.busy) setErr(r.reason || r.msg || t("md207"));
      else setErr(r.msg || t("md208"));
    });
  };

  const close = () => { if (!working) props.onClose(); };
  let body;
  if (list === null) {
    body = h("div", { className: "kf-wait" }, t("md209"));
  } else if (!list.length) {
    body = h("div", { className: "kf-err" }, msg || t("md210"));
  } else {
    body = h("div", null, list.map((p) => h("div", { key: p.arn, className: "kf-region" },
      h("div", null,
        h("div", { className: "kf-name" }, regionShort(p)),
        h("div", { className: "kf-mail" }, p.name),
        regionCredit(p)),
      p.active
        ? h("span", { className: "kf-cur" }, h("span", { className: "kf-dot on" }), t("md211"))
        : h(Btn, { disabled: !!working, onClick: () => pick(p),
            "data-testid": "region-switch" }, working === p.arn ? t("md212") : t("md213")))));
  }

  return h(Modal, { onClose: close },
    modalTitle("globe", "accent", t("md214")),
    h("p", null, t("md215")),
    body,
    h("div", { className: "kf-warn", style: { marginTop: "12px" } }, CRON_NOTICE),
    err ? h("div", { className: "kf-err" }, err) : null,
    h("div", { className: "kf-rowend" }, h(Btn, { disabled: !!working, onClick: close }, t("md216"))));
}

// ---------- 导出 / 导入 ----------
function ExportModal(props) {
  const [password, setPassword] = useState("");
  const [result, setResult] = useState(null);
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const go = () => {
    setErr("");
    setWorking(true);
    api("/export", { password }).then((r) => {
      setWorking(false);
      if (r.ok) setResult(r); else setErr(r.msg || t("md217"));
    });
  };
  return h(Modal, { onClose: props.onClose },
    modalTitle("download", "accent", t("md218")),
    result
      ? h(React.Fragment, null,
          h("p", null, t("xm05", { size: result.size })),
          h("div", { className: "kf-raw" }, result.path),
          h("p", { style: { marginTop: "10px" } }, t("md219")),
          h("div", { className: "kf-rowend" }, h(Btn, { onClick: props.onClose }, t("md220"))))
      : h(React.Fragment, null,
          h("p", null, t("md221")),
          h(Field, { label: t("md222") },
            h("input", { className: "kf-input", type: "password", value: password,
              onChange: (e) => setPassword(e.target.value) })),
          err ? h("div", { className: "kf-err" }, err) : null,
          h("div", { className: "kf-rowend" },
            h(Btn, { onClick: props.onClose }, t("md223")),
            h(Btn, { solid: true, disabled: working || !password, onClick: go }, working ? t("md224") : t("md225")))));
}

function ImportModal(props) {
  const [password, setPassword] = useState("");
  const [path, setPath] = useState("");
  const [fileB64, setFileB64] = useState("");
  const [fileName, setFileName] = useState("");
  const [fileSize, setFileSize] = useState(0);
  const [err, setErr] = useState("");
  const [done, setDone] = useState(null);
  const [working, setWorking] = useState(false);

  const MAX_BYTES = 2 * 1024 * 1024;

  const onFile = (e) => {
    const file = e.target.files && e.target.files[0];
    setErr("");
    setDone(null);
    if (!file) { setFileB64(""); setFileName(""); setFileSize(0); return; }
    if (file.size > MAX_BYTES) {
      setFileB64(""); setFileName(file.name); setFileSize(file.size);
      setErr(t("md226"));
      return;
    }
    setFileName(file.name);
    setFileSize(file.size);
    file.arrayBuffer().then((buf) => {
      setFileB64(toBase64(buf));
    }).catch(() => {
      setFileB64("");
      setErr(t("md227"));
    });
  };

  const go = () => {
    setErr("");
    setWorking(true);
    const payload = fileB64
      ? { password, file_b64: fileB64, file_name: fileName }
      : { password, path };
    api("/import", payload).then((r) => {
      setWorking(false);
      if (r.ok) setDone(r); else setErr(r.msg || t("md228"));
    });
  };

  const ready = !!password && (!!fileB64 || !!path.trim());

  return h(Modal, { onClose: props.onClose },
    modalTitle("upload", "accent", t("md229")),
    done
      ? h(React.Fragment, null,
          h("p", null, done.msg || t("md230")),
          h("div", { className: "kf-rowend" },
            h(Btn, { solid: true, onClick: () => { props.onClose(); props.onChanged(); } }, t("md231"))))
      : h(React.Fragment, null,
          h("p", null, t("import.hint")),
          h(Field, { label: t("md233") },
            h("input", { type: "file", accept: ".skex", className: "kf-file", onChange: onFile })),
          fileName
            ? h("div", { className: "kf-hint" }, fileName + (fileSize ? " · " + Math.round(fileSize / 1024) + " KB" : ""))
            : null,
          h(Field, { label: t("md234") },
            h("input", { className: "kf-input", value: path, placeholder: "~/Downloads/shiftkey-….skex",
              onChange: (e) => setPath(e.target.value) })),
          h(Field, { label: t("md235") },
            h("input", { className: "kf-input", type: "password", value: password,
              onChange: (e) => setPassword(e.target.value) })),
          err ? h("div", { className: "kf-err" }, err) : null,
          h("div", { className: "kf-rowend" },
            h(Btn, { onClick: props.onClose }, t("md236")),
            h(Btn, { solid: true, disabled: working || !ready, onClick: go },
              working ? t("md237") : t("md238")))));
}

function TextModal(props) {
  const [value, setValue] = useState(props.initial || "");
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const go = () => {
    const v = value.trim();
    if (!v) { setErr(t("md239")); return; }
    setWorking(true);
    props.onSubmit(v).then((r) => {
      setWorking(false);
      if (r && r.ok) props.onClose();
      else setErr((r && r.msg) || t("md240"));
    });
  };
  return h(Modal, { onClose: props.onClose },
    modalTitle("edit", "accent", props.title),
    props.hint ? h("p", null, props.hint) : null,
    h(Field, { label: props.label || t("md241") },
      h("input", { className: "kf-input", value, onChange: (e) => setValue(e.target.value),
        onKeyDown: (e) => { if (e.key === "Enter") go(); } })),
    err ? h("div", { className: "kf-err" }, err) : null,
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose }, t("md242")),
      h(Btn, { solid: true, disabled: working, onClick: go }, props.confirm || t("md243"))));
}

function ConfirmModal(props) {
  return h(Modal, { onClose: props.onClose },
    modalTitle(props.icon || "info", props.tone || "accent", props.title),
    h("p", null, props.text),
    props.hint ? h("div", { className: "kf-callout" }, h(Ico, { n: "info", s: 14 }), props.hint) : null,
    props.notice ? h("div", { className: "kf-warn" }, props.notice) : null,
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose }, t("md244")),
      h(Btn, { solid: !props.danger, danger: !!props.danger, onClick: props.onConfirm }, props.confirm || t("md245"))));
}

function UsageExportModal(props) {
  const [range, setRange] = useState("this_month");
  const [result, setResult] = useState(null);
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const go = () => {
    setErr("");
    setWorking(true);
    api("/usage-export", { range }).then((r) => {
      setWorking(false);
      if (r.ok) setResult(r); else setErr(r.msg || t("md217"));
    });
  };
  return h(Modal, { onClose: props.onClose },
    modalTitle("chart", "accent", t("usage_export.open")),
    result
      ? h(React.Fragment, null,
          h("p", null, t("usage_export.done", { rows: result.rows })),
          h("div", { className: "kf-raw", "data-testid": "usage-export-path" }, result.path),
          h("p", { style: { marginTop: "10px" } }, t("usage_export.note")),
          h("div", { className: "kf-rowend" }, h(Btn, { onClick: props.onClose }, t("md220"))))
      : h(React.Fragment, null,
          h(Field, { label: t("usage_export.open") },
            h("select", { className: "kf-input", value: range,
              onChange: (e) => setRange(e.target.value),
              "data-testid": "usage-export-range" },
              h("option", { value: "this_month" }, t("usage_export.range_this_month")),
              h("option", { value: "last_month" }, t("usage_export.range_last_month")),
              h("option", { value: "last_30_days" }, t("usage_export.range_last_30_days")))),
          h("div", { className: "kf-fine" }, t("usage_export.note")),
          err ? h("div", { className: "kf-err" }, err) : null,
          h("div", { className: "kf-rowend" },
            h(Btn, { onClick: props.onClose }, t("md223")),
            h(Btn, { solid: true, disabled: working, onClick: go }, working ? t("md224") : t("md225")))));
}

export { RegionModal, ExportModal, ImportModal, TextModal, ConfirmModal, UsageExportModal };
