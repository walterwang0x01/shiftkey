import {
  React, h, useState, useEffect, useRef,
  api, Btn, Modal, Field,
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
      props.onToast("已经有一次登录在等你确认，接着用它", true);
    } else {
      setErr(r.msg || r.reason || "无法开始登录");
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
        props.onToast(r.session && r.session.message ? r.session.message : "已取消登录", false);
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
    const done = (ok) => props.onToast(ok ? "链接已复制" : "复制失败：点一下链接全选，再按 Cmd+C", ok);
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
        setErr(c.msg || "上一次登录没能结束，请稍后再试");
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
      props.onToast(r.msg || (r.ok ? "已打开" : "打不开无痕窗口"), !!r.ok);
    });
  };

  const rename = () => {
    const n = newName.trim();
    if (!n) { setErr("名字不能为空"); return; }
    setWorking(true);
    api("/rename", { name: session.saved_as, new_name: n }).then((r) => {
      setWorking(false);
      if (r.ok) {
        setSession(Object.assign({}, session, { saved_as: n }));
        setRenameOpen(false);
        props.onToast("已改名为「" + n + "」", true);
        props.onChanged();
      } else setErr(r.msg || "改名失败");
    });
  };

  const status = session && session.status;
  let body;

  if (!session) {
    body = h(React.Fragment, null,
      h("p", null, isRelogin
        ? "给「" + targetName + "」重新登录一次，名字和原来的 Kiro 区域都不变。不会影响你现在的账号和正在跑的对话。"
        : "不会影响你现在的账号和正在跑的对话。登上后存成一份备份，要用时再点「切换」。"),
      isRelogin ? null : h(React.Fragment, null,
        h(Field, { label: "公司登录链接（可不填）" },
          h("input", { className: "kf-input", value: link, "data-testid": "login-company-link-input",
            placeholder: "https://你的公司.awsapps.com/start/",
            onChange: (e) => setLink(e.target.value) })),
        h("div", { className: "kf-hint" },
          "公司分的号才要填，每家公司不一样。不知道的话问管理员，或在登着公司号的电脑上运行 kiro-cli whoami，括号里那串就是。不填和以前一样。"),
        saved
          ? h("div", { className: "kf-rowstart" },
              h(Btn, { quiet: true, "data-testid": "login-company-link-clear", onClick: forgetLink }, "清除记住的链接"))
          : null),
      h(Field, { label: "登录区域" },
        h("select", { className: "kf-select", value: choice, onChange: (e) => setChoice(e.target.value) },
          known.map((r) => h("option", { key: r, value: r }, r)),
          h("option", { value: "__custom" }, "其他，手动输入"))),
      h("div", { className: "kf-hint" },
        "公司登录系统所在的区域，一般不用改。它不是 Kiro 区域：美国、欧洲在列表里用「切换区域」换。"),
      choice === "__custom"
        ? h(Field, { label: "区域名" },
            h("input", { className: "kf-input", value: custom, placeholder: "如 us-west-2",
              onChange: (e) => setCustom(e.target.value) }))
        : null,
      err ? h("div", { className: "kf-err" }, err) : null,
      h("div", { className: "kf-rowend" },
        h(Btn, { onClick: cancel }, "取消"),
        h(Btn, { solid: true, disabled: working || !region, onClick: start }, working ? "启动中…" : "开始登录")));
  } else if (status === "waiting" && session.email) {
    // 网页上已经批准、登上了：kiro-cli 在取这个账号能用的 Kiro 区域，再等几秒
    body = h(React.Fragment, null,
      h("p", null, "已登上「" + session.email + "」，正在选 Kiro 区域…"),
      h("div", { className: "kf-wait" }, "请稍等，不用再做什么。"),
      h("div", { className: "kf-rowend" }, h(Btn, { onClick: cancel }, "取消登录")));
  } else if (status === "waiting") {
    body = h(React.Fragment, null,
      session.code
        ? h("div", { className: "kf-code" }, session.code)
        : null,
      // 链接只给看和复制，不做成可点的——点了会用平时的浏览器打开，登上的还是现在的号
      session.url
        ? h(React.Fragment, null,
            h("div", { className: "kf-url", title: "点一下全选，可以复制" }, session.url),
            h("div", { className: "kf-rowstart" },
              h(Btn, { quiet: true, onClick: copyUrl }, "复制链接"),
              h(Btn, { quiet: true, disabled: working, onClick: restart }, "换个验证码")))
        : null,
      session.url || session.code
        ? null
        : h("div", { className: "kf-raw" }, (session.raw || []).join("\n") || "登录进程还没有输出…"),
      session.url
        ? h("div", { className: "kf-warn" },
            "浏览器里一般还登着你现在的账号，直接打开会登上同一个号。请点「用无痕窗口打开」，在新开的窗口里用另一个账号登录。"
            + "第一次点时 macOS 会问能不能控制 Chrome，点「好」。"
            + "网页提示「代码无效」时，点「换个验证码」，以这里显示的验证码为准。")
        : null,
      err ? h("div", { className: "kf-err", style: { margin: "0 0 8px" } }, err) : null,
      h("div", { className: "kf-wait" }, "等待确认…"),
      h("div", { className: "kf-rowend" },
        session.url
          ? h(Btn, { solid: true, disabled: working, onClick: openPrivate }, "用无痕窗口打开")
          : null,
        h(Btn, { onClick: cancel }, "取消登录")));
  } else if (status === "added") {
    const saved = session.saved_as || "";
    body = h(React.Fragment, null,
      h("p", null, session.message || ("新账号已存为「" + saved + "」。你现在的账号没变，要用它时在列表里点「切换」。")),
      renameOpen
        ? h(React.Fragment, null,
            h(Field, { label: "新名字" },
              h("input", { className: "kf-input", value: newName,
                onChange: (e) => setNewName(e.target.value) })),
            err ? h("div", { className: "kf-err" }, err) : null,
            h("div", { className: "kf-rowend" },
              h(Btn, { onClick: () => { setRenameOpen(false); setErr(""); } }, "取消"),
              h(Btn, { solid: true, disabled: working, onClick: rename }, "改名")))
        : h("div", { className: "kf-rowend" },
            isRelogin ? null : h(Btn, { onClick: () => { setNewName(saved); setErr(""); setRenameOpen(true); } }, "改名"),
            h(Btn, { solid: true, onClick: () => { props.onClose(); props.onChanged(); } }, "关闭")));
  } else {
    body = h(React.Fragment, null,
      h("p", null, session.message || "登录没有完成"),
      // 还没拿到验证码就失败了，或登录新账号时登录进程自己退出了：把 kiro-cli 自己说的话给用户看
      session.raw && session.raw.length && (!session.code || status === "failed")
        ? h("div", { className: "kf-raw" }, session.raw.join("\n"))
        : null,
      err ? h("div", { className: "kf-err" }, err) : null,
      h("div", { className: "kf-rowend" },
        h(Btn, { disabled: working, onClick: restart }, "重新开始"),
        h(Btn, { onClick: () => { props.onClose(); props.onChanged(); } }, "关闭")));
  }

  return h(Modal, { onClose: cancel },
    h("h3", null, isRelogin ? "重新登录「" + targetName + "」" : "登录新账号"),
    body);
}

export { LoginModal };
