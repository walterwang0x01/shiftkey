import test from 'node:test';
import assert from 'node:assert/strict';
import { LOGIN_ACTIVE, isActive, statusText, statusSub, statusColor, leftSecs, whyText, targetOptions, accountOptions, pollDelay } from './deviceLogin.js';

test('isActive', () => {
  assert.deepEqual(LOGIN_ACTIVE, ['queued', 'waiting', 'authorized']);
  assert.equal(isActive('waiting'), true);
  assert.equal(isActive('success'), false);
});

test('statusText and statusSub', () => {
  assert.equal(statusText('authorized', 'zh'), '等待授权');
  assert.equal(statusText('cancelled', 'zh'), '已取消');
  assert.equal(statusText('denied', 'en'), 'Declined');
  assert.equal(statusSub('authorized', 'zh'), '已授权，正在本机核对');
  assert.equal(statusSub('waiting', 'zh'), '');
});

test('statusColor', () => {
  assert.equal(statusColor('success'), 'success');
  assert.equal(statusColor('queued'), 'processing');
  assert.equal(statusColor('failed'), 'error');
  assert.equal(statusColor('expired'), 'warning');
});

test('leftSecs', () => {
  const now = Date.parse('2024-01-01T00:00:00Z');
  assert.equal(leftSecs({ deadline: '2024-01-01T00:01:00Z' }, now), 60);
  assert.equal(leftSecs({ deadline: '2023-12-31T23:59:00Z' }, now), 0);
  assert.equal(leftSecs({ deadline: null }, now), null);
});

test('targetOptions disables with reason', () => {
  const o = targetOptions([{ device_id: 'd1', name: 'box', ready: true }, { device_id: 'd2', name: 'mac', ready: false, why: 'old_client' }], 'zh');
  assert.equal(o[0].disabled, false);
  assert.equal(o[1].disabled, true);
  assert.match(o[1].label, /sk watch/);
  assert.equal(whyText('nope', 'zh'), '');
});

test('accountOptions', () => {
  const accts = [{ account_id: 'a', alias: 'A', token_mode_effective: 'device' }, { account_id: 'b', alias: 'B', token_mode_effective: 'central' },
    { account_id: 'c', alias: 'C', token_mode_effective: 'device', removed: true }];
  const o = accountOptions(accts, 'central', 'zh');
  assert.deepEqual(o.map((x) => x.value), ['', 'a']);
  assert.equal(o[0].disabled, true);
  assert.equal(accountOptions(accts, 'device', 'zh')[0].disabled, false);
});

test('pollDelay', () => {
  assert.equal(pollDelay('waiting'), 2000);
  assert.equal(pollDelay('failed'), null);
});
