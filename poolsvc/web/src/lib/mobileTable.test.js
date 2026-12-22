import test from 'node:test';
import assert from 'node:assert/strict';
import { labelTable } from './mobileTable.js';

const cell = (text) => { const a = {}; return { textContent: text, getAttribute: (k) => a[k], setAttribute: (k, v) => { a[k] = v; }, a }; };
const row = (cls, cells) => ({ className: cls, children: cells });
const table = (heads, rows) => ({
  querySelectorAll: (sel) => (sel === 'thead th' ? heads.map(cell) : sel === 'tbody > tr' ? rows : []),
});

test('labelTable: each data cell gets its column title', () => {
  const cells = [cell('a'), cell('b')];
  const n = labelTable(table([' 人员 ', '设备'], [row('ant-table-row', cells)]));
  assert.equal(n, 2);
  assert.deepEqual(cells.map((c) => c.a['data-label']), ['人员', '设备']);
});

test('labelTable: placeholder, expanded and measure rows are left alone', () => {
  const c = cell('x');
  const rows = ['ant-table-placeholder', 'ant-table-expanded-row ant-table-expanded-row-level-1', 'ant-table-measure-row'].map((k) => row(k, [c]));
  assert.equal(labelTable(table(['列'], rows)), 0);
  assert.equal(c.a['data-label'], undefined);
});

test('labelTable: second run changes nothing; extra cells get an empty label', () => {
  const cells = [cell('a'), cell('b')];
  const t = table(['列'], [row('ant-table-row', cells)]);
  assert.equal(labelTable(t), 2);
  assert.equal(cells[1].a['data-label'], '');
  assert.equal(labelTable(t), 0);
});

test('labelTable: a table without a header is skipped', () => {
  assert.equal(labelTable(table([], [row('ant-table-row', [cell('a')])])), 0);
});
