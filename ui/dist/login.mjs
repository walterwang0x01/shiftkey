import { t } from "./i18n.mjs";
import {
  React, h, useState, useEffect, useRef,
  api, Btn, Modal, Field, modalTitle,
} from "./core.mjs";

// ---------- 登录新账号 ----------
function LoginModal(props) {
  const presetRegion = props.region || "";
  const mode = props.mode || "add";
  const targetName = props.name || "";
  const isRelogin = mode === "relogin";
  const known = props.regions || [];
  const [choice, setChoice] = useState(known.indexOf(presetRegion) >= 0 ? presetRegion : (presetRegion ? "__custom" : (known[0] || "__custom")));
  const [custom, setCustom] = useState(known.indexOf(presetRegion) >= 0 ? "" : presetRegion);
  const [link, setLink] = useState("");
  const [saved, setSaved] = useState("");   // 本机记住的公司登录链接
  const [session, setSession] = useState(null);
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const timer = useRef(null);
  const restarting = useRef(false);   // 正在换验证码：旧那次的轮询结果一律不要
  const polling = useRef(false);      // 上一次查状态还没回来，就先不发下一次，免得在后台排长队

  const region = choice === "__custom" ? custom.trim() : choice;

  const stop = () => { if (timer.current) { clearInterval(timer.current); timer.current = null; } };

  useEffect(() => stop, []);

  // 打开框时读本机记住的公司登录链接（只在登录新账号时）
  useEffect(() => {
    if (isRelogin) return;
    api("/login/company-link").then((r) => {
      if (!r || !r.start_url) return;
      setLink(r.start_url);
      setSaved(r.start_url);
      if (r.region) {
        if (known.indexOf(r.region) >= 0) setChoice(r.region);
        else { setChoice("__custom"); setCustom(r.region); }
      }
    });
  }, []);

  const forgetLink = () => {
    api("/login/company-link/forget", {}).then((r) => {
      if (r && r.ok) { setLink(""); setSaved(""); }
    });
  };

  const loginBody = () => ({ region: region, mode: mode, name: targetName, start_url: link.trim() });

  // 处理「开始登录」的结果。后台说已经有一次同样的登录在等确认、并把它带回来时，
  // 直接接着用那一次，不当成出错（多半是上一次点了「开始登录」还没回来，又点了一次）
  const took = (r, fallback) => {
    const s = r.session || fallback;
    if (s) setSession(s);
    if (r.ok) return;
    if (r.session && r.session.status === "waiting") {
      props.onToast(t("lg162"), true);
    } else {
      setErr(r.msg || r.reason || t("lg163"));
    }
  };

  const start = () => {
    setErr("");
    setWorking(true);
    api("/login/start", loginBody())
      .then((r) => took(r))
      .finally(() => setWorking(false));
  };

  useEffect(() => {
    if (!session || session.status !== "waiting") { stop(); return; }
    const sid = session.id;
    timer.current = setInterval(() => {
      if (restarting.current || polling.current) return;
      polling.current = true;
      api("/login/status?id=" + encodeURIComponent(sid)).then((r) => {
        polling.current = false;
        if (!r.session || restarting.current) return;
        // 只认当前这一次：换过验证码后，旧那次晚到的结果不能把新的盖掉。
        // 状态一变（不再是 waiting），上面的 effect 会重跑并停掉轮询。
        setSession((cur) => (cur && cur.id === r.session.id ? r.session : cur));
      });
    }, 1500);
    return stop;
  }, [session && session.id, session && session.status]);

  const cancel = () => {
    stop();
    if (session && session.status === "waiting") {
      api("/login/cancel", { id: session.id }).then((r) => {
        props.onToast(r.session && r.session.message ? r.session.message : t("lg164"), false);
        props.onClose();
        props.onChanged();
      });
    } else {
      props.onClose();
    }
  };

  const copyUrl = () => {
    const text = session && session.url;
    if (!text) return;
    const done = (ok) => props.onToast(ok ? t("lg165") : t("lg166"), ok);
    try {
      navigator.clipboard.writeText(text).then(() => done(true), () => done(false));
    } catch (e) {
      done(false);
    }
  };

  // 换个验证码 / 重新开始：先结束这一次（为它开的无痕窗口会一起关掉），再用同样的设置重新登录
  const restart = () => {
    const old = session;
    setErr("");
    setWorking(true);
    restarting.current = true;
    const done = () => { restarting.current = false; setWorking(false); };
    const ended = old.status === "waiting"
      ? api("/login/cancel", { id: old.id })
      : Promise.resolve({ ok: true, session: old });
    ended.then((c) => {
      const s = c.session;
      if (!s || s.status === "waiting") {                       // 上一次没结束掉：不开新的
        done();
        setErr(c.msg || t("lg167"));
        return;
      }
      if (s.status === "added") {                                // 恰好刚登上：显示结果，不再重来
        done();
        setSession(s);
        return;
      }
      stop();
      api("/login/start", loginBody()).then((r) => {
        took(r, s);
        done();
      });
    });
  };

  const openPrivate = () => {
    setWorking(true);
    api("/login/open-private", { id: session.id }).then((r) => {
      setWorking(false);
      props.onToast(r.msg || (r.ok ? t("lg168") : t("lg169")), !!r.ok);
    });
  };

  const rename = () => {
    const n = newName.trim();
    if (!n) { setErr(t("lg170")); return; }
    setWorking(true);
    api("/rename", { name: session.saved_as, new_name: n }).then((r) => {
      setWorking(false);
      if (r.ok) {
        setSession(Object.assign({}, session, { saved_as: n }));
        setRenameOpen(false);
        props.onToast(t("xl01", { name: n }), true);
        props.onChanged();
      } else setErr(r.msg || t("lg171"));
    });
  };

  const status = session && session.status;
  let body;

  if (!session) {
    body = h(React.Fragment, null,
      h("p", null, isRelogin
        ? t("xl02", { name: targetName })
        : t("lg172")),
      isRelogin ? null : h(React.Fragment, null,
        h(Field, { label: t("lg173") },
          h("input", { className: "kf-input", value: link, "data-testid": "login-company-link-input",
            placeholder: t("lg174"),
            onChange: (e) => setLink(e.target.value) })),
        h("div", { className: "kf-hint" },
          t("lg175")),
        saved
          ? h("div", { className: "kf-rowstart" },
              h(Btn, { quiet: true, "data-testid": "login-company-link-clear", onClick: forgetLink }, t("lg176")))
          : null),
      h(Field, { label: t("lg177") },
        h("select", { className: "kf-select", value: choice, onChange: (e) => setChoice(e.target.value) },
          known.map((r) => h("option", { key: r, value: r }, r)),
          h("option", { value: "__custom" }, t("lg178")))),
      h("div", { className: "kf-hint" },
        t("lg179")),
      choice === "__custom"
        ? h(Field, { label: t("lg180") },
            h("input", { className: "kf-input", value: custom, placeholder: t("lg181"),
              onChange: (e) => setCustom(e.target.value) }))
        : null,
      err ? h("div", { className: "kf-err" }, err) : null,
      h("div", { className: "kf-rowend" },
        h(Btn, { onClick: cancel }, t("lg182")),
        h(Btn, { solid: true, disabled: working || !region, onClick: start }, working ? t("lg183") : t("lg184"))));
  } else if (status === "waiting" && session.email) {
    // 网页上已经批准、登上了：kiro-cli 在取这个账号能用的 Kiro 区域，再等几秒
    body = h(React.Fragment, null,
      h("p", null, t("xl03", { email: session.email })),
      h("div", { className: "kf-wait" }, t("lg185")),
      h("div", { className: "kf-rowend" }, h(Btn, { onClick: cancel }, t("lg186"))));
  } else if (status === "waiting") {
    body = h(React.Fragment, null,
      session.code
        ? h("div", { className: "kf-code" }, session.code)
        : null,
      // 链接只给看和复制，不做成可点的——点了会用平时的浏览器打开，登上的还是现在的号
      session.url
        ? h(React.Fragment, null,
            h("div", { className: "kf-url", title: t("lg187") }, session.url),
            h("div", { className: "kf-rowstart" },
              h(Btn, { quiet: true, onClick: copyUrl }, t("lg188")),
              h(Btn, { quiet: true, disabled: working, onClick: restart }, t("lg189"))))
        : null,
      session.url || session.code
        ? null
        : h("div", { className: "kf-raw" }, (session.raw || []).join("\n") || t("lg190")),
      session.url
        ? h("div", { className: "kf-warn" },
            t("lg191")
            + t("xl04") + t("xl05"))
        : null,
      err ? h("div", { className: "kf-err", style: { margin: "0 0 8px" } }, err) : null,
      h("div", { className: "kf-wait" }, t("lg192")),
      h("div", { className: "kf-rowend" },
        session.url
          ? h(Btn, { solid: true, disabled: working, onClick: openPrivate }, t("lg193"))
          : null,
        h(Btn, { onClick: cancel }, t("lg194"))));
  } else if (status === "added") {
    const saved = session.saved_as || "";
    body = h(React.Fragment, null,
      h("p", null, session.message || t("xl06", { name: saved })),
      renameOpen
        ? h(React.Fragment, null,
            h(Field, { label: t("lg195") },
              h("input", { className: "kf-input", value: newName,
                onChange: (e) => setNewName(e.target.value) })),
            err ? h("div", { className: "kf-err" }, err) : null,
            h("div", { className: "kf-rowend" },
              h(Btn, { onClick: () => { setRenameOpen(false); setErr(""); } }, t("lg196")),
              h(Btn, { solid: true, disabled: working, onClick: rename }, t("lg197"))))
        : h("div", { className: "kf-rowend" },
            isRelogin ? null : h(Btn, { onClick: () => { setNewName(saved); setErr(""); setRenameOpen(true); } }, t("lg198")),
            h(Btn, { solid: true, onClick: () => { props.onClose(); props.onChanged(); } }, t("lg199"))));
  } else {
    body = h(React.Fragment, null,
      h("p", null, session.message || t("lg200")),
      // 还没拿到验证码就失败了，或登录新账号时登录进程自己退出了：把 kiro-cli 自己说的话给用户看
      session.raw && session.raw.length && (!session.code || status === "failed")
        ? h("div", { className: "kf-raw" }, session.raw.join("\n"))
        : null,
      err ? h("div", { className: "kf-err" }, err) : null,
      h("div", { className: "kf-rowend" },
        h(Btn, { disabled: working, onClick: restart }, t("lg201")),
        h(Btn, { onClick: () => { props.onClose(); props.onChanged(); } }, t("lg202"))));
  }

  return h(Modal, { onClose: cancel },
    modalTitle(isRelogin ? "lock" : "user", "accent", isRelogin ? t("xl07", { name: targetName }) : t("xl08")),
    body);
}

export { LoginModal };
