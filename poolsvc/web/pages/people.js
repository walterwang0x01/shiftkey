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

  async function act(path, done) {
    try {
      const d = await ctx.api(path, { method: 'POST' });
      msg.textContent = done + (d.notice ? '。' + d.notice : '');
      body.replaceChildren();
      cursor = '';
      await load();
    } catch (e) {
      msg.textContent = e.message;
    }
  }

  // 两个按钮都要二次确认；服务端也会再查一遍（管理员、CSRF、不能吊销自己、至少保留 2 个管理员）
  function revoke(dev) {
    if (!confirm('吊销设备 ' + dev.name + '？这台设备的租约立刻收回，它用的号会变「需重新登录」。'
      + '令牌仍在设备上，直到号重新登录。')) return;
    if (!confirm('再确认一次：吊销设备 ' + dev.name + '？')) return;
    act('/api/v1/admin/devices/' + encodeURIComponent(dev.device_id) + '/revoke', '已吊销 ' + dev.name);
  }

  function revokePerson(p) {
    if (!confirm('吊销 ' + p.name + '？他的全部设备和租约立刻失效，人标为停用。'
      + '他用过的号会全部变「需重新登录」，同号的其他人会被要求换号。')) return;
    if (!confirm('再确认一次：吊销 ' + p.name + '？')) return;
    act('/api/v1/admin/people/' + encodeURIComponent(p.person_id) + '/revoke', '已吊销 ' + p.name);
  }

  function personButton(p) {
    return ctx.isAdmin && p.status === 'active'
      ? h('button', { 'data-testid': 'people-revoke-person-' + p.person_id, onclick: () => revokePerson(p) }, '吊销此人')
      : '';
  }

  function deviceRow(p, dev, first) {
    return h('tr', { 'data-testid': 'people-row-' + dev.device_id },
      h('td', {}, first ? p.name : ''),
      h('td', {}, first ? p.status : ''),
      h('td', {}, dev.name + '（' + dev.os + '）' + (dev.revoked ? ' 已吊销' : '')),
      h('td', {}, dev.last_report_at || '没有上报'),
      h('td', {}, first ? usageText(p.month_usage) : ''),
      h('td', {}, ctx.isAdmin && !dev.revoked
        ? h('button', { 'data-testid': 'people-revoke-' + dev.device_id, onclick: () => revoke(dev) }, '吊销设备')
        : '', first ? ' ' : '', first ? personButton(p) : ''));
  }

  async function load() {
    const d = await ctx.api('/api/v1/web/people?limit=100' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''));
    for (const p of d.items) {
      if (p.devices.length === 0) {
        body.append(h('tr', { 'data-testid': 'people-row-' + p.person_id },
          h('td', {}, p.name), h('td', {}, p.status), h('td', { class: 'muted' }, '没有设备'),
          h('td', {}, ''), h('td', {}, usageText(p.month_usage)), h('td', {}, personButton(p))));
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
