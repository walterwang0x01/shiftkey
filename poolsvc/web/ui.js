// 页面共用的小部件：建元素、标签、提示条、空状态、进度条、圆环、开关、弹窗、抽屉、时间和数字格式。
// 文字一律走 textContent（h 里的文字节点），数据里有 < > 也不会被当成标签。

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

// 往容器里放一串内容，null 和 false 跳过（原生 append 会把 null 写成文字「null」）
export const put = (parent, ...kids) => { for (const c of kids.flat()) if (c != null && c !== false) parent.append(c); return parent; };

export const fmt = (n) => (typeof n === 'number' ? n.toLocaleString('en-US') : String(n == null ? '' : n));
export const REGION_NAMES = { 'us-east-1': '美国', 'eu-central-1': '欧洲' };
export const regionLabel = (r) => (r ? (REGION_NAMES[r] ? r + '（' + REGION_NAMES[r] + '）' : r) : '区域未读到');

export const chip = (text, kind) => h('span', { class: 'chip' + (kind ? ' ' + kind : '') }, text);
export const banner = (kind, ...kids) => h('div', { class: 'banner ' + kind }, ...kids);
export const page = (title, sub, ...right) => h('div', { class: 'row' },
  h('div', {}, h('h1', { class: 'pt' }, title), h('p', { class: 'sub' }, sub)), h('span', { class: 'sp' }), ...right);

// 空状态：说清下一步点哪里。action 是一个按钮或链接元素（可省略）。
export function empty(title, text, action, testid) {
  return h('div', { class: 'empty-state', 'data-testid': testid || null }, h('h4', {}, title), h('p', {}, text), action || null);
}

// "2026-12-18T13:10:00Z" 显示成本地的「12-18 13:10」；没有就写 fallback
export function when(iso, fallback) {
  if (!iso) return fallback || '';
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const p = (n) => String(n).padStart(2, '0');
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

// 进度条：用 CSSOM 设宽度（页面不写 style 属性，CSP 不放行）
export function bar(pct, kind) {
  const i = h('i');
  i.style.width = Math.max(0, Math.min(100, pct)) + '%';
  return h('div', { class: 'bar' + (kind ? ' ' + kind : '') }, i);
}

export function ring(pct, kind, ...inner) {
  const r = h('div', { class: 'ring' + (kind ? ' ' + kind : '') }, h('i', {}, h('div', {}, ...inner)));
  r.style.setProperty('--p', String(Math.max(0, Math.min(100, pct))));
  return r;
}

// 开关：button，aria-pressed 记当前值，点一下翻转
export function toggle(on, testid) {
  const b = h('button', { type: 'button', class: 'sw' + (on ? ' on' : ''), 'aria-pressed': String(!!on), 'data-testid': testid || null });
  b.addEventListener('click', () => {
    const next = b.getAttribute('aria-pressed') !== 'true';
    b.setAttribute('aria-pressed', String(next));
    b.classList.toggle('on', next);
  });
  b.value = () => b.getAttribute('aria-pressed') === 'true';
  return b;
}

// 弹窗和抽屉：点背景或「关闭」关掉。返回 {el, close}
export function modal(title, ...body) {
  const bg = h('div', { class: 'modal-bg', 'data-testid': 'modal' });
  const close = () => bg.remove();
  bg.append(h('div', { class: 'modal' },
    h('div', { class: 'row' }, h('h3', {}, title), h('span', { class: 'sp' }),
      h('button', { class: 'btn sm', 'data-testid': 'modal-close', onclick: close }, '关闭')),
    ...body.filter((c) => c != null && c !== false)));
  bg.addEventListener('click', (e) => { if (e.target === bg) close(); });
  document.body.append(bg);
  return { el: bg, close };
}

export function drawer(title, sub, ...body) {
  const el = h('aside', { class: 'drawer', 'data-testid': 'drawer' });
  const close = () => el.remove();
  el.append(h('div', { class: 'row' }, h('h3', {}, title), h('span', { class: 'sp' }),
    h('button', { class: 'btn sm', 'data-testid': 'drawer-close', onclick: close }, '关闭')),
  h('p', { class: 'mut sm' }, sub), ...body.filter((c) => c != null && c !== false));
  document.querySelectorAll('aside.drawer').forEach((d) => d.remove());
  document.body.append(el);
  return { el, close };
}
