// 设备自动切换设置的共用部件：设置摘要、四项表单、右侧抽屉。人员页、服务器页、设置页都用它。
// 四项和单机版 sk settings 一一对应；设备下次续租（约 10 分钟内）拿到并写进本机。
import { h, api } from '/web/app.js';
import { chip, drawer, banner, toggle, fmt } from '/web/ui.js';

// s = {auto_switch, threshold, amount, manual_gate}；own=false 时标「跟随默认」
export function summary(s, own) {
  return [chip('自动切换' + (s.auto_switch ? '开' : '关'), s.auto_switch ? 'green' : ''),
    chip('阈值 ' + s.threshold + '%'),
    s.amount ? chip('固定线 ' + fmt(s.amount)) : null,
    s.manual_gate ? chip('手动切换要确认', 'amber') : null,
    own ? null : h('span', { class: 'sm mut' }, '（跟随默认）')];
}

// 四项表单。value() 返回接口要的对象。
export function fields(c) {
  const auto = toggle(c.auto_switch, 'dev-settings-auto');
  const gate = toggle(c.manual_gate, 'dev-settings-gate');
  const threshold = h('input', { type: 'number', min: 10, max: 99, value: c.threshold, 'data-testid': 'dev-settings-threshold' });
  const amount = h('input', { type: 'number', min: 1, max: 1000000, value: c.amount || '', placeholder: '例如 9000', 'data-testid': 'dev-settings-amount' });
  const el = h('div', {},
    h('label', { class: 'f' }, h('span', {}, '自动切换'), h('span', { class: 'switch' }, auto,
      h('span', { class: 'hint' }, '开：到线自动换号。关：到 100% 也不会自己换'))),
    h('label', { class: 'f' }, h('span', {}, '阈值（已用百分比，10 到 99）'), threshold),
    h('label', { class: 'f' }, h('span', {}, '固定用量线（已用点数，1 到 1,000,000；留空 = 不用）'), amount,
      h('div', { class: 'hint' }, '例如 9000：已用到 9000 就切，不看百分比')),
    h('label', { class: 'f' }, h('span', {}, '手动切换门禁'), h('span', { class: 'switch' }, gate,
      h('span', { class: 'hint' }, '开：在设备上手动切号要先确认'))));
  const value = () => ({ auto_switch: auto.value(), threshold: Number(threshold.value),
    amount: amount.value === '' ? null : Number(amount.value), manual_gate: gate.value() });
  return { el, value };
}

// 抽屉：dev 要有 device_id、name、os、settings{mode,...}；afterSave 保存成功后调用
export async function openDrawer(ctx, dev, afterSave) {
  const all = await api('/api/v1/admin/device-settings');
  const cur = dev.settings || { mode: 'default', ...all.pool_default };
  const eff = { auto_switch: cur.auto_switch, threshold: cur.threshold, amount: cur.amount, manual_gate: cur.manual_gate };
  const msg = h('p', { class: 'error', 'data-testid': 'dev-settings-message' });
  const form = fields(eff);
  const mode = h('select', { 'data-testid': 'dev-settings-mode' },
    h('option', { value: 'default', selected: cur.mode !== 'own' }, '跟随池默认值'),
    h('option', { value: 'own', selected: cur.mode === 'own' }, '这台设备单独设置'));
  const d = drawer('设备设置 · ' + dev.name, dev.os + (dev.reported_line ? ' · ' + dev.reported_line : ''),
    banner('blue', '保存后，这台设备下次续租（约 10 分钟内）会拿到新设置。'),
    h('label', { class: 'f' }, h('span', {}, '用哪份设置'), mode), form.el,
    ctx.isAdmin ? h('div', { class: 'row' },
      h('button', {
        class: 'btn pri', 'data-testid': 'dev-settings-save',
        onclick: async () => {
          try {
            const body = mode.value === 'own' ? { mode: 'own', ...form.value() } : { mode: 'default' };
            await api('/api/v1/admin/devices/' + encodeURIComponent(dev.device_id) + '/settings', { method: 'PUT', body });
            d.close();
            if (afterSave) afterSave();
          } catch (e) { msg.textContent = e.message; }
        },
      }, '保存'),
      h('button', { class: 'btn', 'data-testid': 'dev-settings-cancel', onclick: () => d.close() }, '取消'))
      : h('p', { class: 'hint' }, '只有管理员能改设置。'),
    msg,
    h('p', { class: 'hint' }, '会写一条审计记录：谁、哪台设备、改前改后。'),
    cur.reported ? h('p', { class: 'hint' }, '设备自己报的现在是：', summary(cur.reported, true)) : null);
  return d;
}
