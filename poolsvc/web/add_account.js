// 「添加账号」弹窗。accounts.js 里按钮的 onclick 写：
//   () => import('/web/add_account.js').then((m) => m.addAccount(reload))
// 也可以直接调 window.poolAddAccount(reload)（本文件被加载过之后）。reload 可省略，入池成功后调用它刷新列表。
import { api, h } from '/web/app.js';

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
    file, pass, h('button', { 'data-testid': 'add-account-skex-submit', onclick: () => submit(false) }, '入池'));
}

export function addAccount(reload) {
  const msg = h('p', { class: 'error', 'data-testid': 'add-account-message' });
  const dlg = h('dialog', { class: 'dialog', 'data-testid': 'add-account-dialog' });
  const close = () => { dlg.close(); dlg.remove(); };
  const done = (text) => { close(); if (reload) reload(); else alert(text); };
  dlg.append(h('h3', {}, '添加账号'), skexSection(msg, done), msg,
    h('p', {}, h('button', { 'data-testid': 'add-account-close', onclick: close }, '关闭')));
  document.body.append(dlg);
  dlg.showModal();
}

window.poolAddAccount = addAccount;
