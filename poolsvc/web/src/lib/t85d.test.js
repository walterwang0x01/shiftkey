import test from 'node:test';
import assert from 'node:assert/strict';
import { deviceUsers, summarize, summaryType } from './accounts.js';
import { personLabel } from './devices.js';
import { clearConsequence } from './sensitive.js';
import { setFocus, takeFocus } from './focus.js';

const slot = (region, used, users = [], extra = {}) => ({ region, used, limit: 10000, overage: Math.max(0, used - 10000), reading_at: 'x', lendable: used < 10000, block_reason: used >= 10000 ? 'stop_line' : null, users, ...extra });
const acct = (alias, slots, extra = {}) => ({ alias, status: 'available', removed: false, device_count: 0, slots, ...extra });

test('设备列写「设备名（人名）」，同一台设备只写一次，一个人两台设备分开写', () => {
  const a = acct('k', [slot('us', 1, [{ person_id: 'p1', person_name: '尚凯阔', devices: ['mac-1'] }]), slot('eu', 1, [{ person_id: 'p1', person_name: '尚凯阔', devices: ['mac-1', 'mac-2'] }])], { device_count: 2 });
  assert.deepEqual(deviceUsers(a, 'zh'), { text: '2 台：mac-1（尚凯阔）、mac-2（尚凯阔）', tip: 'mac-1、mac-2' });
  assert.equal(deviceUsers(a, 'en').text, '2 in use: mac-1 (尚凯阔), mac-2 (尚凯阔)');
  const two = acct('k', [slot('us', 1, [{ person_id: 'p1', person_name: '尚凯阔', devices: ['depoly01'] }, { person_id: 'p2', person_name: '王蕴', devices: [] }])], { device_count: 2 });
  assert.equal(deviceUsers(two, 'zh').text, '2 台：depoly01（尚凯阔）、王蕴');
});

test('设备列：没人在用是空，有数但没名字不报错', () => {
  assert.deepEqual(deviceUsers(acct('k', [slot('us', 1)]), 'zh'), { text: '', tip: '' });
  assert.equal(deviceUsers(acct('k', [slot('us', 1)], { device_count: 1 }), 'zh').text, '1 台在用');
});

test('顶部摘要：正常是蓝，超额或到线才变黄', () => {
  assert.equal(summaryType(summarize([acct('a', [slot('us', 100)])])), 'info');
  assert.equal(summaryType(summarize([acct('a', [slot('us', 10000)])])), 'warning');
  assert.equal(summaryType(summarize([acct('a', [slot('us', 10000), slot('eu', 0)])])), 'warning');
  assert.equal(summaryType(summarize([acct('a', [slot('us', 12000, [], { block_reason: null })])])), 'warning');
});

test('英文版人名和账号类型分开翻译', () => {
  assert.equal(personLabel('管理员（本地账号）', 'en'), 'Admin (local account)');
  assert.equal(personLabel('管理员（本地账号）', 'zh'), '管理员（本地账号）');
  assert.equal(personLabel('尚凯阔', 'en'), '尚凯阔');
  assert.equal(personLabel('张三（本地账号）', 'en'), '张三 (local account)');
});

test('清除确认写明后果', () => {
  assert.match(clearConsequence('feishu_app_secret', 'zh'), /所有人都不能用飞书登录/);
  assert.match(clearConsequence('feishu_app_secret', 'en'), /nobody can sign in with Feishu/);
  assert.match(clearConsequence('unknown_key', 'zh'), /启动配置/);
});

test('跳转定位只取一次', () => {
  setFocus('kiro-02');
  assert.equal(takeFocus(), 'kiro-02');
  assert.equal(takeFocus(), '');
});
