import test from 'node:test';
import assert from 'node:assert/strict';
import { compareText, compareRange, forecastVerdict, dailyAxes, sourceNote, startNote } from './trend.js';

test('上月没有数据时不写 0%，也不除零', () => {
  assert.equal(compareText({ prev_has_data: false, pct: null }, 'zh'), '上月没有数据');
  assert.equal(compareText({ prev_has_data: false, pct: null }, 'en'), 'No data last month');
  assert.equal(compareText(null, 'zh'), '上月没有数据');
});

test('百分比带正负号，保留一位', () => {
  assert.equal(compareText({ prev_has_data: true, pct: 12.345 }, 'zh'), '+12.3%');
  assert.equal(compareText({ prev_has_data: true, pct: -45 }, 'zh'), '-45.0%');
  assert.equal(compareText({ prev_has_data: true, pct: 0 }, 'zh'), '0.0%');
});

test('上月比本月短时说明', () => {
  assert.equal(compareRange({ this_days: 22, prev_days: 22 }, 'zh'), '本月 1-22 号 对 上月 1-22 号');
  assert.match(compareRange({ this_days: 31, prev_days: 28 }, 'zh'), /上月没有那么多天/);
});

test('月底预测结论', () => {
  assert.equal(forecastVerdict(null, 'zh'), null);
  assert.equal(forecastVerdict({ quota_total: null, used_so_far: 5 }, 'zh').tone, 'default');
  assert.equal(forecastVerdict({ quota_total: 100, used_so_far: 0 }, 'zh').tone, 'default');
  const out = forecastVerdict({ quota_total: 30, used_so_far: 22, will_run_out: true, exhaust_date: '2026-12-22' }, 'zh');
  assert.equal(out.tone, 'warn');
  assert.match(out.text, /2026-12-22/);
  assert.equal(forecastVerdict({ quota_total: 100, used_so_far: 22, will_run_out: false }, 'zh').tone, 'ok');
});

test('曲线横轴只留日号', () => {
  assert.deepEqual(dailyAxes([{ day: '2026-12-01', credit: 3 }, { day: '2026-12-02', credit: 0 }]), { days: ['01', '02'], values: [3, 0] });
});

test('没读数的日子和今天之后的 credit 为 null，曲线上保持 null 不变成 0', () => {
  const ax = dailyAxes([{ day: '2026-12-01', credit: 3 }, { day: '2026-12-02', credit: null }]);
  assert.deepEqual(ax.values, [3, null]);
});

test('曲线说明按来源换文字', () => {
  const t = (zh) => zh;
  assert.match(sourceNote('pool_reads', t), /号池定时读到/);
  assert.match(sourceNote('pool_reads', t), /基线/);
  assert.match(sourceNote('device_reports', t), /设备上报/);
});

test('曲线下面写从哪天开始每天记录；没有快照日就不写', () => {
  assert.equal(startNote('2026-12-22', 'zh'), '从 12-22 开始每天记录');
  assert.equal(startNote('2026-12-22', 'en'), 'Recorded daily since 12-22');
  assert.equal(startNote(null, 'zh'), '');
  assert.equal(startNote('坏的', 'zh'), '');
});
