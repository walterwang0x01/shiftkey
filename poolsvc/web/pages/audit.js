export const title = '审计';

const short = (v) => (v == null ? '—' : (typeof v === 'object'
  ? Object.entries(v).map(([k, x]) => k + ': ' + (typeof x === 'object' ? JSON.stringify(x) : x)).join('，')
  : String(v)));

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const body = h('tbody', { 'data-testid': 'audit-rows' });
  const more = h('button', { class: 'btn', 'data-testid': 'audit-more-button', hidden: true }, '加载更多');
  const holder = h('div', {});
  const field = (id, label, ph) => h('label', { class: 'f' }, h('span', {}, label),
    h('input', { id: 'audit-' + id, type: 'text', placeholder: ph || '', 'data-testid': 'audit-filter-' + id }));
  const filters = h('form', { class: 'card', 'data-testid': 'audit-filter-form' }, h('div', { class: 'row' },
    field('actor', '谁（人员编号）'), field('action', '动作'),
    field('from', '开始', '2026-12-01T00:00:00Z'), field('to', '结束', '2026-12-18T00:00:00Z'),
    h('button', { type: 'submit', class: 'btn pri', 'data-testid': 'audit-search-button' }, '查询')));
  let cursor = '';
  let shown = 0;

  function query() {
    const q = new URLSearchParams({ limit: '100' });
    for (const k of ['actor', 'action', 'from', 'to']) {
      const v = filters.querySelector('#audit-' + k).value.trim();
      if (v) q.set(k, v);
    }
    if (cursor) q.set('cursor', cursor);
    return q.toString();
  }

  const kindOf = (a) => (/revoke|remove|delete|clear|locked/.test(a) ? 'red' : (/settings|update|set/.test(a) ? 'blue' : ''));

  function row(r) {
    const detail = h('tr', { hidden: true }, h('td', { colspan: 5 },
      h('div', { class: 'sm mut' }, '改前'), h('pre', { class: 'json' }, JSON.stringify(r.before, null, 2) || 'null'),
      h('div', { class: 'sm mut' }, '改后'), h('pre', { class: 'json' }, JSON.stringify(r.after, null, 2) || 'null')));
    const main = h('tr', { class: 'clickable', 'data-testid': 'audit-row-' + r.audit_id, onclick: () => { detail.hidden = !detail.hidden; } },
      h('td', { class: 'nowrap' }, ui.when(r.ts)), h('td', {}, r.actor_name || r.actor), h('td', {}, ui.chip(r.action, kindOf(r.action))),
      h('td', {}, r.target), h('td', { class: 'sm' }, short(r.before), ' → ', short(r.after)));
    return [main, detail];
  }

  async function load() {
    const d = await ctx.api('/api/v1/web/audit?' + query());
    for (const r of d.items) { body.append(...row(r)); shown += 1; }
    holder.replaceChildren(shown ? '' : ui.empty('没有符合条件的记录', '换个时间范围或把条件清空再查。', null, 'audit-empty'));
    cursor = d.next_cursor || '';
    more.hidden = !cursor;
  }

  filters.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    body.replaceChildren();
    cursor = '';
    shown = 0;
    try { await load(); } catch (e) { holder.replaceChildren(h('p', { class: 'error' }, e.message)); }
  });
  more.addEventListener('click', load);

  root.append(ui.page('审计', '谁在什么时候改了什么。只读，不能改'), filters,
    h('table', {},
      h('thead', {}, h('tr', {}, ...['时间', '谁', '动作', '对象', '改前 → 改后'].map((t) => h('th', {}, t)))),
      body),
    holder, more,
    h('p', { class: 'hint' }, '点一行展开完整的改前、改后内容。'));
  await load();
}
