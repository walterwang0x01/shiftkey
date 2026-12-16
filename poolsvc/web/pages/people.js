export const title = '人员和设备';

export async function render(root, ctx) {
  const { h } = ctx;
  const body = h('tbody', { 'data-testid': 'people-rows' });
  const more = h('button', { 'data-testid': 'people-more-button', hidden: true }, '加载更多');
  const msg = h('p', { class: 'muted', 'data-testid': 'people-message' });
  let cursor = '';

  function usageText(list) {
    return list.length ? list.map((u) => u.alias + ' ' + u.credit).join('，') : '本月没有用量';
  }

  async function revoke(dev) {
    if (!confirm('吊销设备 ' + dev.name + '？这个人的租约会被收回。')) return;
    try {
      await ctx.api('/api/v1/admin/devices/' + encodeURIComponent(dev.device_id) + '/revoke', { method: 'POST' });
      msg.textContent = '已吊销 ' + dev.name;
      body.replaceChildren();
      cursor = '';
      await load();
    } catch (e) {
      msg.textContent = e.message;
    }
  }

  function deviceRow(p, dev, first) {
    return h('tr', { 'data-testid': 'people-row-' + dev.device_id },
      h('td', {}, first ? p.name : ''),
      h('td', {}, first ? p.status : ''),
      h('td', {}, dev.name + '（' + dev.os + '）' + (dev.revoked ? ' 已吊销' : '')),
      h('td', {}, dev.last_report_at || '没有上报'),
      h('td', {}, first ? usageText(p.month_usage) : ''),
      h('td', {}, ctx.isAdmin && !dev.revoked
        ? h('button', { 'data-testid': 'people-revoke-' + dev.device_id, onclick: () => revoke(dev) }, '吊销')
        : ''));
  }

  async function load() {
    const d = await ctx.api('/api/v1/web/people?limit=100' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''));
    for (const p of d.items) {
      if (p.devices.length === 0) {
        body.append(h('tr', { 'data-testid': 'people-row-' + p.person_id },
          h('td', {}, p.name), h('td', {}, p.status), h('td', { class: 'muted' }, '没有设备'),
          h('td', {}, ''), h('td', {}, usageText(p.month_usage)), h('td', {}, '')));
      } else {
        p.devices.forEach((dev, i) => body.append(deviceRow(p, dev, i === 0)));
      }
    }
    cursor = d.next_cursor || '';
    more.hidden = !cursor;
  }
  more.addEventListener('click', load);

  root.append(msg,
    h('table', {},
      h('thead', {}, h('tr', {}, ...['人员', '状态', '设备', '最后上报', '本月每号用量', '操作'].map((t) => h('th', {}, t)))),
      body),
    more);
  await load();
}
