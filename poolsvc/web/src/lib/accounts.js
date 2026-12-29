// 纯函数：账号页的状态、排序、顶部摘要。不碰 DOM，node --test 能直接跑。
import { pctOf } from './format.js';

// 借号按区域停：每个已开的区域各算各的。全停才算整行停借，停了一部分算「部分停借」
export const openSlots = (a) => a.slots.filter((s) => s.region || s.reading_at);
export const stoppedSlots = (a) => openSlots(a).filter((s) => s.block_reason === 'stop_line');
export const partlyStopped = (a) => a.status === 'available' && stoppedSlots(a).length > 0 && stoppedSlots(a).length < openSlots(a).length;
export const fullyStopped = (a) => a.status === 'available' && stoppedSlots(a).length > 0 && !partlyStopped(a);
export const stOf = (a) => (a.removed ? 'removed' : partlyStopped(a) ? 'partial' : fullyStopped(a) ? 'stopped' : a.status);

// 默认排序：在借的号在前，然后可借，停借和其余借不了的放最后；同组内按名字
export const sortRank = (a) => {
  const st = stOf(a);
  if (st !== 'available' && st !== 'partial') return 2;
  return a.device_count > 0 ? 0 : 1;
};
export const sortAccounts = (list) => list.slice().sort((x, y) => sortRank(x) - sortRank(y) || x.alias.localeCompare(y.alias));

// 需重新登录的号：最后读数只供排查，不能当作当前额度。返回 [中文, 英文]；别的读数返回 null
export const reloginReadingText = (s) => (s && s.reading_state === 'relogin_stale'
  ? [`读数过期，最后读数 ${s.reading_at || '--'}，需重新登录`, `Reading stale; last read ${s.reading_at || '--'}; re-login required`]
  : null);

// 超出额度的百分比：5110 / 10000 = 51
export const overPct = (s) => (s.limit > 0 ? Math.round((s.overage / s.limit) * 100) : 0);

// 停借的原因只在状态列说一次。返回 [中文, 英文]；没有要说的返回 null
export function stopReason(a, regionLabel) {
  const st = stOf(a);
  if (st === 'stopped') {
    const n = stoppedSlots(a).length;
    if (n === 1) return ['已用到停借线', 'At the stop line'];
    return [n === 2 ? '两个区都到停借线' : `${n} 个区都到停借线`, n === 2 ? 'Both regions at the stop line' : `All ${n} regions at the stop line`];
  }
  if (st === 'partial') {
    const names = stoppedSlots(a).map((s) => regionLabel(s.region));
    return [names.join('、') + ' 到停借线', names.join(', ') + ': at the stop line'];
  }
  if (st === 'available') {
    const s = openSlots(a).find((x) => !x.lendable && x.block_reason !== 'stop_line' && x.block_reason !== 'devices_full' && x.why_text);
    if (s) return s.block_reason === 'no_region' ? [s.why_text, 'No Kiro configuration in the device region'] : [s.why_text, s.why_text];
  }
  return null;
}

// 顶部一行摘要：可借几个号、停借几个、在借设备几台，以及超额点名
export function summarize(items) {
  const live = items.filter((a) => !a.removed);
  const over = [];
  for (const a of live) for (const s of a.slots) if (s.reading_at && s.overage > 0) over.push({ alias: a.alias, region: s.region, pct: Math.round(pctOf(s)), overage: s.overage });
  over.sort((x, y) => y.overage - x.overage);
  return {
    lendable: live.filter((a) => ['available', 'partial'].includes(stOf(a))).length,
    stopped: live.filter((a) => stOf(a) === 'stopped').length,
    partial: live.filter((a) => stOf(a) === 'partial').length,
    devices: live.reduce((n, a) => n + (a.device_count || 0), 0),
    over,
    stale: live.filter((a) => a.slots.some((s) => s.reading_stale)).length,
  };
}

// 「设备」列：谁在用。每台写「设备名 · 区域（人名）」，同一台设备只写一次；某人没有设备名就只写人名。悬停给设备名清单。
// 区域取自这台设备的有效租约所在的区域（和「人员和设备」页「现在借的号（区域）」是同一个值）；没读到区域就不写。
// items：逐台的 { device, person, region }，页面按行显示；device 为空表示这个人没有设备名。
export function deviceUsers(a, lang) {
  const zh = lang === 'zh';
  const people = new Map();
  const items = [];
  for (const s of a.slots || []) for (const u of s.users || []) {
    const cur = people.get(u.person_id) || { name: u.person_name, devices: [] };
    for (const d of u.devices || []) if (!cur.devices.includes(d)) { cur.devices.push(d); items.push({ device: d, person: u.person_name, region: s.region || '' }); }
    people.set(u.person_id, cur);
  }
  for (const [pid, p] of people) if (!p.devices.length) {
    const s = (a.slots || []).find((x) => (x.users || []).some((u) => u.person_id === pid));
    items.push({ device: '', person: p.name, region: (s && s.region) || '' });
  }
  const n = a.device_count || 0;
  if (n <= 0) return { text: '', tip: '', items: [] };
  const paren = (it) => {
    const head = it.device ? (it.region ? it.device + ' · ' + it.region : it.device) : '';
    if (!head) return it.person;
    return zh ? `${head}（${it.person}）` : `${head} (${it.person})`;
  };
  const names = items.map(paren);
  const sep = zh ? '、' : ', ';
  const text = zh ? `${n} 台` + (names.length ? '：' + names.join(sep) : '在用') : `${n} in use` + (names.length ? ': ' + names.join(sep) : '');
  const devs = [...people.values()].flatMap((p) => p.devices);
  return { text, tip: devs.join(sep), items };
}

// 顶部摘要只在超额或有号到停借线时变黄，平时是蓝色
export const summaryType = (sum) => (sum.over.length > 0 || sum.stopped > 0 || sum.partial > 0 ? 'warning' : 'info');
