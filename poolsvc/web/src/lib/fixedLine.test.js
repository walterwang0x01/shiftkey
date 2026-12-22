import test from 'node:test';
import assert from 'node:assert/strict';
import { unreachableAccounts, fixedLineWarning } from './fixedLine.js';

const accounts = [
  { alias: 'loopool-02', slots: [{ limit: 1000 }] },
  { alias: 'big-01', slots: [{ limit: 10000 }, { limit: 10000 }] },
  { alias: 'gone', removed: true, slots: [{ limit: 1000 }] },
  { alias: 'unknown', slots: [{ limit: 0 }] },
];

test('固定线大于号的总额：列出到不了的号；已移出、上限未知的不算', () => {
  assert.deepEqual(unreachableAccounts(10000, accounts), [{ alias: 'loopool-02', limit: 1000 }]);
  assert.deepEqual(unreachableAccounts(1000, accounts), []);
  assert.equal(unreachableAccounts(10001, accounts).length, 2);
});

test('没设固定线或没读到号：没有提示', () => {
  assert.deepEqual(unreachableAccounts(null, accounts), []);
  assert.deepEqual(unreachableAccounts(10000, undefined), []);
  assert.equal(fixedLineWarning(null, accounts, 'zh'), null);
});

test('提示写明号名和总额，并建议改用百分比', () => {
  const w = fixedLineWarning(10000, accounts, 'zh');
  assert.ok(w.text.includes('loopool-02') && w.text.includes('1,000') && w.text.includes('百分比'));
  assert.ok(!w.text.includes('big-01'));
  assert.ok(fixedLineWarning(10000, accounts, 'en').text.includes('percentage'));
});
