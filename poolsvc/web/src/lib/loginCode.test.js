import test from 'node:test';
import assert from 'node:assert/strict';
import { groupCode, remainingSecs, remainText, addressHint, failKind } from './loginCode.js';

test('groupCode keeps dashed groups and splits plain codes by 4', () => {
  assert.deepEqual(groupCode('XRLG-PKJC'), ['XRLG', 'PKJC']);
  assert.deepEqual(groupCode('ABCDEFGHIJ'), ['ABCD', 'EFGH', 'IJ']);
  assert.deepEqual(groupCode(''), []);
  assert.deepEqual(groupCode(null), []);
});

test('remainingSecs never goes below 0', () => {
  assert.equal(remainingSecs(10_000, 4_500), 6);
  assert.equal(remainingSecs(10_000, 20_000), 0);
});

test('remainText rounds minutes up and switches to seconds in the last minute', () => {
  assert.equal(remainText(600, 'zh'), '还剩 10 分钟有效');
  assert.equal(remainText(61, 'en'), '2 min left');
  assert.equal(remainText(45, 'zh'), '还剩 45 秒有效');
  assert.equal(remainText(0, 'zh'), '已过期');
  assert.equal(remainText(0, 'en'), 'Expired');
});

test('addressHint: format, not-pool, ok', () => {
  const pool = [{ start_url: 'https://corp.awsapps.com/start' }];
  assert.equal(addressHint('', pool), null);
  assert.equal(addressHint('http://corp.awsapps.com/start', pool), 'format');
  assert.equal(addressHint('https://example.com/login', pool), 'format');
  assert.equal(addressHint('https://other.awsapps.com/start', pool), 'not-pool');
  assert.equal(addressHint('https://CORP.awsapps.com/start/', pool), null);
  assert.equal(addressHint('https://view.awsapps.com/start', []), null);
});

test('failKind maps server codes', () => {
  assert.equal(failKind({ code: 'login_denied' }), 'denied');
  assert.equal(failKind({ code: 'login_expired' }), 'expired');
  assert.equal(failKind({ code: 'login_failed' }), 'error');
  assert.equal(failKind(new Error('x')), 'error');
  assert.equal(failKind(null), 'error');
});
