import test from 'node:test';
import assert from 'node:assert/strict';
import { capacityHead, noReport, reportWords } from './reportLayout.js';

const fmt = (n) => String(n);
const F = (o) => ({ quota_total: 1000, used_so_far: 400, remaining_quota: 600.4, will_run_out: false, exhaust_date: null, ...o });
const head = (o) => capacityHead({ month: '2026-12', current: true, used: 400, forecast: F(), fmt, lang: 'zh', ...o });

test('顶部：不够用，整块标黄，写哪天用完', () => {
  const h = head({ forecast: F({ will_run_out: true, exhaust_date: '2026-12-27' }) });
  assert.equal(h.kind, 'short');
  assert.equal(h.tone, 'warn');
  assert.equal(h.quota, 1000);
  assert.equal(h.line, '还能借 600，按现在速度约 12-27 用完');
  assert.equal(head({ lang: 'en', forecast: F({ will_run_out: true, exhaust_date: '2026-12-27' }) }).line, 'Can still lend 600. At this pace it runs out around 12-27');
});

test('顶部：够用，不标黄', () => {
  const h = head();
  assert.equal(h.kind, 'enough');
  assert.equal(h.tone, 'ok');
  assert.equal(h.line, '还能借 600，够用到月底');
  assert.equal(head({ lang: 'en' }).line, 'Can still lend 600. Enough until month end');
});

test('顶部：总额度未知或本月没用量，不下结论也不标黄', () => {
  const a = head({ forecast: F({ quota_total: null }) });
  assert.equal(a.kind, 'unknown');
  assert.equal(a.tone, 'default');
  assert.equal(a.quota, null);
  assert.match(a.line, /总额度未知/);
  const b = head({ used: 0, forecast: F({ used_so_far: 0 }) });
  assert.equal(b.kind, 'unknown');
  assert.match(b.line, /还没有用量/);
});

test('顶部：非本月只写那个月的总量，不预测', () => {
  const h = head({ current: false, month: '2026-11', forecast: null });
  assert.equal(h.kind, 'past');
  assert.equal(h.tone, 'default');
  assert.equal(h.quota, null);
  assert.equal(h.line, '');
  assert.equal(h.title, '2026-11 全月用量');
  assert.equal(head({ current: false, month: '2026-11', forecast: null, lang: 'en' }).title, 'Usage in 2026-11');
});

test('顶部：本月预测还没加载好时只写已用', () => {
  const h = head({ forecast: undefined });
  assert.equal(h.kind, 'loading');
  assert.equal(h.line, '');
  assert.equal(h.title, '本月已用');
});

test('谁用了多少：设备上报为 0，或三张表都空，才算没上报', () => {
  assert.equal(noReport({ pool_usage_reported: 0, per_person: [{}], per_account: [{}], per_device: [{}] }), true);
  assert.equal(noReport({ pool_usage_reported: 5, per_person: [], per_account: [], per_device: [] }), true);
  assert.equal(noReport({ pool_usage_reported: 5, per_person: [], per_account: [{}], per_device: [] }), false);
  assert.equal(noReport({ pool_usage_reported: 5, per_person: [{}], per_account: [], per_device: [] }), false);
  assert.equal(noReport({ pool_usage_reported: 5, per_person: [], per_account: [], per_device: [{}] }), false);
  assert.equal(noReport({ pool_usage_reported: 5, per_person: [{}], per_account: [{}] }), false);   // 接口没给 per_device 也不算没上报
});

test('改名：中英文都改，旧名字不再出现', () => {
  const zh = reportWords('zh');
  const en = reportWords('en');
  assert.equal(zh.gap, '没人认领的用量');
  assert.equal(zh.idle, '没人用的号');
  assert.equal(zh.stops, '停借（号·区）次数');
  assert.equal(en.gap, 'Unclaimed usage');
  assert.equal(en.idle, 'Idle accounts');
  assert.equal(en.stops, 'Stops (account · region)');
  assert.equal(zh.noReport, '机器还没上报，暂时看不出谁用的');
  for (const w of [zh, en]) for (const v of Object.values(w)) assert.doesNotMatch(v, /差额|闲置|停借次数|Reconciliation|Stop events|Gap\b/);
  assert.match(zh.gapHint, /没有设备报过/);
});
