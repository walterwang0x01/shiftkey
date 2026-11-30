import {
  React, h, useState, useEffect,
  CRON_NOTICE, api, toBase64, Btn, Modal, Field, fmtN, fmtSeen,
} from "./core.mjs";
import { regionShort } from "./format.mjs";

// 区域那一行下面的额度：没看到过就直说，不显示数字
function regionCredit(p) {
  const c = p.credits;
  if (!c || typeof c.used !== "number" || typeof c.limit !== "number") {
    return h("div", { className: "kf-line" }, "还没看到过这个区域的额度");
  }
  return h("div", null,
    h("div", { className: "kf-line" }, "额度 ", h("b", null, fmtN(c.used) + " / " + fmtN(c.limit)),
      c.resets ? "，" + c.resets + " 重置" : ""),
    h("div", { className: "kf-line", style: { marginTop: "0" } },
      fmtSeen(c.seen_at) + " 看到" + (p.active ? "" : "，可能已变化")));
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
      setMsg(r && !r.ok ? (r.msg || "读不到区域") : "");
    });
    return () => { alive = false; };
  }, []);

  const pick = (p) => {
    setErr("");
    setWorking(p.arn);
    api("/profile", { arn: p.arn }).then((r) => {
      setWorking("");
      if (r.ok) { props.onToast(r.notice || r.msg || "已切换区域", true); props.onClose(); props.onChanged(); }
      else if (r.busy) setErr((r.reason || "有任务在运行") + ((r.sessions || []).length ? "：" + r.sessions.map((s) => s.title).join("、") : ""));
      else setErr(r.msg || "切换失败");
    });
  };

  const busy = !!props.busy;
  const close = () => { if (!working) props.onClose(); };
  let body;
  if (list === null) {
    body = h("div", { className: "kf-wait" }, "正在读取这个账号的 Kiro 区域…（要几秒）");
  } else if (!list.length) {
    body = h("div", { className: "kf-err" }, msg || "这个账号没有可选的 Kiro 区域");
  } else {
    body = h("div", null, list.map((p) => h("div", { key: p.arn, className: "kf-region" },
      h("div", null,
        h("div", { className: "kf-name" }, regionShort(p)),
        h("div", { className: "kf-mail" }, p.name),
        regionCredit(p)),
      p.active
        ? h("span", { className: "kf-cur" }, h("span", { className: "kf-dot on" }), "使用中")
        : h(Btn, { disabled: busy || !!working, onClick: () => pick(p) }, working === p.arn ? "切换中…" : "切换"))));
  }

  return h(Modal, { onClose: close },
    h("h3", null, "切换 Kiro 区域"),
    h("p", null, "还是这个账号，换的是用哪个区域的额度。每个区域的额度分开算，换区域不用重新登录。"),
    body,
    busy ? h("div", { className: "kf-warn", style: { marginTop: "12px" } },
      (props.busyLabel || "有任务在运行") + "。等它们结束，才能切换区域。") : null,
    h("div", { className: "kf-warn", style: { marginTop: busy ? "0" : "12px" } }, CRON_NOTICE),
    err ? h("div", { className: "kf-err" }, err) : null,
    h("div", { className: "kf-rowend" }, h(Btn, { disabled: !!working, onClick: close }, "关闭")));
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
      if (r.ok) setResult(r); else setErr(r.msg || "导出失败");
    });
  };
  return h(Modal, { onClose: props.onClose },
    h("h3", null, "导出"),
    result
      ? h(React.Fragment, null,
          h("p", null, "已导出 " + result.size + " 字节。文件路径："),
          h("div", { className: "kf-raw" }, result.path),
          h("p", { style: { marginTop: "10px" } }, "密码不写进文件，忘记密码就解不开。"),
          h("div", { className: "kf-rowend" }, h(Btn, { onClick: props.onClose }, "关闭")))
      : h(React.Fragment, null,
          h("p", null, "所有账号备份打包成一个文件，AES-256-GCM 加密。"),
          h(Field, { label: "密码" },
            h("input", { className: "kf-input", type: "password", value: password,
              onChange: (e) => setPassword(e.target.value) })),
          err ? h("div", { className: "kf-err" }, err) : null,
          h("div", { className: "kf-rowend" },
            h(Btn, { onClick: props.onClose }, "取消"),
            h(Btn, { solid: true, disabled: working || !password, onClick: go }, working ? "导出中…" : "导出"))));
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
      setErr("文件太大（上限 2 MB）");
      return;
    }
    setFileName(file.name);
    setFileSize(file.size);
    file.arrayBuffer().then((buf) => {
      setFileB64(toBase64(buf));
    }).catch(() => {
      setFileB64("");
      setErr("读不了这个文件");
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
      if (r.ok) setDone(r); else setErr(r.msg || "导入失败");
    });
  };

  const ready = !!password && (!!fileB64 || !!path.trim());

  return h(Modal, { onClose: props.onClose },
    h("h3", null, "导入"),
    done
      ? h(React.Fragment, null,
          h("p", null, done.msg || "导入完成"),
          h("div", { className: "kf-rowend" },
            h(Btn, { solid: true, onClick: () => { props.onClose(); props.onChanged(); } }, "好")))
      : h(React.Fragment, null,
          h("p", null, "同名账号不覆盖，会被跳过。"),
          h(Field, { label: "选择导出文件" },
            h("input", { type: "file", accept: ".kfex", className: "kf-file", onChange: onFile })),
          fileName
            ? h("div", { className: "kf-hint" }, fileName + (fileSize ? " · " + Math.round(fileSize / 1024) + " KB" : ""))
            : null,
          h(Field, { label: "或者填文件路径（备用）" },
            h("input", { className: "kf-input", value: path, placeholder: "~/Downloads/kirofather-….kfex",
              onChange: (e) => setPath(e.target.value) })),
          h(Field, { label: "密码" },
            h("input", { className: "kf-input", type: "password", value: password,
              onChange: (e) => setPassword(e.target.value) })),
          err ? h("div", { className: "kf-err" }, err) : null,
          h("div", { className: "kf-rowend" },
            h(Btn, { onClick: props.onClose }, "取消"),
            h(Btn, { solid: true, disabled: working || !ready, onClick: go },
              working ? "导入中…" : "导入"))));
}

function TextModal(props) {
  const [value, setValue] = useState(props.initial || "");
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const go = () => {
    const v = value.trim();
    if (!v) { setErr("不能为空"); return; }
    setWorking(true);
    props.onSubmit(v).then((r) => {
      setWorking(false);
      if (r && r.ok) props.onClose();
      else setErr((r && r.msg) || "操作失败");
    });
  };
  return h(Modal, { onClose: props.onClose },
    h("h3", null, props.title),
    props.hint ? h("p", null, props.hint) : null,
    h(Field, { label: props.label || "名字" },
      h("input", { className: "kf-input", value, onChange: (e) => setValue(e.target.value),
        onKeyDown: (e) => { if (e.key === "Enter") go(); } })),
    err ? h("div", { className: "kf-err" }, err) : null,
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose }, "取消"),
      h(Btn, { solid: true, disabled: working, onClick: go }, props.confirm || "确定")));
}

function ConfirmModal(props) {
  return h(Modal, { onClose: props.onClose },
    h("h3", null, props.title),
    h("p", null, props.text),
    props.notice ? h("div", { className: "kf-warn" }, props.notice) : null,
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onClose }, "取消"),
      h(Btn, { solid: true, onClick: props.onConfirm }, props.confirm || "确定")));
}

export { RegionModal, ExportModal, ImportModal, TextModal, ConfirmModal };
