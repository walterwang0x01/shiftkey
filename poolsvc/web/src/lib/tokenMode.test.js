import test from 'node:test';
import assert from 'node:assert/strict';
import { MODE_CHOICES, modeText, modeTagColor, riskText, followCount, globalChangeText } from './tokenMode.js';

test('MODE_CHOICES', () => assert.deepEqual(MODE_CHOICES, ['follow', 'central', 'device']));

test('modeText', () => {
  assert.equal(modeText(null, 'device', 'zh'), '设备令牌（跟随全局）');
  assert.equal(modeText('central', 'central', 'zh'), '集中刷新');
  assert.equal(modeText('device', 'device', 'en'), 'Device token');
});

test('modeTagColor', () => {
  assert.equal(modeTagColor('device'), 'purple');
  assert.equal(modeTagColor('central'), 'default');
});

test('riskText mentions the long-lived token', () => {
  assert.match(riskText('zh'), /长期令牌/);
  assert.match(riskText('en'), /long-lived/);
});

test('followCount skips removed and overridden accounts', () => {
  assert.equal(followCount([{ token_mode: null }, { token_mode: 'central' }, { token_mode: null, removed: true }]), 1);
  assert.equal(followCount(undefined), 0);
});

test('globalChangeText only for central to device', () => {
  assert.match(globalChangeText('central', 'device', 3, 'zh'), /将有 3 个/);
  assert.equal(globalChangeText('device', 'central', 3, 'zh'), '');
  assert.equal(globalChangeText('device', 'device', 3, 'zh'), '');
});
