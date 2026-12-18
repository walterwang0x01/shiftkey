import { openDrawer, summary } from '/web/dev_settings.js';

export const title = '人员和设备';

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const body = h('tbody', { 'data-testid': 'people-rows' });
  const more = h('button', { class: 'btn', 'data-testid': 'people-more-button', hidden: true }, '加载更多');
  const msg = h('p', { class: 'muted', 'data-testid': 'people-message' });
  const holder = h('div', {});
  let cursor = '';
  let count = 0;

  function usageText(list) {
    return list.length ? list.map((u) => ui.chip(u.alias + ' ' + ui.fmt(u.credit))) : h('span', { class: 'mut sm' }, '本月没有用量');
  }

  async function act(path, done) {
    try {
      const d = await ctx.api(path, { method: 'POST' });
      msg.textContent = done + (d.notice ? '。' + d.notice : '');
      body.replaceChildren();
      cursor = '';
      count = 0;
      await load();
    } catch (e) {
      msg.textContent = e.message;
    }
  }

  // 两个按钮都要二次确认；服务端也会再查一遍（管理员、CSRF、不能吊销自己、至少保留 2 个管理员）
  function revoke(dev) {
    if (!confirm('吊销设备 ' + dev.name + '？这台设备的租约立刻收回，号池不再给它发令牌，'
      + '设备手里的令牌最晚 60 分钟后失效。号不用重新登录。')) return;
    if (!confirm('再确认一次：吊销设备 ' + dev.name + '？')) return;
    act('/api/v1/admin/devices/' + encodeURIComponent(dev.device_id) + '/revoke', '已吊销 ' + dev.name);
  }

  function revokePerson(p) {
    if (!confirm('吊销 ' + p.name + '？他的全部设备和租约立刻失效，人标为停用。'
      + '号池不再给他的设备发令牌，设备手里的令牌最晚 60 分钟后失效；他用过的号不用重新登录。')) return;
    if (!confirm('再确认一次：吊销 ' + p.name + '？')) return;
    act('/api/v1/admin/people/' + encodeURIComponent(p.person_id) + '/revoke', '已吊销 ' + p.name);
  }

  function personButton(p) {
    return ctx.isAdmin && p.status === 'active' && p.person_id !== 'server-pool'    // 服务器专用的人不能整个吊销
      ? h('button', { class: 'btn danger sm ghost', 'data-testid': 'people-revoke-person-' + p.person_id, onclick: () => revokePerson(p) }, '吊销此人')
      : '';
  }

  const reload = () => { body.replaceChildren(); cursor = ''; count = 0; return load(); };

  function leaseCell(dev) {
    if (dev.revoked || !dev.lease) return h('span', { class: 'mut sm' }, dev.revoked ? '' : '没借号');
    return ui.chip(dev.lease.alias + ' · ' + (dev.lease.region || '区域未读到'), 'blue');
  }

  function deviceRow(p, dev, first) {
    const s = dev.settings;
    return h('tr', { class: dev.revoked ? 'dim' : '', 'data-testid': 'people-row-' + dev.device_id },
      h('td', {}, first ? [h('b', {}, p.name), h('div', {}, ui.chip(p.status, p.status === 'active' ? 'green' : 'red'))] : ''),
      h('td', {}, dev.name, ' ', h('span', { class: 'sm mut' }, '（' + dev.os + '）'), dev.revoked ? ui.chip('已吊销', 'red') : ''),
      h('td', {}, leaseCell(dev)),
      h('td', { class: 'sm' }, ui.when(dev.last_report_at, '没有上报')),
      h('td', {}, dev.revoked ? '' : (s.configured || s.mode === 'own' ? summary(s, s.mode === 'own') : h('span', { class: 'mut sm' }, '未设置（设备用自己的）'))),
      h('td', {}, first ? usageText(p.month_usage) : ''),
      h('td', { class: 'nowrap' }, ctx.isAdmin && !dev.revoked
        ? [h('button', { class: 'btn sm', 'data-testid': 'people-settings-' + dev.device_id, onclick: () => openDrawer(ctx, dev, reload) }, '设置'), ' ',
          h('button', { class: 'btn danger sm', 'data-testid': 'people-revoke-' + dev.device_id, onclick: () => revoke(dev) }, '吊销设备')]
        : '', first ? ' ' : '', first ? personButton(p) : ''));
  }

  async function load() {
    const d = await ctx.api('/api/v1/web/people?limit=100' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''));
    for (const p of d.items) {
      count += 1;
      if (p.devices.length === 0) {
        body.append(h('tr', { 'data-testid': 'people-row-' + p.person_id },
          h('td', {}, h('b', {}, p.name), h('div', {}, ui.chip(p.status, p.status === 'active' ? 'green' : 'red'))),
          h('td', { class: 'muted', colspan: 5 }, '没有设备。让 TA 在自己电脑上运行 ', h('code', {}, 'sk pool join')),
          h('td', {}, personButton(p))));
      } else {
        p.devices.forEach((dev, i) => body.append(deviceRow(p, dev, i === 0)));
      }
    }
    cursor = d.next_cursor || '';
    more.hidden = !cursor;
    holder.replaceChildren(count ? '' : ui.empty('还没有人带设备进来',
      '人员用飞书登录后，在自己的电脑上运行 sk pool join；服务器用「服务器」页的一次性命令。',
      h('a', { class: 'btn', href: '#servers', 'data-testid': 'people-go-servers' }, '去服务器页'), 'people-empty'));
  }
  more.addEventListener('click', load);

  root.append(ui.page('人员和设备', '谁有哪些设备，现在借着哪个号，本月用了多少'), msg,
    h('table', {},
      h('thead', {}, h('tr', {}, ...['人员', '设备', '现在借的号（区域）', '最后上报', '自动切换', '本月每号用量', '操作'].map((t) => h('th', {}, t)))),
      body),
    holder, more,
    h('p', { class: 'hint' }, '点设备行的「设置」打开右侧抽屉，改这台设备的自动切换。'));
  await load();
}
