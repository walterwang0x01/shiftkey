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
