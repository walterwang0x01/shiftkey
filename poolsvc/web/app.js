// 外壳：登录（飞书或用户名密码，未登录跳 /login）后的会话、菜单（按 web/pages/ 下的文件自动列出）、页面切换。
// 页面模块约定：export const title；export async function render(root, ctx)。
// ctx = { api(path, opts), h(tag, attrs, ...children), isAdmin, role, person }
// 浏览器只拿到 HttpOnly 会话，页面脚本读不到它；改动请求带 X-CSRF-Token。

const PAGE_LIST = JSON.parse(document.getElementById('pages-data').textContent);
const ROLE_NAME = { admin: '管理员', viewer: '查看者', member: '成员' };

let csrf = '';

// 建元素。文字一律走 textContent，数据里有 < > 也不会被当成标签。
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c != null && c !== false) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (init.method !== 'GET') init.headers['X-CSRF-Token'] = csrf;
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, init);
  if (r.status === 401) {
    location.href = '/login';
    throw new Error('需要登录');
  }
  const data = r.status === 204 ? null : await r.json();
  if (!r.ok) throw new Error((data && data.message) || ('请求失败 ' + r.status));
  return data;
}

async function boot() {
  const s = await api('/api/v1/web/session');
  csrf = s.csrf_token;
  const ctx = { api, h, person: s.person, role: s.person.role, isAdmin: s.person.role === 'admin',
    localLogin: !!s.local_login, mustChangePassword: !!s.must_change_password };
  document.getElementById('who').textContent = s.person.name + '（' + (ROLE_NAME[s.person.role] || s.person.role) + '）';
  document.getElementById('logout').addEventListener('click', async () => {
    await api('/auth/web/logout', { method: 'POST' });
    location.href = '/';
  });

  const pages = {};
  for (const name of PAGE_LIST) pages[name] = await import('/web/pages/' + name + '.js');
  const menu = document.getElementById('menu');
  for (const name of PAGE_LIST) {
    menu.append(h('a', { href: '#' + name, 'data-testid': 'menu-' + name }, pages[name].title || name));
  }

  async function show() {
    // 还在用生成的初始密码：先去改密码
    const want = ctx.mustChangePassword && PAGE_LIST.includes('password') ? 'password' : location.hash.slice(1);
    const name = PAGE_LIST.includes(want) ? want : PAGE_LIST[0];
    for (const a of menu.children) a.classList.toggle('active', a.getAttribute('href') === '#' + name);
    const root = document.getElementById('page');
    root.replaceChildren();
    try {
      await pages[name].render(root, ctx);
    } catch (e) {
      root.replaceChildren(h('p', { class: 'error', 'data-testid': 'page-error' }, e.message));
    }
  }
  window.addEventListener('hashchange', show);
  await show();
}

boot().catch((e) => {
  document.getElementById('page').replaceChildren(h('p', { class: 'error', 'data-testid': 'shell-error' }, e.message));
});
