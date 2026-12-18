import { fields, summary, openDrawer } from '/web/dev_settings.js';

export const title = '自动切换设置';

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const d = await ctx.api('/api/v1/admin/device-settings');
  const msg = h('p', { class: 'error', 'data-testid': 'devset-message' });
  const reload = async () => { root.replaceChildren(); await render(root, ctx); };

  // 池默认值：一份表单
  const form = fields(d.pool_default);
  const poolBox = h('div', { class: 'card' },
    h('div', { class: 'row' }, h('b', {}, '池默认值'), h('span', { class: 'sp' }),
      h('span', { class: 'mut sm' }, '新设备、没单独设置的设备都用它')),
    d.pool_default_set ? null : ui.banner('amber', '还没设过池默认值：现在设备用自己本机的设置，保存后才会下发。'),
    h('div', { class: 'card narrow' }, form.el),
    ctx.isAdmin ? h('p', {}, h('button', {
      class: 'btn pri', 'data-testid': 'devset-default-save',
      onclick: async () => {
        try {
          await ctx.api('/api/v1/admin/device-settings/default', { method: 'PUT', body: form.value() });
          await reload();
        } catch (e) { msg.textContent = e.message; }
      },
    }, '保存池默认值'), ' ', h('span', { class: 'hint' }, '保存后所有「跟随默认」的设备下次续租生效')) : null);

  const live = d.items.filter((x) => !x.revoked);
  const state = (x) => {
    if (!x.settings) return h('span', { class: 'mut sm' }, '未下发');
    if (x.mode === 'default') return ui.chip(x.pending ? '跟随默认 · 待设备拿到' : '跟随默认 · 设备已拿到', x.pending ? 'amber' : 'green');
    return x.pending ? ui.chip('待设备下次续租拿到', 'amber') : ui.chip('设备已拿到 · ' + ui.when(x.applied_at), 'green');
  };
  const rows = live.map((x) => {
    const dev = { device_id: x.device_id, name: x.name, os: x.os, settings: x.settings ? { mode: x.mode, ...x.settings, reported: x.reported } : null };
    return h('tr', { 'data-testid': 'devset-row-' + x.device_id },
      h('td', {}, h('b', {}, x.name), ' ', h('span', { class: 'sm mut' }, '（' + x.os + '）')),
      h('td', {}, x.person_name),
      h('td', {}, x.settings ? summary(x.settings, x.mode === 'own') : h('span', { class: 'mut sm' }, '设备用自己的')),
      h('td', {}, x.reported ? summary(x.reported, true) : h('span', { class: 'mut sm' }, '还没报过')),
      h('td', {}, state(x)),
      h('td', { class: 'nowrap' }, ctx.isAdmin ? [
        h('button', { class: 'btn sm', 'data-testid': 'devset-edit-' + x.device_id, onclick: () => openDrawer(ctx, dev, reload) }, '修改'), ' ',
        x.mode === 'own' ? h('button', {
          class: 'btn sm ghost', 'data-testid': 'devset-reset-' + x.device_id,
          onclick: async () => {
            try { await ctx.api('/api/v1/admin/devices/' + encodeURIComponent(x.device_id) + '/settings', { method: 'PUT', body: { mode: 'default' } }); await reload(); }
            catch (e) { msg.textContent = e.message; }
          },
        }, '改回跟随默认') : null] : ''));
  });

  root.append(ui.page('自动切换设置', '池默认值 + 每台设备单独设置。设备下次续租（约 10 分钟内）会拿到新设置'), msg, poolBox,
    h('h3', { class: 'sec' }, '各设备', h('small', {}, '「跟随默认」的设备会随池默认值变')),
    live.length
      ? h('table', { 'data-testid': 'devset-table' },
        h('thead', {}, h('tr', {}, ...['设备', '负责人', '下发的设置', '设备自己报的', '下发状态', '操作'].map((t) => h('th', {}, t)))),
        h('tbody', {}, rows))
      : ui.empty('还没有设备', '没有设备可设置。先到「服务器」页添加服务器，或让成员运行 sk pool join。', null, 'devset-empty'),
    ui.banner('blue', '说明：「阈值 %」按已用占上限的百分比切换；「固定用量线」按已用点数切换，两者都开时先到哪个按哪个。「手动切换门禁」开着时，设备上手动切号要先确认。'));
}
