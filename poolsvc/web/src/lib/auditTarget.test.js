import test from 'node:test';
import assert from 'node:assert/strict';
import { targetText } from './auditTarget.js';

test('有名字显示名字，编号放提示', () => {
  assert.deepEqual(targetText({ action: 'device_revoke', target: 'd_803c', target_name: 'MacBook' }, 'zh'), { text: 'MacBook', tip: 'd_803c' });
});

test('没有名字显示原编号，没有提示', () => {
  assert.deepEqual(targetText({ action: 'config_update', target: 'pool_stop_at', target_name: null }, 'en'), { text: 'pool_stop_at', tip: '' });
});

test('读额度对象为空，写明全部账号', () => {
  assert.equal(targetText({ action: 'account_read_quota', target: '' }, 'zh').text, '全部账号');
  assert.equal(targetText({ action: 'account_read_quota', target: '' }, 'en').text, 'All accounts');
});

test('其他空对象写明无具体对象', () => {
  assert.equal(targetText({ action: 'something_new', target: '' }, 'zh').text, '无具体对象');
});
