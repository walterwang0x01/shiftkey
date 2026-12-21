/* ShiftKey 侧边栏 v2（静态原型）
   - React 来自 vendor/ 里的本地文件，下面一行模拟 Kiro Crew 注入的 window.__kirocrew_modules。
   - 真实 Kiro Crew 里只有 React 的 createElement 能用，这里也只用 h = React.createElement，没有 JSX、没有别的库。
   - 所有颜色都来自主题变量（theme.css 模拟），本文件和 app.css 里没有颜色值。
   - 所有数据和动作都是假的。 */
(function () {
  window.__kirocrew_modules = { react: window.React };
  var React = window.__kirocrew_modules.react;
  var h = React.createElement;
  var useState = React.useState, useEffect = React.useEffect, useRef = React.useRef;
  var D = window.SK_DATA;

  /* ---------- 小工具 ---------- */
  var fmtN = function (n) { return Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 0 }); };
  var fmtUSD = function (n) { return "$" + Number(n).toFixed(2); };
  var REG = { us: "美国", eu: "欧洲" };
  var key = function (s) { return s.name + "|" + s.region; };

  var P = {
    check: "M5 12.5l4.5 4.5L19 7.5", alert: "M12 4l9 16H3L12 4zM12 10v4M12 17.5v.01", x: "M6 6l12 12M18 6L6 18",
    dots: "M5 12h.01M12 12h.01M19 12h.01", refresh: "M20 11a8 8 0 10-2.3 6.1M20 5v6h-6", plus: "M12 5v14M5 12h14",
    chev: "M9 6l6 6-6 6", down: "M6 9l6 6 6-6", up: "M6 15l6-6 6 6",
    clock: "M12 7v5l3 2M12 21a9 9 0 100-18 9 9 0 000 18z", lock: "M7 11V8a5 5 0 0110 0v3M6 11h12v9H6z",
    minus: "M6 12h12", info: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v5M12 8v.01",
    grip: "M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01",
    search: "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4", copy: "M9 9h10v11H9zM5 15V4h10",
    swap: "M7 7h12l-3-3M17 17H5l3 3", bolt: "M13 3L5 14h6l-1 7 8-11h-6l1-7z",
    user: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0", edit: "M4 20l4-1 11-11-3-3L5 16l-1 4z",
    trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13", chart: "M4 20V4M4 20h16M8 15l4-5 3 3 4-6",
    note: "M5 4h14v12l-5 4H5zM9 9h6M9 13h3", eyeoff: "M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6zM4 4l16 16",
    save: "M5 4h12l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6", upload: "M12 16V4M7 9l5-5 5 5M5 20h14",
    download: "M12 4v12M7 11l5 5 5-5M5 20h14",
    globe: "M12 21a9 9 0 100-18 9 9 0 000 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
    pulse: "M3 12h4l3-7 4 14 3-7h4", bell: "M6 17V11a6 6 0 0112 0v6l2 2H4zM10 21h4",
    sliders: "M4 7h10M18 7h2M4 17h2M10 17h10M14 5v4M6 15v4", external: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
    cloudoff: "M4 4l16 16M8 8a5 5 0 00-1 9h10M18 17a4 4 0 00-1-7.8 5.5 5.5 0 00-5-3.2", stack: "M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5"
  };
  function Ico(p) {
    var s = p.s || 14;
    return h("svg", { className: "ico", width: s, height: s, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
      strokeWidth: p.w || 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true" },
      h("path", { d: P[p.n] }));
  }
  function Btn(p) {
    var cls = "btn" + (p.kind ? " " + p.kind : "") + (p.sm ? " sm" : "") + (p.icon ? " icon" : "");
    var rest = { className: cls, type: "button", onClick: p.onClick, disabled: p.disabled, title: p.title, "aria-label": p.label, "data-t": p.t };
    return h("button", rest, p.i ? h(Ico, { n: p.i, s: p.is || 14 }) : null, p.children);
  }
  function Pill(p) {
    return h("span", { className: "pill " + (p.tone || ""), title: p.title }, p.i ? h(Ico, { n: p.i, s: 11 }) : null, p.children);
  }
  function Bar(p) {
    var v = Math.min(100, Math.max(0, p.pct || 0));
    return h("span", { className: "bar " + (p.tone || "") + (p.lg ? " lg" : ""), role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(v) },
      h("i", { style: { width: v + "%" } }));
  }

  /* ---------- 弹窗外壳 ---------- */
  function Modal(p) {
    useEffect(function () {
      var f = function (e) { if (e.key === "Escape") p.onClose(); };
      document.addEventListener("keydown", f);
      return function () { document.removeEventListener("keydown", f); };
    }, []);
    return h("div", { className: "mask", onMouseDown: function (e) { if (e.target === e.currentTarget) p.onClose(); }, "data-modal": p.id || "" },
      h("div", { className: "modal", role: "dialog", "aria-modal": "true", "aria-label": p.title },
        p.icon ? h("div", { className: "modal-head" }, h("span", { className: "iconbadge " + (p.tone || "") }, h(Ico, { n: p.icon, s: 18 })), h("h3", null, p.title))
          : h("h3", null, p.title),
        h("div", { className: "body" }, p.children),
        p.footer ? h("div", { className: "foot" }, p.footer) : null));
  }

  /* ---------- 额度状态：一格一行 ---------- */
  function cellInfo(a, region, data) {
    var slot = data.slots.find(function (s) { return s.name === a.name && s.region === region; });
    var info = { slot: slot, text: "", tone: "", icon: null, pct: null, left: null, canSwitch: false, current: !!(slot && slot.current), blocked: false, title: "" };
    var old = function () { var r = slot && slot.reading; return r ? "读不到 上次 " + r.pct + "% " + r.seen : "还没读到"; };
    if (a.duplicate_of) { info.text = "和「" + a.duplicate_of + "」是同一个账号，可以删掉"; info.blocked = true; info.tone = "off"; info.icon = "minus"; return info; }
    if (a.no_region) { info.text = "没选区域"; info.blocked = true; info.tone = "off"; info.icon = "minus"; return info; }
    if (!slot) { info.text = "没开"; info.title = "这个账号没开这个区域"; info.blocked = true; info.tone = "off"; info.icon = "minus"; return info; }
    if (slot.nokiro) { info.text = "没开通 Kiro"; info.title = "Kiro 说这个账号现在没开通 Kiro，切过去也用不了。"; info.blocked = true; info.tone = "off"; info.icon = "minus"; return info; }
    var r = slot.reading;
    if (a.login_expired) {
      info.text = old(); info.title = "登录过期，先点这一行的「重新登录」。"; info.blocked = true; info.tone = "bad"; info.icon = "lock";
      if (r) { info.pct = r.pct; info.pctTone = "off"; }
      return info;
    }
    if (!r) { info.text = "还没读到"; info.tone = "off"; return info; }
    info.pct = r.pct;
    var left = Math.max(0, r.limit - r.used);
    if (slot.level === "near") { info.text = "快满 " + r.pct + "%"; info.tone = "warn"; info.icon = "alert"; info.left = left; info.pctTone = "warn"; }
    else if (slot.level === "full") { info.text = "已用完"; info.tone = "bad"; info.icon = "x"; info.pctTone = "bad"; info.title = "这格已用完，切过去也用不了"; }
    else if (slot.level === "over" && slot.overage > 0) { info.text = "超额 +" + fmtN(slot.overage) + " 约 " + fmtUSD(slot.cost); info.tone = "bad"; info.icon = "alert"; info.pctTone = "bad"; }
    else if (slot.level === "over") { info.text = "已用完，超额开着"; info.tone = "bad"; info.icon = "alert"; info.pctTone = "bad"; }
    else { info.text = "已用 " + r.pct + "%"; info.left = left; }
    info.canSwitch = !info.current && slot.level !== "full";
    return info;
  }

  function Cell(p) {
    var i = p.info, a = p.a, region = p.region;
    var barTone = i.pctTone || "";
    return h("div", { className: "cell" + (i.current ? " is-cur" : ""), "data-cell": a.name + "-" + region, title: i.title || undefined },
      h("span", { className: "rg" }, REG[region]),
      h("div", { className: "mid" },
        i.pct !== null ? h(Bar, { pct: i.pct, tone: barTone }) : null,
        h("span", { className: "txt " + i.tone }, i.icon ? h(Ico, { n: i.icon, s: 12 }) : null, i.text),
        i.left !== null ? h("span", { className: "left" }, "剩 " + fmtN(i.left)) : null),
      h("div", { className: "act" },
        i.current ? h(Pill, { tone: "accent", i: "check" }, "使用中")
          : i.canSwitch ? h(Btn, { sm: true, kind: "quiet", onClick: function () { p.onSwitch(i.slot); }, label: "切换到" + a.name + REG[region], t: "switch-" + a.name + "-" + region }, "切换") : null));
  }

  /* ---------- 页面 ---------- */
  function pickNext(data) {
    var cur = data.slots.find(function (s) { return s.current; });
    var order = data.cfg.order.slice();
    data.slots.forEach(function (s) { if (order.indexOf(key(s)) < 0) order.push(key(s)); });
    var from = cur ? order.indexOf(key(cur)) : -1;
    for (var n = 1; n <= order.length; n++) {
      var k = order[(from + n) % order.length];
      var s = data.slots.find(function (x) { return key(x) === k; });
      if (!s || s.current || !s.reading || s.nokiro || s.level !== "ok") continue;
      if (data.cfg.skip.indexOf(k) >= 0) continue;
      var acc = data.accounts.find(function (a) { return a.name === s.name; });
      if (!acc || acc.login_expired || acc.duplicate_of) continue;
      return s;
    }
    return null;
  }

  function levelCounts(data) {
    var c = { ok: 0, near: 0, used: 0, over: 0, nokiro: 0, unread: 0 };
    data.slots.forEach(function (s) {
      var a = data.accounts.find(function (x) { return x.name === s.name; });
      if (a && a.hidden) return;
      if (s.nokiro) c.nokiro++; else if (!s.reading) c.unread++; else if (s.level === "near") c.near++;
      else if (s.level === "full" || (s.level === "over" && !s.overage)) c.used++; else if (s.level === "over") c.over++; else c.ok++;
    });
    return c;
  }

  function Hero(p) {
    var d = p.data, s = d.slots.find(function (x) { return x.current; });
    var acc = d.accounts.find(function (a) { return a.current; });
    if (p.state === "loading") return h("section", { className: "card hero", "aria-busy": "true" },
      h("div", { className: "eyebrow" }, "现在"), h("div", { style: { marginTop: 12 } }, h("span", { className: "skel", style: { width: "40%" } })),
      h("div", { style: { margin: "16px 0 12px" } }, h("span", { className: "skel lg" })), h("span", { className: "skel", style: { height: 6 } }),
      h("div", { style: { marginTop: 12 } }, h("span", { className: "skel", style: { width: "70%" } })));
    if (p.state === "error") return h("section", { className: "card hero" },
      h("div", { className: "eyebrow" }, "现在"),
      h("div", { className: "hero-empty" }, h("div", { className: "big-dash" }, "—"),
        h("p", null, "读不到额度：后台没有响应")));
    if (!s) return h("section", { className: "card hero" },
      h("div", { className: "eyebrow" }, "现在"),
      h("div", { className: "hero-empty" }, h("div", { className: "big-dash" }, "—"),
        h("b", null, "kiro-cli 现在没有登录"), h("p", null, "或者还没选 Kiro 区域。登录一个账号，或把现在的登录备份下来。"),
        h("div", { className: "head-actions", style: { marginTop: 14 } },
          h(Btn, { kind: "solid", i: "plus", onClick: p.onLogin }, "登录新账号"), h(Btn, { onClick: p.onSave }, "备份当前"))));
    var r = s.reading, left = Math.max(0, r.limit - r.used), tone = s.level === "near" ? "warn" : (s.level === "full" || s.level === "over") ? "bad" : "";
    return h("section", { className: "card hero " + s.level, "data-card": "current" },
      h("div", { className: "eyebrow" }, h("span", { className: "dot ok" }), "现在"),
      h("div", { className: "hero-name" }, h("b", null, acc ? acc.name : r.email), h("span", { className: "tag" }, REG[s.region]), h("span", { className: "tag" }, r.plan)),
      h("div", { className: "hero-num" }, h("span", { className: "big " + tone }, fmtN(left)), h("small", null, "剩余 / " + fmtN(r.limit))),
      h(Bar, { pct: r.pct, tone: tone, lg: true }),
      h("div", { className: "hero-meta" },
        h("span", null, "已用 ", h("b", null, r.pct + "%"), s.overage ? "，超出 " + fmtN(s.overage) : ""),
        h("span", null, r.resets + " 重置 · " + r.seen + " 读取")),
      s.prediction ? h("div", { className: "note-line" }, h(Ico, { n: "clock", s: 13 }), s.prediction) : null,
      s.level === "near" ? h("div", { className: "note-line warn" }, h(Ico, { n: "alert", s: 13 }), "这格已用 " + r.pct + "%，快用完了") : null,
      p.crewSame ? h("div", { className: "note-line" }, h(Ico, { n: "check", s: 13 }), h("span", null, "Kiro Crew 也在用这一格 · ", h("button", { className: "link", onClick: p.onCrew }, "去 Crew 设置"))) : null);
  }

  function NextCard(p) {
    var d = p.data, n = p.next, line = d.pool.threshold;
    var auto = d.pool.enabled ? "自动切换开着，到 " + line + "% 会切到这里" : "自动切换关着，到 " + line + "% 也不会自己切";
    if (p.state === "loading") return h("section", { className: "card next" }, h("div", { className: "eyebrow" }, "下一个"), h("span", { className: "skel", style: { width: "60%" } }), h("span", { className: "skel", style: { width: "80%" } }));
    if (p.state === "error") return h("section", { className: "card next" }, h("div", { className: "eyebrow" }, "下一个"), h("span", { className: "fine" }, "读不到"));
    if (!n) return h("section", { className: "card next", "data-card": "next" },
      h("div", { className: "eyebrow" }, "下一个"),
      h("div", { className: "next-row" }, h("div", { className: "who" }, h("b", { style: { color: "var(--muted)" } }, "没有可用的格"))),
      h("div", { className: "fine" }, auto));
    var r = n.reading;
    return h("section", { className: "card next", "data-card": "next" },
      h("div", { className: "eyebrow" }, "下一个"),
      h("div", { className: "next-row" },
        h("div", { className: "who" }, h("b", null, n.name), h("span", null, REG[n.region])),
        h(Btn, { onClick: function () { p.onSwitch(n); }, i: "swap", t: "next-switch" }, "切过去")),
      h("div", { className: "next-sub" }, h(Bar, { pct: r.pct }), h("span", null, "剩 " + fmtN(r.limit - r.used) + " · 已用 " + r.pct + "%")),
      h("div", { className: "fine" }, auto));
  }

  function CrewLine(p) {
    var c = p.crew;
    if (!c) return h("div", { className: "crew" }, "Crew 用的邮箱 ", h("b", null, "—"), h("span", { className: "grow" }),
      h("button", { className: "link", onClick: p.onCrew }, "去 Crew 设置切换"));
    return h("div", { className: "crew" },
      h("span", null, "Crew 用的邮箱 ", h("b", null, c.email)), h("span", { className: "tag" }, c.region),
      c.matchesCli ? h(Pill, { tone: "ok", i: "check" }, "和 kiro-cli 同一个号") : h(Pill, { tone: "warn", i: "alert" }, "和 kiro-cli 不是同一个号"),
      h("span", { className: "grow" }),
      h("button", { className: "link", onClick: p.onCrew }, "去 Crew 设置切换"),
      !c.matchesCli ? h("div", { className: "fine", style: { flexBasis: "100%" } }, "Crew 用它自己的登录时，要去 Crew 设置里换。") : null,
      c.targetEmail ? h("div", { className: "fine", style: { flexBasis: "100%", color: "var(--warn)" } }, "上次切换到「" + c.targetEmail + "」，Crew 还在用「" + c.email + "」。过一分钟还是这样，说明 Crew 用的是它自己的登录，要换就点右边的按钮。") : null);
  }

  function Reminders(p) {
    var d = p.data, items = [];
    if (p.state === "error") items.push(h("div", { key: "e", className: "rem warn" }, h(Ico, { n: "alert", s: 14 }), h("div", { className: "rem-body" }, "读不到运行状态：没有网关地址或应用密钥，切换前会先问你")));
    if (p.state === "error") return h("div", { className: "reminders", "data-t": "reminders" }, items);
    var over = d.slots.filter(function (s) { return s.level === "over"; });
    if (over.length) items.push(h("div", { key: "o", className: "rem warn" }, h(Ico, { n: "alert", s: 14 }), h("div", { className: "rem-body" }, "超额 " + over.length + " 格 · 本月约 " + fmtUSD(over.reduce(function (n, s) { return n + s.cost; }, 0)) + "（估算）")));
    var exp = d.accounts.filter(function (a) { return a.login_expired; });
    if (exp.length) items.push(h("div", { key: "x", className: "rem bad" }, h(Ico, { n: "lock", s: 14 }),
      h("div", { className: "rem-body" }, h("span", null, "登录过期 " + exp.length + " 个"),
        exp.slice(0, 3).map(function (a) { return a.can_relogin ? h(Btn, { key: a.name, onClick: function () { p.onRelogin(a); } }, "重新登录 " + a.name) : null; }))));
    if (d.running.busy) items.push(h("div", { key: "r", className: "rem warn" }, h(Ico, { n: "clock", s: 14 }), h("div", { className: "rem-body" }, d.running.count + " 个任务在运行，切换前会先问你")));
    if (d.drift) items.push(h("div", { key: "d", className: "rem bad" }, h(Ico, { n: "x", s: 14 }), h("div", { className: "rem-body" }, "切换没有生效")));
    var lab = { error: "自动切换出错", all_full: "全都快满了", waiting: "等空下来再切" }[d.pool.status];
    if (lab) items.push(h("div", { key: "a", className: "rem " + (d.pool.status === "waiting" ? "warn" : "bad") }, h(Ico, { n: "pulse", s: 14 }),
      h("div", { className: "rem-body" }, lab + (d.pool.status === "waiting" ? "：现在这格到 " + d.pool.threshold + "% 了，等任务跑完就切（到 " + d.pool.force + "% 不再等）" : ""))));
    if (d.update) items.push(h("div", { key: "u", className: "rem info" }, h(Ico, { n: "download", s: 14 }),
      h("div", { className: "rem-body" }, "有新版本 " + d.update.latest + "（现在是 " + d.update.current + "）", h(Btn, { onClick: p.onUpdate, t: "update" }, p.updateOpen ? "收起" : "怎么更新"))));
    return items.length ? h("div", { className: "reminders", "data-t": "reminders" }, items) : null;
  }

  /* ---------- 账号行 ---------- */
  function Details(p) {
    var a = p.a, d = p.data;
    return h("div", { className: "details" },
      h("div", { className: "ident" }, h("span", null, "邮箱", h("b", null, a.email)), h("span", null, "UIN", h("b", { className: "num" }, a.uin))),
      ["us", "eu"].map(function (rg) {
        var s = d.slots.find(function (x) { return x.name === a.name && x.region === rg; });
        var r = s && s.reading;
        return h("div", { key: rg, className: "reg" },
          h("h4", null, REG[rg], r ? h("span", { className: "tag" }, r.plan) : null),
          s ? (r ? h("div", null,
              h("div", null, "已用 " + fmtN(r.used) + " / " + fmtN(r.limit) + "（" + r.pct + "%）"),
              s.overage ? h("div", { className: "bad-t" }, "超出 " + fmtN(s.overage) + " · 超额约 " + fmtUSD(s.cost) + "（估算，以账单为准）") : null,
              h("div", { className: "fine", style: { margin: 0 } }, "读取时间 " + r.seen),
              s.prediction ? h("div", { className: "fine", style: { margin: 0 } }, s.prediction) : null,
              typeof s.used24h === "number" ? h("div", { className: "fine", style: { margin: 0 } }, "最近 24 小时用了 " + fmtN(s.used24h)) : null)
            : h("div", null, s.nokiro ? "没开通 Kiro" : "还没读到"))
            : h("div", { className: "fine", style: { margin: 0 } }, a.no_region ? "没选区域" : "没开"));
      }));
  }

  function AccountRow(p) {
    var a = p.a, d = p.data, hid = !!a.hidden;
    var infos = ["us", "eu"].map(function (rg) { return cellInfo(a, rg, d); });
    var warnRow = !a.login_expired && infos.some(function (i) { return i.tone === "bad"; });
    var cls = "acc" + (a.current ? " cur" : "") + (a.login_expired ? " prob" : "") + (warnRow ? " warnrow" : "") + (hid ? " dim" : "");
    var single = a.duplicate_of || a.no_region;
    return h("div", { className: cls, "data-acc": a.name },
      h("div", { className: "acc-grid" },
        h("div", { className: "acc-top" },
          h("button", { className: "row-hit", onClick: p.onExpand, "aria-expanded": p.expanded, title: a.email },
            h("span", { className: "acc-name" },
              h("span", { className: "chev" + (p.expanded ? " open" : "") }, h(Ico, { n: "chev", s: 13 })),
              h("b", null, a.name),
              a.current ? h(Pill, { tone: "accent" }, "使用中") : null,
              a.login_expired ? h(Pill, { tone: "bad", i: "lock" }, "登录过期") : null,
              a.duplicate_of ? h("span", { className: "tag" }, "重复") : null,
              hid ? h("span", { className: "tag" }, "已隐藏") : null,
              a.note ? h("span", { className: "tag", "data-t": "note-tag" }, a.note) : null),
            h("span", { className: "acc-mail", style: { display: "block", paddingLeft: 19 } }, a.email)),
          h("div", { className: "acc-actions" },
            a.login_expired && a.can_relogin && !a.current ? h(Btn, { sm: true, kind: "danger", i: "lock", onClick: function () { p.onAction("relogin", a); }, t: "relogin-" + a.name }, "重新登录") : null,
            hid ? h(Btn, { sm: true, kind: "quiet", onClick: function () { p.onAction("hide", a); } }, "取消隐藏") : null,
            h(Btn, { kind: "quiet", icon: true, sm: true, i: "dots", is: 16, onClick: function () { p.setMenu(p.menu === a.name ? null : a.name); }, label: a.name + " 的更多操作", t: "menu-" + a.name }),
            p.menu === a.name ? h(RowMenu, { a: a, onAction: p.onAction }) : null)),
        single
          ? h("div", { className: "cells" }, h("div", { className: "cell", style: { gridTemplateColumns: "minmax(0,1fr) auto" } },
              h("span", { className: "txt off", style: { whiteSpace: "normal" } }, h(Ico, { n: a.duplicate_of ? "copy" : "minus", s: 12 }), " " + infos[0].text),
              a.duplicate_of ? h(Btn, { sm: true, kind: "danger", onClick: function () { p.onAction("remove", a); } }, "删除备份") : null))
          : h("div", { className: "cells" }, ["us", "eu"].map(function (rg, i) { return h(Cell, { key: rg, a: a, region: rg, info: infos[i], onSwitch: p.onSwitch }); }))),
      p.expanded ? h(Details, { a: a, data: d }) : null);
  }

  function RowMenu(p) {
    var a = p.a, go = function (t) { return function () { p.onAction(t, a); }; };
    var mi = function (t, ic, txt, cls) { return h("button", { className: "mi " + (cls || ""), onClick: go(t), "data-t": "mi-" + t }, h(Ico, { n: ic, s: 14 }), txt); };
    return h("div", { className: "menu", role: "menu" },
      mi("rename", "edit", "改名"), mi("note", "note", "备注"), mi("curve", "chart", "额度曲线"),
      a.current ? mi("region", "globe", "切换区域") : null, a.current ? mi("save", "save", "更新备份") : null,
      a.can_relogin && !a.current ? mi("relogin", "lock", "重新登录") : null,
      mi("hide", "eyeoff", a.hidden ? "取消隐藏" : "隐藏这个账号"),
      h("div", { className: "mi-sep" }), mi("remove", "trash", "删除备份", "danger"));
  }

  /* ---------- 自动切换面板 ---------- */
  function OrderList(p) {
    var d = p.data, c = d.cfg;
    var keys = c.order.filter(function (k) { return d.slots.some(function (s) { return key(s) === k; }); });
    d.slots.forEach(function (s) { if (keys.indexOf(key(s)) < 0) keys.push(key(s)); });
    var curKey = (d.slots.filter(function (s) { return s.current; }).map(key)[0]) || "";
    var nextKey = p.next ? key(p.next) : "";
    var drag = useState(""), over = useState("");
    var set = function (patch, msg) { p.save(patch, msg); };
    var move = function (i, dlt) { var j = i + dlt; if (j < 0 || j >= keys.length) return; var n = keys.slice(); var t = n[i]; n[i] = n[j]; n[j] = t; set({ order: n }); };
    var tog = function (name, k) { var l = c[name].slice(), at = l.indexOf(k); if (at >= 0) l.splice(at, 1); else l.push(k); var o = {}; o[name] = l; set(o); };
    var drop = function (e, k) {
      e.preventDefault();
      var from = keys.indexOf(drag[0]), to = keys.indexOf(k); drag[1](""); over[1]("");
      if (from < 0 || to < 0 || from === to) return;
      var n = keys.slice(); n.splice(from, 1); n.splice(to, 0, drag[0]); set({ order: n });
    };
    var lineOf = function (k) {
      if (!drag[0] || drag[0] === k || over[0] !== k) return "";
      return keys.indexOf(drag[0]) < keys.indexOf(k) ? " drop-below" : " drop-above";
    };
    return h("div", null,
      h("div", { className: "order", "data-t": "order-list" }, keys.map(function (k, i) {
        var s = d.slots.find(function (x) { return key(x) === k; });
        var skipped = c.skip.indexOf(k) >= 0, full = c.full.indexOf(k) >= 0;
        return h("div", { key: k, draggable: true, className: "orow" + (k === curKey ? " cur" : "") + (skipped ? " skipped" : "") + (k === drag[0] ? " dragging" : "") + lineOf(k), "data-order": k,
          onDragStart: function (e) { drag[1](k); try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", k); } catch (x) {} },
          onDragOver: function (e) { e.preventDefault(); over[1](k); }, onDrop: function (e) { drop(e, k); }, onDragEnd: function () { drag[1](""); over[1](""); } },
          h("span", { className: "grip", "aria-hidden": "true" }, h(Ico, { n: "grip", s: 14, w: 2.6 })),
          h("span", { className: "nm" }, s.name, h("span", { className: "tag" }, REG[s.region]),
            k === curKey ? h(Pill, { tone: "accent" }, "现在") : null, k === nextKey ? h(Pill, { tone: "ok" }, "下一个") : null),
          h("span", { className: "mv" },
            h(Btn, { kind: "quiet", icon: true, sm: true, i: "up", disabled: i === 0, onClick: function () { move(i, -1); }, label: "上移" }),
            h(Btn, { kind: "quiet", icon: true, sm: true, i: "down", disabled: i === keys.length - 1, onClick: function () { move(i, 1); }, label: "下移" })),
          h("span", { className: "opts" },
            h("button", { className: "chip", "aria-pressed": skipped, onClick: function () { tog("skip", k); } }, skipped ? h(Ico, { n: "check", s: 11 }) : null, "跳过"),
            h("button", { className: "chip", "aria-pressed": full, onClick: function () { tog("full", k); } }, full ? h(Ico, { n: "check", s: 11 }) : null, "用到 100%")));
      })),
      h("div", { className: "fine", style: { marginTop: 8 } }, "按住一行可以拖到别的位置，也可以点 ↑ ↓。"),
      c.pick === "order" ? h("div", { className: "fine" }, "从「现在」下面那一行往下找，到最后一行再回到第一行。勾了跳过、已经用到切换线、登录过期或没开通 Kiro 的行不选。") : null,
      h("div", { className: "fine" }, "勾了「用到 100%」的格，自动切换会等它用到 100% 才切走；过了切换线以后每分钟读一次额度。到 100% 那一下，正在跑的对话可能被挡一次；超额开着的话，超出的部分要另外收钱。"),
      h("div", { style: { marginTop: 8 } }, h(Btn, { onClick: function () { set({ order: [], skip: [] }, "已恢复默认顺序"); }, t: "order-reset" }, "恢复默认顺序")));
  }

  function AutoPanel(p) {
    var d = p.data, c = d.cfg, st = d.pool.status;
    var map = { ok: ["ok", "额度够用", "check"], off: ["", "没打开", "minus"], waiting: ["warn", "等空下来再切", "clock"], switched: ["ok", "刚切换过", "check"], all_full: ["bad", "全都快满了", "alert"], error: ["bad", "检查出错", "alert"] };
    var m = map[st] || map.ok;
    var line = d.pool.threshold, force = d.pool.force;
    var rule = c.pick === "most"
      ? "打开后每 10 分钟查一次 kiro-cli 的额度。用到 " + line + "% 时，先等终端里的 kiro-cli 聊天关掉、Kiro Crew 的任务跑完，空下来就换到剩余额度最多的账号或区域。等的时候每分钟查一次额度，到 " + force + "% 还没空下来就不等了，直接切，再提醒你。"
      : "打开后每 10 分钟查一次 kiro-cli 的额度。用到 " + line + "% 时，先等终端里的 kiro-cli 聊天关掉、Kiro Crew 的任务跑完，空下来就按列表顺序换到下一个还有额度的账号或区域。等的时候每分钟查一次额度，到 " + force + "% 还没空下来就不等了，直接切，再提醒你。";
    var am = useState(c.amountLine), amErr = useState("");
    var saveAmt = function () {
      var t = am[0].trim();
      if (t !== "" && !(/^[0-9]{1,7}$/.test(t) && Number(t) >= 1 && Number(t) <= 1000000)) { amErr[1]("固定用量线要是 1 到 1000000 的整数；留空表示关闭"); return; }
      amErr[1](""); p.save({ amountLine: t }, "已保存固定用量线");
    };
    return h("section", { className: "panel", "data-panel": "auto" },
      h("div", { className: "row between" },
        h("h3", null, "额度用完自动切换", h(Pill, { tone: m[0], i: m[2] }, m[1])),
        h("div", { className: "row" },
          h(Btn, { onClick: function () { p.flash("开始检查", true); }, i: "refresh" }, "现在检查一次"),
          h(Btn, { kind: d.pool.enabled ? "" : "solid", onClick: p.toggle, t: "auto-toggle" }, d.pool.enabled ? "关掉" : "打开"))),
      h("div", { className: "fine", style: { margin: 0 } }, rule + " 定时任务和工作流查不到，不算在内。"),
      h("div", { className: "callout warn modal-callout", style: { display: "flex", gap: 8, padding: "10px 12px", borderRadius: 10, background: "var(--warn-subtle)", color: "var(--warn)", fontSize: 12, lineHeight: 1.7 } }, h(Ico, { n: "alert", s: 14 }),
        h("span", null, "不等就切时，Kiro Crew 正在跑的任务可能出错，或者还会用旧号一会儿；终端里开着的 kiro-cli 聊天要关掉再重新打开。")),
      h("div", { className: "fine", style: { margin: 0 } }, "不会切到已经满的、没开通 Kiro 的和登录过期的格。"),
      h("hr"),
      h("div", null,
        h("label", { className: "check" }, h("input", { type: "checkbox", checked: c.manualGate, onChange: function () { p.save({ manualGate: !c.manualGate }, "已保存"); } }), "低于切换线时不手动切"),
        h("div", { className: "fine" }, "勾上后，现在这个号的用量低于切换线时，手动切换也会被挡住。")),
      h("div", null,
        h("div", { className: "row" }, h("span", null, "固定用量线"),
          h("input", { className: "input sm" + (amErr[0] ? " err" : ""), value: am[0], inputMode: "numeric", maxLength: 7, placeholder: "关闭", "aria-label": "固定用量线",
            onChange: function (e) { am[1](e.target.value); }, onKeyDown: function (e) { if (e.key === "Enter") saveAmt(); } }),
          h(Btn, { onClick: saveAmt }, "保存")),
        amErr[0] ? h("div", { className: "errtxt" }, amErr[0]) : null,
        h("div", { className: "fine" }, "填了以后，自动切换和手动门禁改看「已用量」是否到这个数，不再看百分比。留空 = 关闭，照旧按百分比。")),
      h("hr"),
      h("div", null,
        h("div", { className: "fine", style: { margin: "0 0 6px" } }, "切到哪一格"),
        h("div", { className: "row", style: { gap: 18 } },
          h("label", { className: "radio" }, h("input", { type: "radio", name: "pick", checked: c.pick === "order", onChange: function () { p.save({ pick: "order" }, "已保存"); } }), "按列表顺序（默认）"),
          h("label", { className: "radio" }, h("input", { type: "radio", name: "pick", checked: c.pick === "most", onChange: function () { p.save({ pick: "most" }, "已保存"); } }), "剩余额度最多的先"))),
      h("div", { className: "fine", style: { margin: 0, fontWeight: 600, color: "var(--text)" } }, c.pick === "most" ? "切换顺序（剩余一样多时，按这个顺序挑）" : "切换顺序（自动切换按这个顺序挑下一格）"),
      d.slots.length ? h(OrderList, { data: d, next: p.next, save: p.save }) : h("div", { className: "fine" }, "还没有能用的格"),
      st === "waiting" ? h("div", { className: "note-line warn" }, h(Ico, { n: "clock", s: 13 }), "等任务跑完再切：工作号 美国已到 97%。上次检查 21:15。") : null);
  }

  function AlertsPanel(p) {
    var d = p.data, c = d.cfg;
    var wh = useState(""), sec = useState("");
    return h("section", { className: "panel", "data-panel": "alerts" },
      h("h3", null, h(Ico, { n: "bell", s: 14 }), "提醒"),
      h("div", { className: "fine", style: { margin: 0 } }, "每 10 分钟读一次额度。某一格到 " + d.pool.threshold + "%、用完或开始超额时，在 Kiro Crew 右上角的铃铛里提醒你；推送不出去时改用系统通知。"),
      c.feishu.set
        ? h("div", { className: "row between" }, h("span", { className: "fine", style: { margin: 0 } }, "已设置，地址末 4 位 " + c.feishu.tail + "，带签名"),
            h("div", { className: "row" }, h(Btn, { onClick: function () { p.flash("已发出一条测试消息", true); } }, "发一条测试消息"), h(Btn, { kind: "danger", onClick: function () { p.setCfg({ feishu: { set: false } }); p.flash("已清除", true); } }, "清除")))
        : h("div", { className: "field" },
            h("input", { className: "input", type: "url", placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/…", value: wh[0], onChange: function (e) { wh[1](e.target.value); }, "aria-label": "飞书机器人地址" }),
            h("input", { className: "input", type: "password", placeholder: "签名密钥（可不填）", value: sec[0], onChange: function (e) { sec[1](e.target.value); }, "aria-label": "签名密钥" }),
            h("div", null, h(Btn, { onClick: function () { if (!wh[0]) { p.flash("没保存成：地址不能为空", false); return; } p.setCfg({ feishu: { set: true, tail: wh[0].slice(-4) || "ab12" } }); p.flash("已保存", true); } }, "保存"))),
      h("div", { className: "fine", style: { margin: 0 } }, "把飞书群机器人的地址填进来，提醒会同时发到群里。地址就是钥匙，谁拿到都能往你的群里发消息。机器人设了关键词的话，关键词用 ShiftKey。"),
      h("hr"),
      h("label", { className: "check" }, h("input", { type: "checkbox", checked: c.updateCheck, onChange: function () { p.setCfg({ updateCheck: !c.updateCheck }); p.flash("已保存", true); } }), "检查新版本：" + (c.updateCheck ? "开" : "关")),
      h("div", { className: "row" }, h("span", null, "语言："),
        h("select", { className: "select", style: { width: 150 }, value: c.language, onChange: function (e) { p.setCfg({ language: e.target.value }); p.flash("已保存", true); }, "aria-label": "语言" },
          h("option", { value: "auto" }, "跟随 Kiro Crew"), h("option", { value: "zh" }, "中文"), h("option", { value: "en" }, "English"))),
      d.log.length ? h("div", null, h("div", { className: "fine", style: { margin: "0 0 4px", fontWeight: 600, color: "var(--text)" } }, "最近的提醒"),
        d.log.map(function (e, i) { return h("div", { key: i, className: "fine", style: { margin: 0 } }, e.at + "  " + e.text); })) : null);
  }

  var TOOLS = [["save", "备份当前", "save"], ["import", "导入", "upload"], ["export", "导出", "download"], ["regions", "切换区域", "globe"],
    ["usage", "导出用量", "chart"], ["diagnose", "自检", "pulse"], ["auto", "自动切换", "bolt"], ["alerts", "提醒", "bell"]];

  /* ---------- 各种弹窗 ---------- */
  function ConfirmModal(p) {
    return h(Modal, { title: p.title, icon: p.icon, tone: p.tone, onClose: p.onClose, id: p.id, footer: [
      h(Btn, { key: "c", onClick: p.onClose }, p.cancel || "取消"),
      h(Btn, { key: "o", kind: p.danger ? "danger" : "solid", onClick: p.onConfirm, t: "confirm" }, p.confirm)] },
      h("p", { style: { margin: 0 } }, p.text), p.extra);
  }

  function TextModal(p) {
    var v = useState(p.initial || ""), er = useState("");
    var go = function () {
      var t = v[0].trim();
      if (!p.allowEmpty && !t) { er[1]("名字不能为空"); return; }
      if (p.max && t.length > p.max) { er[1]("最多 " + p.max + " 个字"); return; }
      p.onSubmit(t);
    };
    return h(Modal, { title: p.title, onClose: p.onClose, id: p.id, footer: [
      p.clearLabel && p.initial ? h(Btn, { key: "d", kind: "quiet", onClick: function () { p.onSubmit(""); } }, p.clearLabel) : null,
      h(Btn, { key: "c", onClick: p.onClose }, "取消"), h(Btn, { key: "o", kind: "solid", onClick: go }, p.confirm || "确定")] },
      p.hint ? h("p", { style: { margin: 0 } }, p.hint) : null,
      h("label", { className: "field" }, p.label,
        h("input", { className: "input" + (er[0] ? " err" : ""), autoFocus: true, value: v[0], maxLength: p.max ? p.max + 10 : undefined, onChange: function (e) { v[1](e.target.value); er[1](""); }, onKeyDown: function (e) { if (e.key === "Enter") go(); } })),
      p.max ? h("div", { className: "fine", style: { margin: "-6px 0 0", textAlign: "right" } }, v[0].length + " / " + p.max) : null,
      er[0] ? h("div", { className: "errtxt" }, er[0]) : null);
  }

  function CrewConfirm(p) {
    var kind = p.kind;
    var title = (kind === "running" || kind === "subagents") ? "Kiro Crew 里有任务在运行" : kind === "unseen" ? "看不到 Kiro Crew 里的对话" : "读不到 Kiro Crew 的运行状态";
    var body = kind === "running" ? "在运行的：整理周报、修复登录页。切了，它们可能出错，或者还会用旧号一会儿。还有 1 个。"
      : kind === "subagents" ? "有 3 个子代理正在运行。切了，它们可能出错，或者还会用旧号一会儿。"
      : kind === "unseen" ? "要是有对话在跑，切了它可能出错，或者还会用旧号一会儿。"
      : "后台没有响应。要是有对话在跑，切了它可能出错。";
    return h(Modal, { title: title, icon: "alert", tone: "warn", onClose: p.onClose, id: "crew", footer: [
      h(Btn, { key: "c", onClick: p.onClose, t: "crew-cancel" }, "取消"), h(Btn, { key: "f", kind: "solid", onClick: p.onForce, t: "crew-force" }, "仍要切换")] },
      h("p", { style: { margin: 0 } }, body),
      h("div", { className: "callout" }, h(Ico, { n: "info", s: 14 }), "定时任务和工作流查不到，切换前请确认它们没在跑。"));
  }

  function LoginModal(p) {
    var step = useState("form"), url = useState(""), reg = useState("us-east-1"), code = useState("WXKD-4821");
    var relogin = p.mode === "relogin";
    var title = relogin ? "重新登录「" + p.name + "」" : "登录新账号";
    useEffect(function () { if (p.initStep) step[1](p.initStep); }, []);
    var start = function () { step[1]("starting"); setTimeout(function () { step[1]("wait"); }, 700); };
    var closeX = h(Btn, { key: "x", onClick: p.onClose }, "关闭");
    if (step[0] === "fail") return h(Modal, { title: "登录没有完成", icon: "x", tone: "bad", onClose: p.onClose, id: "login", footer: [closeX, h(Btn, { key: "r", kind: "solid", onClick: function () { step[1]("form"); } }, "重新开始")] },
      h("div", { className: "callout bad" }, h(Ico, { n: "x", s: 14 }), "上一次登录没能结束，请稍后再试"));
    if (step[0] === "done") return h(Modal, { title: title, icon: "check", tone: "accent", onClose: p.onClose, id: "login", footer: [h(Btn, { key: "o", kind: "solid", onClick: function () { p.onDone(); } }, "好")] },
      h("div", { className: "callout ok" }, h(Ico, { n: "check", s: 14 }), relogin ? "已重新登录「" + p.name + "」，名字和原来的 Kiro 区域都不变。" : "新账号已存为「新账号」。你现在的账号没变，要用它时在列表里点「切换」。"));
    if (step[0] === "wait" || step[0] === "starting") return h(Modal, { title: title, icon: "user", tone: "accent", onClose: p.onClose, id: "login-wait", footer: [h(Btn, { key: "c", onClick: function () { p.flash("已取消登录", true); p.onClose(); } }, "取消登录")] },
      step[0] === "starting" ? h("div", { className: "row", style: { display: "flex", gap: 8, alignItems: "center" } }, h("span", { className: "spin" }), "启动中…")
      : h("div", { className: "body", style: { display: "grid", gap: 12 } },
        h("div", { className: "row", style: { display: "flex", gap: 8, alignItems: "center", color: "var(--muted)" } }, h("span", { className: "spin" }), "等待确认…请稍等，不用再做什么。"),
        h("div", { className: "code", "aria-label": "验证码" }, code[0]),
        h("div", { className: "cmd", style: { fontFamily: "inherit" } }, "https://device.sso.us-east-1.amazonaws.com/?user_code=" + code[0]),
        h("div", { className: "row", style: { display: "flex", gap: 8, flexWrap: "wrap" } },
          h(Btn, { i: "copy", onClick: function () { p.flash("链接已复制", true); } }, "复制链接"),
          h(Btn, { i: "refresh", onClick: function () { code[1]("QTMZ-" + (1000 + Math.floor(Math.random() * 8999))); } }, "换个验证码"),
          h(Btn, { i: "external", onClick: function () { p.flash("已打开", true); } }, "用无痕窗口打开")),
        h("div", { className: "callout warn" }, h(Ico, { n: "alert", s: 14 }), "浏览器里一般还登着你现在的账号，直接打开会登上同一个号。请点「用无痕窗口打开」，在新开的窗口里用另一个账号登录。"),
        h("div", { className: "fine", style: { margin: 0 } }, "网页提示「代码无效」时，点「换个验证码」，以这里显示的验证码为准。"),
        h("div", { className: "row", style: { display: "flex", gap: 8, borderTop: "1px dashed var(--border)", paddingTop: 8 } },
          h("span", { className: "fine", style: { margin: 0 } }, "原型用："),
          h("button", { className: "link", style: { fontSize: 11 }, onClick: function () { step[1]("done"); } }, "假装登录成功"),
          h("button", { className: "link", style: { fontSize: 11 }, onClick: function () { step[1]("fail"); } }, "假装失败"))));
    return h(Modal, { title: title, icon: "user", tone: "accent", onClose: p.onClose, id: "login", footer: [
      h(Btn, { key: "c", onClick: p.onClose }, "取消"), h(Btn, { key: "s", kind: "solid", onClick: start, t: "login-start" }, "开始登录")] },
      h("p", { style: { margin: 0 } }, relogin ? "给「" + p.name + "」重新登录一次，名字和原来的 Kiro 区域都不变。不会影响你现在的账号和正在跑的对话。" : "不会影响你现在的账号和正在跑的对话。登上后存成一份备份，要用时再点「切换」。"),
      h("label", { className: "field" }, "公司登录链接（可不填）", h("input", { className: "input", placeholder: "https://你的公司.awsapps.com/start/", value: url[0], onChange: function (e) { url[1](e.target.value); } })),
      h("div", { className: "fine", style: { margin: "-6px 0 0" } }, "公司分的号才要填，每家公司不一样。不知道的话问管理员，或在登着公司号的电脑上运行 kiro-cli whoami，括号里那串就是。"),
      h("label", { className: "field" }, "登录区域", h("select", { className: "select", value: reg[0], onChange: function (e) { reg[1](e.target.value); } },
        h("option", { value: "us-east-1" }, "us-east-1"), h("option", { value: "eu-central-1" }, "eu-central-1"), h("option", { value: "other" }, "其他，手动输入"))),
      h("div", { className: "fine", style: { margin: "-6px 0 0" } }, "公司登录系统所在的区域，一般不用改。它不是 Kiro 区域：美国、欧洲在列表里用「切换区域」换。"));
  }

  function RegionModal(p) {
    var ready = useState(false), busy = useState("");
    useEffect(function () { var t = setTimeout(function () { ready[1](true); }, p.instant ? 0 : 900); return function () { clearTimeout(t); }; }, []);
    var cur = p.data.slots.find(function (s) { return s.current; });
    return h(Modal, { title: "切换 Kiro 区域", icon: "globe", tone: "accent", onClose: p.onClose, id: "region", footer: [h(Btn, { key: "c", onClick: p.onClose }, "关闭")] },
      h("p", { style: { margin: 0 } }, "还是这个账号，换的是用哪个区域的额度。每个区域的额度分开算，换区域不用重新登录。"),
      !ready[0] ? h("div", { className: "row", style: { display: "flex", gap: 8, alignItems: "center", color: "var(--muted)" } }, h("span", { className: "spin" }), "正在读取这个账号的 Kiro 区域…（要几秒）")
        : h("div", null, ["us", "eu"].map(function (rg) {
          var s = p.data.slots.find(function (x) { return x.name === (cur && cur.name) && x.region === rg; }) || { reading: { used: 0, limit: 3000 } };
          var now = cur && cur.region === rg;
          return h("div", { key: rg, style: { display: "flex", alignItems: "center", gap: 10, padding: "10px 0", borderTop: rg === "eu" ? "1px solid var(--bg-hover)" : 0 } },
            h("div", { style: { flex: 1 } }, h("b", null, REG[rg]), h("div", { className: "fine", style: { margin: 0 } }, "额度 " + fmtN(s.reading.used) + " / " + fmtN(s.reading.limit) + " · 21:15 看到")),
            now ? h(Pill, { tone: "accent", i: "check" }, "使用中") : h(Btn, { onClick: function () { busy[1](rg); setTimeout(function () { p.onSwitchRegion(rg); }, 600); }, disabled: !!busy[0] }, busy[0] === rg ? "切换中…" : "切换"));
        })));
  }

  function ExportModal(p) {
    var pw = useState(""), st = useState(p.initDone ? "done" : "form"), er = useState("");
    var go = function () { if (!pw[0]) { er[1]("不能为空"); return; } st[1]("busy"); setTimeout(function () { st[1]("done"); }, 700); };
    return h(Modal, { title: "导出", icon: "download", tone: "accent", onClose: p.onClose, id: "export", footer: st[0] === "done" ? [h(Btn, { key: "o", kind: "solid", onClick: p.onClose }, "好")] : [h(Btn, { key: "c", onClick: p.onClose }, "取消"), h(Btn, { key: "g", kind: "solid", disabled: st[0] === "busy", onClick: go }, st[0] === "busy" ? "导出中…" : "导出")] },
      st[0] === "done" ? h("div", { className: "callout ok" }, h(Ico, { n: "check", s: 14 }), h("span", null, "已导出 8,412 字节。文件路径：", h("br"), h("code", null, "~/Downloads/shiftkey-export.skx")))
        : [h("p", { key: "p", style: { margin: 0 } }, "所有账号备份打包成一个文件，AES-256-GCM 加密。密码不写进文件，忘记密码就解不开。"),
          h("label", { key: "f", className: "field" }, "密码", h("input", { className: "input" + (er[0] ? " err" : ""), type: "password", value: pw[0], onChange: function (e) { pw[1](e.target.value); er[1](""); } })),
          er[0] ? h("div", { key: "e", className: "errtxt" }, er[0]) : null]);
  }

  function ImportModal(p) {
    var file = useState(""), path = useState(""), pw = useState(""), st = useState("form"), er = useState("");
    var go = function () { if (!file[0] && !path[0]) { er[1]("选择导出文件，或者填文件路径"); return; } if (!pw[0]) { er[1]("密码不能为空"); return; } st[1]("busy"); setTimeout(function () { st[1]("done"); }, 700); };
    return h(Modal, { title: "导入", icon: "upload", tone: "accent", onClose: p.onClose, id: "import", footer: st[0] === "done" ? [h(Btn, { key: "o", kind: "solid", onClick: p.onClose }, "好")] : [h(Btn, { key: "c", onClick: p.onClose }, "取消"), h(Btn, { key: "g", kind: "solid", disabled: st[0] === "busy", onClick: go }, st[0] === "busy" ? "导入中…" : "导入")] },
      st[0] === "done" ? h("div", { className: "callout ok" }, h(Ico, { n: "check", s: 14 }), "导入完成：新增 3 个，跳过 1 个已有的号。")
        : [h("p", { key: "p", style: { margin: 0 } }, "已经有的号不会再导一遍。同名但不是同一个号的，会改个名字导入。"),
          h("div", { key: "f", className: "row", style: { display: "flex", gap: 8, alignItems: "center" } }, h(Btn, { i: "upload", onClick: function () { file[1]("shiftkey-export.skx"); er[1](""); } }, "选择导出文件"), h("span", { className: "fine", style: { margin: 0 } }, file[0] || "还没选")),
          h("label", { key: "t", className: "field" }, "或者填文件路径（备用）", h("input", { className: "input", value: path[0], onChange: function (e) { path[1](e.target.value); } })),
          h("label", { key: "w", className: "field" }, "密码", h("input", { className: "input", type: "password", value: pw[0], onChange: function (e) { pw[1](e.target.value); er[1](""); } })),
          er[0] ? h("div", { key: "e", className: "errtxt" }, er[0]) : null]);
  }

  function UsageExportModal(p) {
    var rg = useState("m"), done = useState(false);
    return h(Modal, { title: "导出用量", icon: "chart", tone: "accent", onClose: p.onClose, id: "usage", footer: done[0] ? [h(Btn, { key: "o", kind: "solid", onClick: p.onClose }, "好")] : [h(Btn, { key: "c", onClick: p.onClose }, "取消"), h(Btn, { key: "g", kind: "solid", onClick: function () { done[1](true); } }, "导出")] },
      done[0] ? h("div", { className: "callout ok" }, h(Ico, { n: "check", s: 14 }), h("span", null, "已导出 214 行。文件路径：", h("br"), h("code", null, "~/Downloads/shiftkey-usage-2026-12.csv")))
        : [h("div", { key: "r", style: { display: "grid", gap: 10 } }, [["m", "本月"], ["l", "上个月"], ["30", "最近 30 天"]].map(function (o) {
          return h("label", { key: o[0], className: "radio" }, h("input", { type: "radio", name: "ur", checked: rg[0] === o[0], onChange: function () { rg[1](o[0]); } }), o[1]);
        })), h("div", { key: "n", className: "fine", style: { margin: 0 } }, "1.2.0 以前的数据只有最近 8 天。")]);
  }

  function DiagnoseModal(p) {
    var res = useState(p.instant ? true : false);
    useEffect(function () { var t = setTimeout(function () { res[1](true); }, p.instant ? 0 : 1300); return function () { clearTimeout(t); }; }, []);
    var items = [["ok", "kiro-cli", "已安装，版本 1.12.3", "无需处理"], ["ok", "网络", "能连上 Kiro 服务，用时 180 毫秒", "无需处理"],
      ["unstable", "网关", "第 2 次请求超时", "网络时好时坏。稍后再点一次自检。"], ["problem", "配置目录", "~/.shiftkey/accounts 里有 1 份备份解不开", "给「小号」重新登录一次。"]];
    var tone = { ok: ["ok", "check", "正常"], unstable: ["warn", "alert", "不稳"], problem: ["bad", "x", "有问题"] };
    return h(Modal, { title: "自检", icon: "pulse", tone: "accent", onClose: p.onClose, id: "diagnose", footer: [h(Btn, { key: "o", kind: "solid", onClick: p.onClose }, "关闭")] },
      h("p", { style: { margin: 0 } }, "只检查，不改账号、登录或配置。每项单独限时，一项卡住不会拖住其他项。"),
      !res[0] ? h("div", { className: "row", style: { display: "flex", gap: 8, alignItems: "center", color: "var(--muted)" } }, h("span", { className: "spin" }), "正在检查 kiro-cli、网络、网关和配置目录…")
        : h("div", null, items.map(function (it, i) { var t = tone[it[0]]; return h("div", { key: i, className: "diag" }, h(Pill, { tone: t[0], i: t[1] }, t[2]),
          h("div", { className: "t" }, h("b", null, it[1]), "：", it[2], h("div", { className: "adv" }, it[3]))); }),
          h("div", { className: "fine" }, "用时 3.2 秒")));
  }

  function CurveModal(p) {
    var days = useState(p.days || 7), name = p.name;
    var c = D.curve(name, days[0]);
    var W = 600, H = 190, L = 34, R = 10, T = 12, B = 24, pw = W - L - R, ph = H - T - B;
    var x = function (i) { return L + (pw * i) / (days[0] - 1); }, y = function (v) { return T + ph * (1 - v / 100); };
    var path = function (arr) {
      var dstr = "", pen = false;
      arr.forEach(function (pt, i) { if (pt.pct === null) { pen = false; return; } dstr += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(Math.min(100, pt.pct)).toFixed(1) + " "; pen = true; });
      return dstr;
    };
    var dots = function (arr, cls) { return arr.map(function (pt, i) { return pt.pct === null ? null : h("circle", { key: cls + i, cx: x(i), cy: y(Math.min(100, pt.pct)), r: days[0] > 10 ? 1.8 : 2.8, className: cls }); }); };
    var rows = c.us.map(function (pt, i) { return { date: pt.date, us: pt.pct, eu: c.eu[i].pct, d: i && pt.pct !== null && c.us[i - 1].pct !== null ? Math.max(0, Math.round((pt.pct - c.us[i - 1].pct) * 30) / 10) : null }; }).reverse();
    return h(Modal, { title: "「" + name + "」的额度", icon: "chart", tone: "accent", onClose: p.onClose, id: "curve", footer: [h(Btn, { key: "o", kind: "solid", onClick: p.onClose }, "关闭")] },
      h("div", { className: "seg", style: { justifySelf: "start" } }, [[7, "最近 7 天"], [30, "最近 30 天"]].map(function (o) {
        return h("button", { key: o[0], "aria-pressed": days[0] === o[0], onClick: function () { days[1](o[0]); } }, o[1]); })),
      h("svg", { className: "chart", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "「" + name + "」最近 " + days[0] + " 天每天的已用百分比" },
        [0, 50, 100].map(function (v) { return h("g", { key: v }, h("line", { className: "gl", x1: L, x2: W - R, y1: y(v), y2: y(v) }), h("text", { x: L - 6, y: y(v) + 3, textAnchor: "end" }, v + "%")); }),
        [0, Math.floor((days[0] - 1) / 2), days[0] - 1].map(function (i) { return h("text", { key: "x" + i, x: x(i), y: H - 7, textAnchor: i === 0 ? "start" : i === days[0] - 1 ? "end" : "middle" }, c.us[i].date); }),
        h("path", { className: "l-us", d: path(c.us) }), h("path", { className: "l-eu", d: path(c.eu) }), dots(c.us, "d-us"), dots(c.eu, "d-eu")),
      h("div", { className: "row", style: { display: "flex", gap: 14, fontSize: 11, color: "var(--muted)" } },
        h("span", null, h("span", { className: "dot", style: { background: "var(--accent)", marginRight: 5 } }), "美国（实线）"), h("span", null, h("span", { className: "dot", style: { background: "var(--ok)", marginRight: 5 } }), "欧洲（虚线）")),
      h("div", { className: "scroll-sm" }, h("table", { className: "tbl" },
        h("thead", null, h("tr", null, h("th", null, "日期"), h("th", { className: "r" }, "美国 已用"), h("th", { className: "r" }, "当天用了"), h("th", { className: "r" }, "欧洲 已用"))),
        h("tbody", null, rows.map(function (r) { return h("tr", { key: r.date }, h("td", null, r.date), h("td", { className: "r num" }, r.us === null ? "—" : r.us + "%"), h("td", { className: "r num" }, r.d === null ? "—" : "+" + r.d + "%"), h("td", { className: "r num" }, r.eu === null ? "—" : r.eu + "%")); })))),
      h("div", { className: "fine", style: { margin: 0 } }, "从 ShiftKey 开始记录那天起才有数。这是 ShiftKey 看到的读数，不是账单。空着的日子是那天没读到。"));
  }

  /* ---------- 主页面 ---------- */
  function App(p) {
    var state = p.state;
    var st = useState(function () { return D.makeData(state === "loading" || state === "error" ? "ok" : state); }), data = st[0], setData = st[1];
    var modalS = useState(null), modal = modalS[0], setModal = modalS[1];
    var menuS = useState(null), menu = menuS[0], setMenu = menuS[1];
    var toastS = useState(null), toast = toastS[0], setToast = toastS[1];
    var expS = useState(p.open === "expand" ? "工作号" : null), expanded = expS[0], setExpanded = expS[1];
    var filtS = useState("all"), filter = filtS[0], setFilter = filtS[1];
    var qS = useState(""), query = qS[0], setQuery = qS[1];
    var hidS = useState(false), showHidden = hidS[0], setShowHidden = hidS[1];
    var openS = useState({ auto: p.open === "auto" || state === "waiting", alerts: p.open === "alerts", more: p.open === "auto" || p.open === "alerts" || p.open === "more", pin: false, update: p.open === "update" });
    var open = openS[0], setOpen = openS[1];
    var pinS = useState(["save", "import", "export"]), pinned = pinS[0], setPinned = pinS[1];
    var timer = useRef(null);
    var loading = state === "loading", err = state === "error";

    var flash = function (text, ok) {
      setToast({ text: text, ok: ok !== false }); clearTimeout(timer.current);
      timer.current = setTimeout(function () { setToast(null); }, 4800);
    };
    useEffect(function () {
      if (p.toast) flash("已切换。Kiro Crew 跟着 kiro-cli 用同一个登录时不用重启：新开的对话用新号，开着的对话发下一条消息时换过去。", true);
      if (p.modal) openModalByName(p.modal);
      return function () { clearTimeout(timer.current); };
    }, []);

    var upd = function (fn) { setData(function (d) { var n = JSON.parse(JSON.stringify(d)); fn(n); return n; }); };
    var setCfg = function (patch) { upd(function (n) { for (var k in patch) n.cfg[k] = patch[k]; }); };
    var saveCfg = function (patch, msg) { setCfg(patch); flash(msg || "已保存", true); };

    var next = pickNext(data);
    var counts = levelCounts(data);
    var acc = data.accounts.find(function (a) { return a.current; });
    var crewSame = !!(data.crew && data.crew.matchesCli && !data.crew.targetEmail);

    var doSwitch = function (s) {
      upd(function (n) {
        n.slots.forEach(function (x) { x.current = (x.name === s.name && x.region === s.region); });
        n.accounts.forEach(function (a) { a.current = a.name === s.name; });
        n.drift = false;
        if (n.crew) { n.crew.email = n.accounts.find(function (a) { return a.current; }).email; n.crew.matchesCli = true; n.crew.targetEmail = ""; }
      });
      flash("已切换。Kiro Crew 跟着 kiro-cli 用同一个登录时不用重启：新开的对话用新号，开着的对话发下一条消息时换过去。", true);
    };
    var requestSwitch = function (s) { setMenu(null); setModal({ type: "switch", slot: s }); };
    var confirmSwitch = function () {
      var s = modal.slot;
      if (data.running.busy) { setModal({ type: "crew", kind: "running", slot: s }); return; }
      setModal(null); doSwitch(s);
    };

    var onAction = function (type, a) {
      setMenu(null);
      if (type === "rename") setModal({ type: "rename", name: a.name });
      if (type === "note") setModal({ type: "note", name: a.name, note: a.note || "" });
      if (type === "curve") setModal({ type: "curve", name: a.name });
      if (type === "region") setModal({ type: "region" });
      if (type === "save") flash("完成：已更新「" + a.name + "」的备份", true);
      if (type === "relogin") setModal({ type: "login", mode: "relogin", name: a.name });
      if (type === "remove") setModal({ type: "remove", name: a.name });
      if (type === "hide") { upd(function (n) { var x = n.accounts.find(function (y) { return y.name === a.name; }); x.hidden = !x.hidden; }); }
    };

    function openModalByName(m) {
      var cur = data.accounts[0] || { name: "工作号" };
      var map = {
        "switch": { type: "switch", slot: data.slots[2] },
        "crew-running": { type: "crew", kind: "running" }, "crew-subagents": { type: "crew", kind: "subagents" },
        "crew-unseen": { type: "crew", kind: "unseen" }, "crew-unreadable": { type: "crew", kind: "unreadable" },
        login: { type: "login", mode: "add" }, "login-wait": { type: "login", mode: "add", initStep: "wait" }, relogin: { type: "login", mode: "relogin", name: "小号" },
        region: { type: "region", instant: true }, "export": { type: "export" }, "export-done": { type: "export", initDone: true }, "import": { type: "import" }, usage: { type: "usage" },
        rename: { type: "rename", name: cur.name }, note: { type: "note", name: cur.name, note: cur.note || "" }, curve: { type: "curve", name: "备用一号", days: 30 },
        remove: { type: "remove", name: "旧号" }, diagnose: { type: "diagnose", instant: true }
      };
      if (map[m]) setModal(map[m]);
    }

    /* 账号过滤 */
    var attention = function (a) { return a.login_expired || data.slots.some(function (s) { return s.name === a.name && s.level === "over"; }); };
    var usable = function (a) { return !a.login_expired && !a.duplicate_of && data.slots.some(function (s) { return s.name === a.name && s.reading && s.reading.pct < 95; }); };
    var shown = data.accounts.filter(function (a) { return showHidden || !a.hidden; });
    var hiddenN = data.accounts.filter(function (a) { return a.hidden; }).length;
    var fc = { all: shown.length, usable: shown.filter(usable).length, attention: shown.filter(attention).length };
    var needle = query.trim().toLowerCase();
    var visible = shown.filter(function (a) {
      if (filter === "usable" && !usable(a)) return false;
      if (filter === "attention" && !attention(a)) return false;
      return !needle || a.name.toLowerCase().indexOf(needle) >= 0 || a.email.toLowerCase().indexOf(needle) >= 0;
    });
    var showFilters = data.accounts.length >= 6 || filter !== "all" || !!needle;

    var seen = data.slots.filter(function (s) { return s.reading && !(data.accounts.find(function (a) { return a.name === s.name; }) || {}).hidden; });
    var totalLeft = seen.reduce(function (n, s) { return n + Math.max(0, s.reading.limit - s.reading.used); }, 0);

    var toolAct = {
      save: function () { if (!acc) { flash("没备份成：kiro-cli 现在没有登录，没有可备份的内容", false); } else flash("完成：已备份当前登录", true); },
      "import": function () { setModal({ type: "import" }); }, "export": function () { setModal({ type: "export" }); },
      regions: function () { if (!acc) { flash("读不到区域：还没有登录", false); } else setModal({ type: "region" }); },
      usage: function () { setModal({ type: "usage" }); }, diagnose: function () { setModal({ type: "diagnose" }); },
      auto: function () { setOpen(function (o) { return Object.assign({}, o, { auto: !o.auto }); }); },
      alerts: function () { setOpen(function (o) { return Object.assign({}, o, { alerts: !o.alerts }); }); }
    };
    var shownTools = TOOLS.filter(function (t) { return pinned.indexOf(t[0]) >= 0; });
    var restTools = TOOLS.filter(function (t) { return pinned.indexOf(t[0]) < 0; });
    var toolBtn = function (t) {
      var on = (t[0] === "auto" && open.auto) || (t[0] === "alerts" && open.alerts);
      return h(Btn, { key: t[0], kind: t[0] === "save" ? "" : "quiet", i: t[2], onClick: toolAct[t[0]], t: "tool-" + t[0] },
        t[0] === "auto" ? "自动切换：" + (data.pool.enabled ? "开" : "关") + (on ? " ▾" : " ▸") : t[0] === "alerts" ? "提醒" + (on ? " ▾" : " ▸") : t[1]);
    };

    var errList = err
      ? h("div", { className: "list" }, h("div", { className: "empty err", "data-state": "error" },
        h("span", { className: "ring" }, h(Ico, { n: "cloudoff", s: 22 })), h("h3", null, "读不到账号"), h("p", null, "后台没有响应，所以看不到账号和额度。你的备份没有丢。"),
        h("div", { className: "row" }, h(Btn, { kind: "solid", i: "refresh", onClick: function () { flash("正在重试…", true); } }, "重试"), h(Btn, { i: "pulse", onClick: function () { setModal({ type: "diagnose" }); } }, "自检"))))
      : null;
    var skelList = loading
      ? h("div", { className: "list", "aria-busy": "true", "data-state": "loading" }, [0, 1, 2].map(function (i) {
        return h("div", { key: i, className: "acc" }, h("span", { className: "skel", style: { width: "35%", height: 14 } }), h("div", { style: { height: 10 } }),
          h("span", { className: "skel", style: { width: "85%" } }), h("div", { style: { height: 8 } }), h("span", { className: "skel", style: { width: "70%" } })); }),
        h("div", { className: "fine", style: { padding: "0 16px 14px", margin: 0 } }, "正在读取账号…"))
      : null;
    var emptyList = (!loading && !err && !data.accounts.length)
      ? h("div", { className: "list" }, h("div", { className: "empty", "data-state": "empty" },
        h("span", { className: "ring" }, h(Ico, { n: "user", s: 22 })), h("h3", null, "还没有账号"),
        h("p", null, "点「登录新账号」，或点「备份当前」把现在的登录存下来。"),
        h("div", { className: "row" }, h(Btn, { kind: "solid", i: "plus", onClick: function () { setModal({ type: "login", mode: "add" }); } }, "登录新账号"), h(Btn, { onClick: toolAct.save }, "备份当前"), h(Btn, { kind: "quiet", i: "upload", onClick: toolAct["import"] }, "导入"))))
      : null;

    var body = h("div", { className: "sk-inner" },
      h("header", { className: "head" },
        h("div", null, h("h1", null, "账号"), h("p", null, "管理你的 Kiro 登录，随时切换账号和区域")),
        h("div", { className: "head-actions" }, h(Btn, { kind: "solid", i: "plus", onClick: function () { setModal({ type: "login", mode: "add" }); }, t: "login-new" }, "登录新账号"))),
      h(Reminders, { data: data, state: state, onRelogin: function (a) { onAction("relogin", a); }, onUpdate: function () { setOpen(function (o) { return Object.assign({}, o, { update: !o.update }); }); }, updateOpen: open.update }),
      open.update && data.update ? h("section", { className: "panel" },
        h("h3", null, "更新到 " + data.update.latest),
        h("pre", { className: "cmd" }, "kirocrew app disable shiftkey\nkirocrew app uninstall shiftkey\nkirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref " + data.update.latest + "\nkirocrew app enable shiftkey"),
        h("div", { className: "row" }, h(Btn, { i: "copy", onClick: function () { flash("已复制更新命令", true); } }, "复制"), h(Btn, { onClick: function () { flash("检查完成", true); } }, "再查一次")),
        h("div", { className: "fine", style: { margin: 0 } }, "卸载不会删 ~/.shiftkey 里的备份。")) : null,

      h("div", { className: "top" },
        h(Hero, { data: data, state: state, crewSame: crewSame, onLogin: function () { setModal({ type: "login", mode: "add" }); }, onSave: toolAct.save, onCrew: function () { flash("（原型）会跳到 Kiro Crew 设置", true); } }),
        h(NextCard, { data: data, state: state, next: next, onSwitch: requestSwitch })),
      (loading || crewSame) ? null : h(CrewLine, { crew: err ? null : data.crew, onCrew: function () { flash("（原型）会跳到 Kiro Crew 设置", true); } }),

      h("div", null,
        h("div", { className: "sec-head" },
          h("div", null, h("h2", null, "已保存的账号", h("span", { className: "count" }, loading || err ? "–" : data.accounts.length)), h("div", { className: "sec-sub" }, "每个区域的额度分开算")),
          h(Btn, { kind: "quiet", i: "refresh", onClick: function () { flash("开始刷新", true); }, disabled: loading || err, t: "refresh" }, "刷新")),
        (!loading && !err && data.accounts.length) ? h("div", { className: "summary", style: { marginTop: 10 } },
          h("div", { className: "legend" },
            h("span", null, h("span", { className: "dot ok" }), "能用 " + counts.ok),
            counts.near ? h("span", null, h("span", { className: "dot warn" }), "快满 " + counts.near) : null,
            counts.used ? h("span", null, h("span", { className: "dot bad" }), "已用完 " + counts.used) : null,
            counts.over ? h("span", null, h("span", { className: "dot bad" }), "超额 " + counts.over) : null,
            counts.nokiro ? h("span", null, h("span", { className: "dot off" }), "没开通 " + counts.nokiro) : null),
          h("div", { className: "sum-line" }, h("span", null, "合计剩 ", h("b", { className: "num" }, fmtN(totalLeft))), h("span", null, "今天 Kiro Crew 用了 ", h("b", { className: "num" }, data.pool.todayUsed)), h("span", null, data.pool.refreshed + " 刷新")))
          : null),

      showFilters && !loading && !err ? h("div", { className: "filters" },
        h("span", { className: "search-wrap" }, h(Ico, { n: "search", s: 14 }), h("input", { className: "search", placeholder: "搜名字或邮箱", value: query, onChange: function (e) { setQuery(e.target.value); }, "aria-label": "搜名字或邮箱" })),
        h("span", { className: "seg" }, [["all", "全部"], ["usable", "有额度"], ["attention", "要处理"]].map(function (o) {
          return h("button", { key: o[0], "aria-pressed": filter === o[0], onClick: function () { setFilter(o[0]); } }, o[1], h("span", { className: "n" }, fc[o[0]])); })),
        hiddenN ? h(Btn, { kind: "quiet", i: "eyeoff", onClick: function () { setShowHidden(!showHidden); } }, (showHidden ? "收起隐藏的" : "显示隐藏的") + " (" + hiddenN + ")") : null) : null,

      skelList || errList || emptyList || (visible.length
        ? h("div", { className: "list", "data-t": "list" }, visible.map(function (a) {
          return h(AccountRow, { key: a.name, a: a, data: data, expanded: expanded === a.name, onExpand: function () { setExpanded(expanded === a.name ? null : a.name); setMenu(null); }, menu: menu, setMenu: setMenu, onAction: onAction, onSwitch: requestSwitch });
        }))
        : h("div", { className: "list" }, h("div", { className: "empty" }, h("p", null, "没有符合筛选的账号"), h(Btn, { onClick: function () { setFilter("all"); setQuery(""); } }, "清除筛选")))),

      h("div", { className: "tools", "data-t": "tools" }, shownTools.map(toolBtn), restTools.length ? h(Btn, { kind: "quiet", onClick: function () { setOpen(function (o) { return Object.assign({}, o, { more: !o.more }); }); }, t: "more" }, "更多" + (open.more ? " ▾" : " ▸")) : null),
      open.more ? h("div", { className: "tools", "data-t": "more-tools" }, restTools.map(toolBtn), h(Btn, { kind: "quiet", i: "sliders", onClick: function () { setOpen(function (o) { return Object.assign({}, o, { pin: !o.pin }); }); } }, "自定义…")) : null,
      open.pin ? h("section", { className: "panel" }, h("h3", null, "自定义显示"), h("div", { className: "fine", style: { margin: 0 } }, "勾上的按钮常驻显示，没勾的收进「更多」。"),
        TOOLS.map(function (t) { return h("label", { key: t[0], className: "check" }, h("input", { type: "checkbox", checked: pinned.indexOf(t[0]) >= 0, onChange: function () { setPinned(function (pp) { return pp.indexOf(t[0]) >= 0 ? pp.filter(function (x) { return x !== t[0]; }) : pp.concat([t[0]]); }); } }), t[1]); })) : null,
      open.auto ? h(AutoPanel, { data: data, next: next, save: saveCfg, flash: flash, toggle: function () { upd(function (n) { n.pool.enabled = !n.pool.enabled; n.pool.status = n.pool.enabled ? "ok" : "off"; if (!n.pool.enabled) n.running = { busy: false, count: 0, sessions: [] }; }); flash(data.pool.enabled ? "已关掉自动切换" : "已打开自动切换", true); } }) : null,
      open.alerts ? h(AlertsPanel, { data: data, setCfg: setCfg, flash: flash }) : null,

      h("div", { className: "foot-note" },
        h("div", null, "切换改的是 kiro-cli 的登录。Kiro Crew 跟着 kiro-cli 时也会一起换，上面的卡片能看到 Crew 现在用的是谁。"),
        h("div", null, "备份在 ", h("code", null, "~/.shiftkey/accounts/"), "，含登录令牌，请像密码一样保管。"),
        h("div", null, "ShiftKey 版本 " + (data.update ? data.update.current : "v1.6.0"))));

    /* ---- 弹窗 ---- */
    var m = modal, mm = null, close = function () { setModal(null); };
    if (m) {
      if (m.type === "switch") {
        var s = m.slot, w = s.level === "near" ? "（这格已用 " + s.reading.pct + "%，快用完了）" : s.level === "over" ? "（这格已超额，继续用要另外付钱）" : "";
        mm = h(ConfirmModal, { id: "switch", title: "确认切换", icon: "swap", tone: "accent", text: "切到「" + s.name + "」" + REG[s.region] + "？" + w, confirm: "切换", onClose: close, onConfirm: confirmSwitch,
          extra: h("div", { className: "callout" }, h(Ico, { n: "info", s: 14 }), "切换改的是 kiro-cli 的登录，开着的终端聊天要重新打开。") });
      }
      if (m.type === "crew") mm = h(CrewConfirm, { kind: m.kind, onClose: close, onForce: function () { var s2 = m.slot || data.slots[2]; setModal(null); doSwitch(s2); } });
      if (m.type === "login") mm = h(LoginModal, { mode: m.mode, name: m.name, initStep: m.initStep, onClose: close, flash: flash,
        onDone: function () {
          upd(function (n) {
            if (m.mode === "relogin") { var x = n.accounts.find(function (a) { return a.name === m.name; }); if (x) x.login_expired = false; }
            else if (!n.accounts.some(function (a) { return a.name === "新账号"; })) { n.accounts.push({ name: "新账号", email: "new@mail-demo.com", uin: "10299999" }); n.slots.push({ name: "新账号", region: "us", reading: { used: 0, limit: 3000, pct: 0, overage: 0, resets: "01-01", seen: "21:16", plan: "Pro" }, level: "ok", overage: 0, cost: 0 }); }
          });
          setModal(null); flash(m.mode === "relogin" ? "已重新登录「" + m.name + "」" : "已登上，新账号已存为「新账号」", true);
        } });
      if (m.type === "region") mm = h(RegionModal, { data: data, instant: m.instant, onClose: close, onSwitchRegion: function (rg) {
        if (data.running.busy) { setModal({ type: "crew", kind: "running" }); return; }
        upd(function (n) { var cur = n.slots.find(function (x) { return x.current; }); n.slots.forEach(function (x) { x.current = !!cur && x.name === cur.name && x.region === rg; }); });
        setModal(null); flash("已切换区域", true); } });
      if (m.type === "export") mm = h(ExportModal, { initDone: m.initDone, onClose: close });
      if (m.type === "import") mm = h(ImportModal, { onClose: close });
      if (m.type === "usage") mm = h(UsageExportModal, { onClose: close });
      if (m.type === "diagnose") mm = h(DiagnoseModal, { instant: m.instant, onClose: close });
      if (m.type === "curve") mm = h(CurveModal, { name: m.name, days: m.days, onClose: close });
      if (m.type === "rename") mm = h(TextModal, { id: "rename", title: "改名", label: "新名字", initial: m.name, confirm: "改名", onClose: close, onSubmit: function (v) {
        upd(function (n) { var x = n.accounts.find(function (a) { return a.name === m.name; }); n.slots.forEach(function (s) { if (s.name === m.name) s.name = v; }); n.cfg.order = n.cfg.order.map(function (k) { return k.indexOf(m.name + "|") === 0 ? v + k.slice(m.name.length) : k; }); if (x) x.name = v; });
        setModal(null); flash("已改名为「" + v + "」", true); } });
      if (m.type === "note") mm = h(TextModal, { id: "note", title: "「" + m.name + "」的备注", label: "备注", hint: "最多 30 个字，只存在这台电脑上，导出时会带上。", initial: m.note, max: 30, allowEmpty: true, clearLabel: "删掉备注", confirm: "确定", onClose: close, onSubmit: function (v) {
        upd(function (n) { var x = n.accounts.find(function (a) { return a.name === m.name; }); if (x) { if (v) x.note = v; else delete x.note; } });
        setModal(null); flash(v ? "已保存" : "已删掉备注", true); } });
      if (m.type === "remove") mm = h(ConfirmModal, { id: "remove", title: "删除备份", icon: "trash", tone: "bad", danger: true, text: "删除「" + m.name + "」这份备份？只删备份，不影响当前登录。", confirm: "删除", onClose: close, onConfirm: function () {
        upd(function (n) { n.accounts = n.accounts.filter(function (a) { return a.name !== m.name; }); n.slots = n.slots.filter(function (s) { return s.name !== m.name; }); });
        setModal(null); flash("已删除备份「" + m.name + "」", true); } });
    }

    return h("div", { className: "sk", "data-state": state, onClick: function (e) { if (menu && !(e.target.closest && e.target.closest(".menu, [data-t^='menu-']"))) setMenu(null); } },
      h("div", { className: "sk-scroll" }, body),
      mm,
      toast ? h("div", { className: "toast " + (toast.ok ? "ok" : "bad"), role: "status" }, h(Ico, { n: toast.ok ? "check" : "alert", s: 14 }), h("span", null, toast.text)) : null);
  }

  window.SK_App = App;
})();
