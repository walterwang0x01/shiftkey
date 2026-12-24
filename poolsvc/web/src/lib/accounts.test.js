import test from 'node:test';
import assert from 'node:assert/strict';
import { stOf, sortAccounts, summarize, stopReason, overPct, reloginReadingText } from './accounts.js';

const slot = (region, used, extra = {}) => ({ region, used, limit: 10000, overage: Math.max(0, used - 10000), reading_at: 'x', lendable: used < 10000, block_reason: used >= 10000 ? 'stop_line' : null, why_text: used >= 10000 ? '已用到停借线' : '', ...extra });
const acct = (alias, slots, extra = {}) => ({ alias, status: 'available', removed: false, device_count: 0, slots, ...extra });

const kiro02 = acct('kiro-02', [slot('us-east-1', 15110.85), slot('eu-central-1', 10000)]);
const loop02 = acct('loopool-02', [slot('eu-central-1', 0)], { device_count: 1 });
const loop05 = acct('loopool-05', [slot('eu-central-1', 0)]);
const kiro01 = acct('kiro-01', [slot('us-east-1', 4000), slot('eu-central-1', 9000)]);

test('两个区都到停借线是停借，只停一个区是部分停借', () => {
  assert.equal(stOf(kiro02), 'stopped');
  assert.equal(stOf(acct('x', [slot('us-east-1', 10000), slot('eu-central-1', 0)])), 'partial');
  assert.equal(stOf(kiro01), 'available');
});

test('默认排序：在借、可借、停借；同组按名字', () => {
  const out = sortAccounts([kiro02, loop05, kiro01, loop02]).map((a) => a.alias);
  assert.deepEqual(out, ['loopool-02', 'kiro-01', 'loopool-05', 'kiro-02']);
});

test('排序不改原数组', () => {
  const src = [kiro02, loop02];
  sortAccounts(src);
  assert.equal(src[0], kiro02);
});

test('摘要：可借、停借、在借设备数，超额点名真实百分比', () => {
  const m = summarize([kiro02, loop02, loop05, kiro01]);
  assert.equal(m.lendable, 3);
  assert.equal(m.stopped, 1);
  assert.equal(m.devices, 1);
  assert.deepEqual(m.over, [{ alias: 'kiro-02', region: 'us-east-1', pct: 151, overage: 5110.85 }]);
});

test('摘要不算已移出的号', () => {
  const m = summarize([acct('gone', [slot('us-east-1', 0)], { removed: true, device_count: 2 })]);
  assert.deepEqual([m.lendable, m.stopped, m.devices], [0, 0, 0]);
});

test('超额百分比和停借原因', () => {
  assert.equal(overPct({ limit: 10000, overage: 5110 }), 51);
  assert.equal(overPct({ limit: 0, overage: 5 }), 0);
  assert.deepEqual(stopReason(kiro02, (r) => r), ['两个区都到停借线', 'Both regions at the stop line']);
  assert.equal(stopReason(kiro01, (r) => r), null);
});

test('需重新登录的号：读数写过期和最后读数时间，中英文都有；别的读数不走这句', () => {
  assert.deepEqual(reloginReadingText({ reading_state: 'relogin_stale', reading_at: '2026-05-01T08:00:00Z' }),
    ['读数过期，最后读数 2026-05-01T08:00:00Z，需重新登录', 'Reading stale; last read 2026-05-01T08:00:00Z; re-login required']);
  assert.deepEqual(reloginReadingText({ reading_state: 'relogin_stale', reading_at: null }),
    ['读数过期，最后读数 --，需重新登录', 'Reading stale; last read --; re-login required']);
  assert.equal(reloginReadingText({ reading_state: 'stale', reading_at: 'x' }), null);
  assert.equal(reloginReadingText({ reading_state: 'ok', reading_at: 'x' }), null);
});

test('没有设备区域配置的号：页面补英文，其他原因原样', () => {
  const a = acct('k', [slot('eu-central-1', 0, { lendable: false, block_reason: 'no_region', why_text: '这个号在设备所在区域没有 Kiro 配置' })]);
  assert.deepEqual(stopReason(a, (r) => r), ['这个号在设备所在区域没有 Kiro 配置', 'No Kiro configuration in the device region']);
  const b = acct('k', [slot('eu-central-1', 0, { lendable: false, block_reason: 'token_refreshing', why_text: '令牌刷新中，稍后可借' })]);
  assert.deepEqual(stopReason(b, (r) => r), ['令牌刷新中，稍后可借', '令牌刷新中，稍后可借']);
});
