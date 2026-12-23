// 纯函数：自动切换设置页里「下发的」和「设备自己报的」怎么比、怎么写。不碰 DOM，node --test 能直接跑。
const KEYS = ['auto_switch', 'threshold', 'amount', 'manual_gate'];
const NAMES = {
  auto_switch: ['自动切换', 'Auto-switch'],
  threshold: ['阈值', 'Threshold'],
  amount: ['固定线', 'Fixed line'],
  manual_gate: ['手动切换门禁', 'Manual gate'],
};

const norm = (k, v) => (k === 'amount' ? (v == null ? null : Number(v)) : k === 'threshold' ? Number(v) : !!v);

// 下发的和设备自己报的不一样的项。任何一边没有就没法比，返回 []（没下发过 / 设备还没报过）。
export function mismatchKeys(sent, reported) {
  if (!sent || !reported) return [];
  return KEYS.filter((k) => norm(k, sent[k]) !== norm(k, reported[k]));
}

export const mismatchNames = (keys, lang) => keys.map((k) => NAMES[k][lang === 'zh' ? 0 : 1]).join(lang === 'zh' ? '、' : ', ');

// 设备上次确认设置的时间：设备续租时带上自己的设置，服务端记下的时刻（reported_at）。没报过返回 null。
export const confirmedAt = (x) => (x && x.reported_at) || null;
