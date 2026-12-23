import test from 'node:test';
import assert from 'node:assert/strict';
import { docTitle } from './title.js';

test('docTitle: page name, brand, unread prefix', () => {
  assert.equal(docTitle('账号', 0, 'zh'), '账号 · ShiftKey 号池');
  assert.equal(docTitle('Accounts', 3, 'en'), '(3) Accounts · ShiftKey Pool');
  assert.equal(docTitle('', 2, 'zh'), '(2) ShiftKey 号池');
  assert.equal(docTitle('账号', undefined, 'zh'), '账号 · ShiftKey 号池');
});
