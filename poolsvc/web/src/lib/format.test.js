import test from 'node:test';
import assert from 'node:assert/strict';
import { fmt, pctOf, regionName, ago, alertMeta, noReading } from './format.js';

test('fmt 加千分位，空值写横线', () => {
  assert.equal(fmt(12345), '12,345');
  assert.equal(fmt(null), '—');
});

test('pctOf 上限为 0 时是 0，不是 NaN', () => {
  assert.equal(pctOf({ used: 5, limit: 0 }), 0);
  assert.equal(pctOf({ used: 1, limit: 3 }), 33.3);
});

test('regionName 空区域写「区域未读到」', () => {
  assert.equal(regionName('', 'zh'), '区域未读到');
  assert.equal(regionName('us-east-1', 'en'), 'us-east-1（US）');
  assert.equal(regionName('ap-x-1', 'zh'), 'ap-x-1');
});

test('ago 按分钟、小时、天', () => {
  const now = Date.parse('2026-12-20T12:00:00Z');
  assert.equal(ago('2026-12-20T11:30:00Z', 'zh', '—', now), '30 分钟前');
  assert.equal(ago('2026-12-20T08:00:00Z', 'en', '—', now), '4 h ago');
  assert.equal(ago(null, 'zh', '从未', now), '从未');
});

test('未知告警类型也能显示', () => {
  assert.equal(alertMeta('x_new')[0], 'x_new');
});

test('标签规则和服务端一致', async () => {
  const { labelsValid } = await import('./format.js');
  assert.equal(labelsValid(['main', 'us_east-1']), true);
  assert.equal(labelsValid(['主力']), false);
  assert.equal(labelsValid(['a'.repeat(33)]), false);
  assert.equal(labelsValid(Array.from({ length: 21 }, (_, i) => 'l' + i)), false);
});

test('noReading：一个读数都没有才算还没读到', () => {
  assert.equal(noReading({ slots: [] }), true);
  assert.equal(noReading({ slots: [{ region: 'us-east-1', reading_at: null }] }), true);
  assert.equal(noReading({ slots: [{ region: 'us-east-1', reading_at: '2026-12-21T10:00:00Z' }] }), false);
  assert.equal(noReading(undefined), true);
});
