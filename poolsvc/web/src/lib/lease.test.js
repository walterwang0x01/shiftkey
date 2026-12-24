import test from 'node:test';
import assert from 'node:assert/strict';
import { leaseEndText, neverConnected, neverConnectedText } from './lease.js';

test('每种状态都有中英文', () => {
  const states = ['none', 'active', 'released', 'switched', 'revoked', 'account_removed', 'install_failed', 'expired', 'unknown'];
  for (const state of states) {
    assert.ok(leaseEndText({ state }, 'zh').length > 0);
    assert.ok(leaseEndText({ state }, 'en').length > 0);
  }
  assert.equal(leaseEndText({ state: 'active' }, 'zh'), '还在借');
  assert.equal(leaseEndText({ state: 'expired' }, 'zh'), '过期');
  assert.equal(leaseEndText({ state: 'revoked' }, 'zh'), '被吊销收回');
});

test('没有数据或不认识的状态写不知道，不猜', () => {
  assert.equal(leaseEndText(undefined, 'zh'), '不知道');
  assert.equal(leaseEndText(null, 'zh'), '不知道');
  assert.equal(leaseEndText({ state: 'whatever' }, 'zh'), '不知道');
  assert.equal(leaseEndText({}, 'en'), 'Unknown');
});

test('从没接上：只有没吊销且明确没接上过的设备', () => {
  assert.equal(neverConnected({ revoked: false, ever_connected: false }), true);
  assert.equal(neverConnected({ revoked: false, ever_connected: true }), false);
  assert.equal(neverConnected({ revoked: true, ever_connected: false }), false);
  assert.equal(neverConnected({ revoked: false }), false);       // 老接口没这个字段：不乱标
  assert.equal(neverConnectedText('zh'), '从没接上');
});
