import test from 'node:test';
import assert from 'node:assert/strict';
import { beijingToday, dailyUpToToday, hasUsage, alertTargetText, usageCaption, overageText, tourLinkText, dailyEmptyText } from './overview.js';

test('北京时间的今天：UTC 16:30 已经是第二天', () => {
  assert.equal(beijingToday(Date.UTC(2026, 11, 21, 16, 30)), '2026-12-22');
  assert.equal(beijingToday(Date.UTC(2026, 11, 21, 15, 30)), '2026-12-21');
});

test('今天以后的日子不画点', () => {
  const d = [{ day: '2026-12-21', credit: 1 }, { day: '2026-12-22', credit: 2 }, { day: '2026-12-23', credit: 0 }];
  assert.deepEqual(dailyUpToToday(d, '2026-12-22').map((x) => x.day), ['2026-12-21', '2026-12-22']);
  assert.deepEqual(dailyUpToToday(null, '2026-12-22'), []);
});

test('数据全是 0 算没有用量', () => {
  assert.equal(hasUsage([{ day: 'a', credit: 0 }]), false);
  assert.equal(hasUsage([]), false);
  assert.equal(hasUsage([{ day: 'a', credit: 0 }, { day: 'b', credit: 0.5 }]), true);
});

test('告警对象：有名字用名字，已删除的带后 4 位，不露编号全文', () => {
  assert.equal(alertTargetText({ type: 'account_stopped', target: 'acc_abcd1234', target_kind: 'account', target_name: '小李' }, 'zh'), '小李');
  assert.equal(alertTargetText({ type: 'account_stopped', target: 'acc_abcd1234', target_kind: 'account', target_name: null }, 'zh'), '已删除的号（…1234）');
  assert.equal(alertTargetText({ type: 'device_offline', target: 'dev_zz9876', target_kind: 'device', target_name: null }, 'zh'), '已删除的设备（…9876）');
  assert.equal(alertTargetText({ type: 'device_offline', target: 'dev_zz9876', target_kind: 'device', target_name: null }, 'en'), 'Deleted device （…9876）');
  assert.equal(alertTargetText({ type: 'pool_low', target: '' }, 'zh'), '全池');
});

test('池级告警对象写全池（含对象是 pool 的月底预测）', () => {
  assert.equal(alertTargetText({ type: 'quota_forecast', target: 'pool' }, 'zh'), '全池');
  assert.equal(alertTargetText({ type: 'quota_forecast', target: 'pool' }, 'en'), 'Whole pool');
});

test('已移出的号显示账号名加已移出', () => {
  const a = { type: 'token_invalid', target: 'acc_1', target_kind: 'account', target_name: 'kiro-09', target_removed: true };
  assert.equal(alertTargetText(a, 'zh'), 'kiro-09（已移出）');
  assert.equal(alertTargetText(a, 'en'), 'kiro-09 (removed)');
  assert.equal(alertTargetText({ ...a, target_removed: undefined }, 'zh'), 'kiro-09');
});

test('全池用量两个口径并排：号上读到的在大字，设备上报在小字', () => {
  const f = (n) => String(n);
  const c = usageCaption('snapshot', 0, f, 'zh');
  assert.equal(c.sub, '设备上报 0');
  assert.ok(c.note.includes('号上读到'));
  assert.equal(usageCaption('snapshot', 3, f, 'en').sub, 'Device-reported 3');
  assert.ok(usageCaption('reported', 3, f, 'zh').note.includes('设备上报'));
});

test('超额写明是哪个号', () => {
  const f = (n) => String(n);
  assert.equal(overageText([{ alias: 'kiro-02', overage: 5110 }], f, 'zh'), 'kiro-02 超额 +5110');
  assert.equal(overageText([{ alias: 'a', overage: 1 }, { alias: null, overage: 2 }], f, 'en'), 'a over by +1, An account over by +2');
  assert.equal(overageText([], f, 'zh'), '');
});

test('引导链接：中文不变，英文写清去哪', () => {
  assert.equal(tourLinkText('accounts', 'zh'), '去看看');
  assert.equal(tourLinkText('accounts', 'en'), 'Open Accounts');
  assert.equal(tourLinkText('device-settings', 'en'), 'Open Auto-switch');
});

test('每日曲线空状态：有起点日写从哪天开始记录，没有才写还没有用量', () => {
  assert.equal(dailyEmptyText('2026-12-22', 'zh'), '从 12-22 开始记录每日用量；此前的用量已计入上面的本月累计');
  assert.ok(dailyEmptyText('2026-12-22', 'en').includes('recorded from 12-22'));
  assert.equal(dailyEmptyText(null, 'zh'), '本月还没有用量');
  assert.equal(dailyEmptyText('坏的', 'en'), 'No usage this month yet');
});
