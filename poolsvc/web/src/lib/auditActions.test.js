import test from 'node:test';
import assert from 'node:assert/strict';
import { ACTION_ZH, actionText, actionTip } from './auditActions.js';

test('配了的显示中文，原名放提示', () => {
  assert.equal(actionText('account_read_quota', 'zh'), '读额度');
  assert.equal(actionText('account_remove', 'zh'), '移出号池');
  assert.equal(actionTip('account_remove', 'zh'), 'account_remove');
});

test('没配的显示原名，不报错，也没有提示', () => {
  assert.equal(actionText('brand_new_action', 'zh'), 'brand_new_action');
  assert.equal(actionTip('brand_new_action', 'zh'), '');
  assert.equal(actionText('', 'zh'), '');
  assert.equal(actionText(undefined, 'zh'), undefined);
});

test('英文界面显示原名', () => {
  assert.equal(actionText('account_remove', 'en'), 'account_remove');
  assert.equal(actionTip('account_remove', 'en'), '');
});

test('中文说明不为空、不重复', () => {
  const v = Object.values(ACTION_ZH);
  assert.ok(v.every((x) => x.length > 0));
  assert.equal(new Set(v).size, v.length);
});
