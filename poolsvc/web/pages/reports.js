export const title = '报告';

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const out = h('div', { 'data-testid': 'reports-body' });
  const month = h('input', { type: 'month', 'data-testid': 'reports-month-input' });
  const NONE = '这个月还没有数据';

  const table = (id, heads, rows) => h('table', { 'data-testid': 'reports-' + id },
    h('thead', {}, h('tr', {}, ...heads.map((t) => h('th', {}, t)))),
    h('tbody', {}, rows.length ? rows : h('tr', {}, h('td', { class: 'muted', colspan: String(heads.length) }, NONE))));
  const row = (...cells) => h('tr', {}, ...cells.map((c) => h('td', {}, c == null ? '' : c)));
  const withBars = (list, label) => {
    const max = Math.max(1, ...list.map((r) => r.credit));
    return list.map((r) => row(label(r), ui.fmt(r.credit), h('div', { class: 'barcell' }, ui.bar((r.credit / max) * 100))));
  };

  async function load() {
    const d = await ctx.api('/api/v1/web/reports' + (month.value ? '?month=' + encodeURIComponent(month.value) : ''));
    if (!month.value) month.value = d.month;
    out.replaceChildren(
      h('div', { class: 'cards' },
        h('div', { class: 'card stat', 'data-testid': 'reports-total' }, h('b', {}, ui.fmt(d.pool_usage_total)), h('div', { class: 'l' }, '全池用量')),
        h('div', { class: 'card stat ' + (d.stop_count ? 'warn' : ''), 'data-testid': 'reports-stop-count' }, h('b', {}, String(d.stop_count)), h('div', { class: 'l' }, '停借次数'))),
      h('div', { class: 'bigs' },
        h('div', {}, h('h3', { class: 'sec' }, '每人用量'), table('per-person', ['人员', '用量', ''], withBars(d.per_person, (r) => r.name))),
        h('div', {}, h('h3', { class: 'sec' }, '每号用量'), table('per-account', ['账号', '用量', ''], withBars(d.per_account, (r) => r.alias)))),
      h('h3', { class: 'sec' }, '每号差额', h('small', {}, '号上涨的点数减去设备上报之和，不摊给个人')),
      table('recon', ['账号', '号上涨', '设备上报', '差额', '差额占比'],
        d.recon.map((r) => row(r.alias, ui.fmt(r.used_delta), ui.fmt(r.reported_sum), ui.fmt(r.diff),
          r.diff_ratio >= 0.3 ? ui.chip((r.diff_ratio * 100).toFixed(1) + '% 偏高', 'red') : (r.diff_ratio * 100).toFixed(1) + '%'))),
      h('h3', { class: 'sec' }, '闲置复核名单'),
      table('review', ['账号', '最后被借时间', '建议'],
        d.review_list.map((r) => row(r.alias, r.last_borrowed_at ? ui.when(r.last_borrowed_at) : '从没被借', h('span', { class: 'mut' }, '确认还要不要，不要就「移出」')))));
  }

  month.addEventListener('change', load);
  root.append(ui.page('报告', '按月看谁用了多少、哪个号对不上账、哪些号没人用', h('label', { class: 'f' }, h('span', {}, '月份'), month)), out);
  await load();
}
