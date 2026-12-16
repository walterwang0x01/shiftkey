export const title = '报告';

export async function render(root, ctx) {
  const { h } = ctx;
  const out = h('div', { 'data-testid': 'reports-body' });
  const month = h('input', { type: 'month', 'data-testid': 'reports-month-input' });

  const table = (id, heads, rows) => h('table', { 'data-testid': 'reports-' + id },
    h('thead', {}, h('tr', {}, ...heads.map((t) => h('th', {}, t)))),
    h('tbody', {}, rows.length ? rows : h('tr', {}, h('td', { class: 'muted', colspan: String(heads.length) }, '没有数据'))));
  const row = (...cells) => h('tr', {}, ...cells.map((c) => h('td', {}, c == null ? '' : c)));

  async function load() {
    const d = await ctx.api('/api/v1/web/reports' + (month.value ? '?month=' + encodeURIComponent(month.value) : ''));
    if (!month.value) month.value = d.month;
    out.replaceChildren(
      h('div', { class: 'cards' },
        h('div', { class: 'card', 'data-testid': 'reports-total' }, '全池用量', h('b', {}, d.pool_usage_total)),
        h('div', { class: 'card', 'data-testid': 'reports-stop-count' }, '停借次数', h('b', {}, d.stop_count))),
      h('h3', {}, '每人用量'),
      table('per-person', ['人员', '用量'], d.per_person.map((r) => row(r.name, r.credit))),
      h('h3', {}, '每号用量'),
      table('per-account', ['账号', '用量'], d.per_account.map((r) => row(r.alias, r.credit))),
      h('h3', {}, '每号差额（号上涨的点数减去设备上报之和，不摊给个人）'),
      table('recon', ['账号', '号上涨', '设备上报', '差额', '差额占比'],
        d.recon.map((r) => row(r.alias, r.used_delta, r.reported_sum, r.diff, (r.diff_ratio * 100).toFixed(1) + '%'))),
      h('h3', {}, '闲置复核名单'),
      table('review', ['账号', '最后被借时间'], d.review_list.map((r) => row(r.alias, r.last_borrowed_at || '从没被借'))));
  }

  month.addEventListener('change', load);
  root.append(h('label', {}, '月份 ', month), out);
  await load();
}
