// 「添加账号」弹窗。accounts.js 里按钮的 onclick 写：
//   () => import('/web/add_account.js').then((m) => m.addAccount(reload))
// 也可以直接调 window.poolAddAccount(reload)（本文件被加载过之后）。reload 可省略，入池成功后调用它刷新列表。
import { api, h } from '/web/app.js';
import { banner } from '/web/ui.js';

const OVERWRITE_PREFIX = '这些号已在池里，继续会覆盖它们的令牌：';

function toBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',', 2)[1] || '');
    r.onerror = () => reject(new Error('读不了这个文件'));
    r.readAsDataURL(file);
  });
}

function skexSection(msg, done) {
  const file = h('input', { type: 'file', accept: '.skex', 'data-testid': 'add-account-skex-file' });
  const pass = h('input', { type: 'password', autocomplete: 'off', 'data-testid': 'add-account-skex-passphrase', placeholder: '导出时设的口令' });
  async function submit(confirmOverwrite) {
    msg.textContent = '';
    if (!file.files[0] || !pass.value) { msg.textContent = '先选文件、填口令'; return; }
    const body = { file_b64: await toBase64(file.files[0]), passphrase: pass.value, confirm_overwrite: confirmOverwrite };
    try {
      const r = await api('/api/v1/admin/accounts/skex', { method: 'POST', body });
      pass.value = '';
      done('已入池 ' + r.results.length + ' 个号');
    } catch (e) {
      if (!confirmOverwrite && e.message.startsWith(OVERWRITE_PREFIX)) {
        if (confirm(e.message + '\n确定覆盖？')) return submit(true);
        return;
      }
      msg.textContent = e.message;
    }
  }
  return h('section', {}, h('h4', {}, '上传 .skex 文件'),
    h('p', { class: 'muted' }, '在已登录的电脑上用「导出」得到 .skex 文件，口令只用于这一次上传，服务器不保存。'),
    file, pass, h('button', { class: 'btn pri', 'data-testid': 'add-account-skex-submit', onclick: () => submit(false) }, '入池'));
}

const LOGIN = '/api/v1/admin/accounts/login/';

function loginSection(msg, done) {
  const box = h('div', { 'data-testid': 'add-account-login-box' });
  const startUrl = h('input', { 'data-testid': 'add-account-start-url', placeholder: '登录地址，留空用 Builder ID' });
  const region = h('input', { 'data-testid': 'add-account-region', placeholder: '登录区域，留空用 us-east-1' });
  let timer = null;
  const stop = () => { clearInterval(timer); timer = null; };

  function showReady(r) {
    stop();
    const alias = h('input', { value: r.alias, maxlength: 64, 'data-testid': 'add-account-alias' });
    const rows = r.regions.map((x) => h('li', {}, x.region + (x.name ? '（' + x.name + '）' : '') + '：' +
      (x.used == null ? '读不到额度' : x.used + ' / ' + x.limit + (x.overage ? '，超额 ' + x.overage : ''))));
    async function save(confirmOverwrite) {
      try {
        await api(LOGIN + 'confirm', { method: 'POST', body: { alias: alias.value, confirm_overwrite: confirmOverwrite } });
        done('已入池 ' + alias.value);
      } catch (e) {
        if (!confirmOverwrite && e.message.startsWith(OVERWRITE_PREFIX)) {
          if (confirm(e.message + '\n确定覆盖？')) return save(true);
          return;
        }
        msg.textContent = e.message;
      }
    }
    box.replaceChildren(h('p', {}, '登录成功：' + r.email_masked), h('ul', {}, rows), alias,
      h('button', { class: 'btn blue', 'data-testid': 'add-account-login-confirm', onclick: () => save(false) }, '确认入池'));
  }

  async function tick() {
    try {
      const r = await api(LOGIN + 'poll', { method: 'POST', body: {} });
      if (r.status === 'ready') showReady(r);
    } catch (e) { stop(); msg.textContent = e.message; box.replaceChildren(startButton); }
  }

  const startButton = h('button', {
    class: 'btn pri', 'data-testid': 'add-account-login-start',
    onclick: async () => {
      msg.textContent = '';
      try {
        const body = {};
        if (startUrl.value) body.start_url = startUrl.value;
        if (region.value) body.region = region.value;
        const r = await api(LOGIN + 'start', { method: 'POST', body });
        box.replaceChildren(h('p', {}, '在浏览器打开下面的网址，用要加入的号登录（' + Math.floor(r.expires_in / 60) + ' 分钟内有效）：'),
          h('p', {}, h('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer', 'data-testid': 'add-account-login-url' }, r.url)),
          h('p', { class: 'codebox', 'data-testid': 'add-account-login-code' }, r.code),
          h('p', { class: 'muted' }, '等待登录完成……'));
        timer = setInterval(tick, Math.max(2, r.interval) * 1000);
      } catch (e) { msg.textContent = e.message; }
    },
  }, '开始登录');
  box.append(startUrl, region, startButton);
  const wrap = h('section', {}, h('h4', {}, '页面登录'), box);
  wrap.stop = stop;
  return wrap;
}

export function addAccount(reload) {
  const msg = h('p', { class: 'error', 'data-testid': 'add-account-message' });
  const dlg = h('dialog', { class: 'dialog', 'data-testid': 'add-account-dialog' });
  const login = loginSection(msg, (t) => done(t));
  const close = () => {
    login.stop();
    api('/api/v1/admin/accounts/login/cancel', { method: 'POST', body: {} }).catch(() => {});
    dlg.close();
    dlg.remove();
  };
  const done = (text) => { close(); if (reload) reload(); else alert(text); };
  dlg.append(h('h3', {}, '入池新账号'), login, skexSection(msg, done),
    h('section', {}, h('h4', {}, '在电脑上推送'), h('p', { class: 'muted' }, '网页不收账号令牌。在已登录该账号的电脑上运行：'),
      h('pre', { class: 'cmd' }, 'sk pool push'), h('p', { class: 'muted' }, '批量用：'), h('pre', { class: 'cmd' }, 'sk pool import')),
    banner('amber', '已在池里的号会提示「继续会覆盖它们的令牌」，要再点一次确认。'), msg,
    h('p', {}, h('button', { class: 'btn', 'data-testid': 'add-account-close', onclick: close }, '关闭')));
  document.body.append(dlg);
  dlg.showModal();
}

window.poolAddAccount = addAccount;
