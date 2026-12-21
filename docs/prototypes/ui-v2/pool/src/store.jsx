import React, { createContext, useContext, useEffect, useMemo, useState, useCallback } from 'react';
import { App as AntApp } from 'antd';
import dayjs from 'dayjs';
import * as D from './data.js';

// ---------- 语言 ----------
const LangCtx = createContext({ lang: 'zh', t: (zh) => zh });
export const useLang = () => useContext(LangCtx);
export const useDark = () => useContext(LangCtx).dark;
export const LangProvider = ({ lang, dark, children }) => {
  const v = useMemo(() => ({ lang, dark, t: (zh, en) => (lang === 'zh' ? zh : en ?? zh) }), [lang, dark]);
  return <LangCtx.Provider value={v}>{children}</LangCtx.Provider>;
};

// ---------- 假后端 ----------
const Ctx = createContext(null);
export const useDB = () => useContext(Ctx);

export function DBProvider({ children }) {
  const { message } = AntApp.useApp();
  const [accounts, setAccounts] = useState(D.accounts0);
  const [people, setPeople] = useState(D.people0);
  const [devices, setDevices] = useState(D.devices0);
  const [pending, setPending] = useState(D.pendingServers0);
  const [alerts, setAlerts] = useState(D.alerts0);
  const [audit, setAudit] = useState(D.audit0);
  const [sensitive, setSensitive] = useState(D.sensitive0);
  const [poolDefault, setPoolDefault] = useState(D.poolDefault0);
  const [simError, setSimError] = useState(false);
  const [loadKey, setLoadKey] = useState(0);

  const log = useCallback((action, target, before, after) => {
    setAudit((a) => [{ audit_id: 'u' + Date.now() + Math.random(), ts: new Date().toISOString(), actor: 'admin', actor_name: '管理员', action, target, before, after }, ...a]);
  }, []);

  const acc = (id) => accounts.find((a) => a.account_id === id);
  const dev = (id) => devices.find((d) => d.device_id === id);

  const api = {
    accounts, people, devices, pending, alerts, audit, sensitive, poolDefault, simError, loadKey,
    setSimError: (v) => { setSimError(v); setLoadKey((k) => k + 1); },
    acc, dev,
    // 账号派生：谁在用、几台设备
    usersOf(account_id, region) {
      return devices.filter((d) => !d.revoked && d.lease && d.lease.account_id === account_id && (!region || d.lease.region === region));
    },
    personName: (id) => (people.find((p) => p.person_id === id) || {}).name || id,
    reclaim(ids) {
      setDevices((ds) => ds.map((d) => (ids.includes(d.device_id) ? { ...d, lease: null } : d)));
      ids.forEach((id) => log('lease.reclaim', dev(id)?.name, { lease: dev(id)?.lease }, { lease: null }));
    },
    removeAccounts(ids) {
      setAccounts((a) => a.filter((x) => !ids.includes(x.account_id)));
      setDevices((ds) => ds.map((d) => (d.lease && ids.includes(d.lease.account_id) ? { ...d, lease: null } : d)));
      ids.forEach((id) => log('account.remove', acc(id)?.alias, { status: acc(id)?.status }, null));
    },
    setLabels(id, labels) {
      setAccounts((a) => a.map((x) => (x.account_id === id ? { ...x, labels } : x)));
      log('account.labels.update', acc(id)?.alias, { labels: acc(id)?.labels }, { labels });
    },
    setOverage(ids, allow) {
      setAccounts((a) => a.map((x) => (ids.includes(x.account_id) ? { ...x, allow_overage: allow } : x)));
      ids.forEach((id) => log('account.overage.set', acc(id)?.alias, { allow_overage: !allow }, { allow_overage: allow }));
    },
    relogin(id) {
      setAccounts((a) => a.map((x) => (x.account_id === id ? { ...x, status: 'available', slots: x.slots.map((s) => ({ ...s, reading_at: new Date().toISOString(), reading_stale: false })) } : x)));
      setAlerts((l) => l.filter((x) => !(x.type === 'token_invalid' && x.target === acc(id)?.alias)));
      log('account.relogin', acc(id)?.alias, { status: 'needs_relogin' }, { status: 'available' });
    },
    revokeDevices(ids) {
      setDevices((ds) => ds.map((d) => (ids.includes(d.device_id) ? { ...d, revoked: true, lease: null } : d)));
      ids.forEach((id) => log('device.revoke', dev(id)?.name, { revoked: false }, { revoked: true }));
    },
    revokePerson(id) {
      const p = people.find((x) => x.person_id === id);
      setPeople((ps) => ps.map((x) => (x.person_id === id ? { ...x, status: 'revoked' } : x)));
      setDevices((ds) => ds.map((d) => (d.person_id === id ? { ...d, revoked: true, lease: null } : d)));
      log('person.revoke', p?.name, { status: 'active' }, { status: 'revoked' });
    },
    saveDeviceSettings(ids, mode, settings) {
      setDevices((ds) => ds.map((d) => (ids.includes(d.device_id)
        ? { ...d, mode, settings: mode === 'own' ? settings : { ...poolDefault }, pending: true } : d)));
      ids.forEach((id) => log('device.settings.update', dev(id)?.name, { mode: dev(id)?.mode }, { mode, ...(mode === 'own' ? settings : {}) }));
    },
    saveDefault(v) {
      log('device-settings.default.update', '池默认值', poolDefault, v);
      setPoolDefault(v);
      setDevices((ds) => ds.map((d) => (d.mode === 'default' && !d.revoked ? { ...d, settings: v, pending: true } : d)));
    },
    transfer(id, owner) {
      setDevices((ds) => ds.map((d) => (d.device_id === id ? { ...d, person_id: owner, status: 'active' } : d)));
      log('server.transfer', dev(id)?.name, { owner: dev(id)?.person_id }, { owner });
    },
    approve(rid) {
      const r = pending.find((x) => x.request_id === rid);
      setPending((p) => p.filter((x) => x.request_id !== rid));
      setDevices((ds) => [...ds, { device_id: 'd' + Date.now(), person_id: r.owner_person_id, name: r.name, os: r.reported_os, revoked: false, last_report_at: new Date().toISOString(), lease: null, mode: 'default', settings: { ...poolDefault }, pending: true, server: true, status: 'active' }]);
      log('server.approve', r.name, { status: 'pending' }, { status: 'active' });
    },
    reject(rid) {
      const r = pending.find((x) => x.request_id === rid);
      setPending((p) => p.filter((x) => x.request_id !== rid));
      log('server.reject', r.name, { status: 'pending' }, { status: 'rejected' });
    },
    saveSensitive(key, value) {
      setSensitive((s) => s.map((x) => (x.key === key ? { ...x, source: 'page', updated_at: new Date().toISOString(), ...(x.secret ? { set: true } : { value }) } : x)));
      log('sensitive.update', key, null, { [key]: x_secret(key) ? '已设置' : value });
    },
    clearSensitive(key) {
      setSensitive((s) => s.map((x) => (x.key === key ? { ...x, source: 'startup', updated_at: null } : x)));
      log('sensitive.clear', key, { source: 'page' }, { source: 'startup' });
    },
    resolveAlert(id) { setAlerts((l) => l.filter((x) => x.id !== id)); },
    notify: message,
  };
  const x_secret = (key) => (sensitive.find((s) => s.key === key) || {}).secret;
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

// 页面加载：先出骨架屏；开了“模拟出错”就出错误页
export function usePageLoad(ms = 650) {
  const db = useDB();
  const [state, setState] = useState('loading');
  const [n, setN] = useState(0);
  useEffect(() => {
    setState('loading');
    const id = setTimeout(() => setState(db.simError ? 'error' : 'ok'), ms);
    return () => clearTimeout(id);
  }, [n, db.simError, db.loadKey, ms]);
  return { state, retry: () => setN((x) => x + 1) };
}

// ---------- 小工具 ----------
export const fmt = (n) => (n == null ? '—' : Number(n).toLocaleString('en-US'));
export const when = (iso, none = '—') => {
  if (!iso) return none;
  const m = dayjs().diff(dayjs(iso), 'minute');
  if (m < 1) return '刚刚';
  if (m < 60) return m + ' 分钟前';
  if (m < 1440) return Math.floor(m / 60) + ' 小时前';
  return Math.floor(m / 1440) + ' 天前';
};
export const whenEn = (iso, none = '—') => {
  if (!iso) return none;
  const m = dayjs().diff(dayjs(iso), 'minute');
  if (m < 1) return 'just now';
  if (m < 60) return m + ' min ago';
  if (m < 1440) return Math.floor(m / 60) + ' h ago';
  return Math.floor(m / 1440) + ' d ago';
};
export function useWhen() {
  const { lang } = useLang();
  return lang === 'zh' ? when : whenEn;
}
export const regionName = (r, lang) => (D.REGIONS[r] ? D.REGIONS[r][lang === 'zh' ? 0 : 1] : r || '—');

export function downloadCsv(name, header, rows) {
  const esc = (v) => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const text = '\ufeff' + [header, ...rows].map((r) => r.map(esc).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

