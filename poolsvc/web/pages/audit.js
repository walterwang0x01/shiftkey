export const title = '审计';

export async function render(root, ctx) {
  const { h } = ctx;
  const body = h('tbody', { 'data-testid': 'audit-rows' });
  const more = h('button', { 'data-testid': 'audit-more-button', hidden: true }, '加载更多');
  const field = (id, label, type) => h('label', {}, label + ' ', h('input', { id: 'audit-' + id, type: type || 'text', 'data-testid': 'audit-filter-' + id }));
  const filters = h('form', { 'data-testid': 'audit-filter-form' },
    field('actor', '按人（编号）'), field('action', '动作'),
    field('from', '开始（如 2026-12-01T00:00:00Z）'), field('to', '结束'),
    h('button', { type: 'submit', 'data-testid': 'audit-search-button' }, '查询'));
  let cursor = '';

  function query() {
    const q = new URLSearchParams({ limit: '100' });
    for (const k of ['actor', 'action', 'from', 'to']) {
      const v = filters.querySelector('#audit-' + k).value.trim();
      if (v) q.set(k, v);
    }
    if (cursor) q.set('cursor', cursor);
    return q.toString();
  }

  const show = (v) => (v == null ? '' : JSON.stringify(v));

  async function load() {
    const d = await ctx.api('/api/v1/web/audit?' + query());
    for (const r of d.items) {
      body.append(h('tr', { 'data-testid': 'audit-row-' + r.audit_id },
        h('td', {}, r.ts), h('td', {}, r.actor_name || r.actor), h('td', {}, r.action),
        h('td', {}, r.target), h('td', {}, show(r.before)), h('td', {}, show(r.after))));
    }
    if (d.items.length === 0 && !cursor) body.append(h('tr', {}, h('td', { class: 'muted', colspan: '6', 'data-testid': 'audit-empty' }, '没有符合条件的记录')));
    cursor = d.next_cursor || '';
    more.hidden = !cursor;
  }

  filters.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    body.replaceChildren();
    cursor = '';
    try { await load(); } catch (e) { body.replaceChildren(h('tr', {}, h('td', { colspan: '6', class: 'error' }, e.message))); }
  });
  more.addEventListener('click', load);

  root.append(filters,
    h('table', {},
      h('thead', {}, h('tr', {}, ...['时间', '谁', '动作', '对象', '改前', '改后'].map((t) => h('th', {}, t)))),
      body),
    more);
  await load();
}
