import test from 'node:test';
import assert from 'node:assert/strict';
import { beijingToday, dailyUpToToday, hasUsage, alertTargetText } from './overview.js';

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
  assert.equal(alertTargetText({ type: 'pool_low', target: '' }, 'zh'), '池');
});
