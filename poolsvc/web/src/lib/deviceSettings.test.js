import test from 'node:test';
import assert from 'node:assert/strict';
import { mismatchKeys, mismatchNames, confirmedAt } from './deviceSettings.js';

const sent = { auto_switch: true, threshold: 99, amount: null, manual_gate: false };

test('一致：没有不一致项；固定线空和 null 算一样', () => {
  assert.deepEqual(mismatchKeys(sent, { ...sent }), []);
  assert.deepEqual(mismatchKeys(sent, { ...sent, amount: undefined }), []);
});

test('固定线不同：只标固定线', () => {
  assert.deepEqual(mismatchKeys(sent, { ...sent, amount: 10000 }), ['amount']);
});

test('多项不同：按固定顺序列出', () => {
  assert.deepEqual(mismatchKeys(sent, { auto_switch: false, threshold: 90, amount: 5, manual_gate: true }), ['auto_switch', 'threshold', 'amount', 'manual_gate']);
});

test('任何一边没有：没法比，不标黄', () => {
  assert.deepEqual(mismatchKeys(null, sent), []);
  assert.deepEqual(mismatchKeys(sent, null), []);
});

test('不一致项的文字：中英文', () => {
  assert.equal(mismatchNames(['amount', 'threshold'], 'zh'), '固定线、阈值');
  assert.equal(mismatchNames(['amount', 'threshold'], 'en'), 'Fixed line, Threshold');
});

test('设备上次确认时间取 reported_at；没有就是 null', () => {
  assert.equal(confirmedAt({ reported_at: '2026-12-22T08:00:00Z' }), '2026-12-22T08:00:00Z');
  assert.equal(confirmedAt({ reported_at: null }), null);
  assert.equal(confirmedAt(null), null);
});
