import test from 'node:test';
import assert from 'node:assert/strict';
import { accountStoppedText, deviceRuleText } from './alertRules.js';

const cfg = { pool_stop_at: 10000, pool_switch_at: 9500 };

test('停借线文字带池上限、套餐上限取小、95% 兜底，不再写死 10000 一个数', () => {
  const z = accountStoppedText(cfg, { auto_switch: true, threshold: 90, amount: null }, true, 'zh');
  assert.ok(z.includes('取小') && z.includes('套餐上限') && z.includes('min(9500, 停借线 × 95%)'));
  assert.ok(z.includes('阈值 90%') && z.includes('没设固定线'));
  assert.ok(accountStoppedText({ pool_stop_at: 8000, pool_switch_at: 7000 }, null, false, 'zh').includes('8000'));
});

test('池默认设了固定线：显示固定线，不显示阈值', () => {
  const z = deviceRuleText({ auto_switch: true, threshold: 99, amount: 9000 }, true, 'zh');
  assert.ok(z.includes('固定线 9000') && !z.includes('阈值'));
  assert.ok(deviceRuleText({ auto_switch: false, threshold: 95, amount: null }, false, 'zh').includes('还没设过'));
});

test('英文版也带真实规则', () => {
  const e = accountStoppedText(cfg, { auto_switch: true, threshold: 95, amount: 9000 }, true, 'en');
  assert.ok(e.includes('plan limit') && e.includes('fixed line 9000') && e.includes('min(9500'));
  assert.equal(deviceRuleText(null, false, 'en'), 'pool default not loaded');
});

test('号到线停借：借出线是换号线，硬上限另写；中英文都断言原文', () => {
  const c = { pool_stop_at: 2000, pool_switch_at: 1900 };
  const z = accountStoppedText(c, null, false, 'zh');
  assert.ok(z.startsWith('某个号在某个区域的已用量达到借出线：min(1900, 停借线 × 95%)；达到后不再借出、续租会换号。'), z);
  assert.ok(z.includes('硬上限仍是套餐上限和池停借线 2000 取小（打开「允许超额」的号只看 2000）。'), z);
  const e = accountStoppedText(c, null, false, 'en');
  assert.ok(e.startsWith('An account in a region reached the lending line: min(1900, stop line x 95%); it is no longer lent and renewals switch it.'), e);
  assert.ok(e.includes('The hard cap remains the smaller of the plan limit and pool stop line 2000 (accounts with "allow overage" use only 2000).'), e);
});
