import React, { useMemo, useState } from 'react';
import { Table, Tag, Button, Input, Select, Space, Progress, Dropdown, Modal, Alert, Typography, Card, Row, Col, Empty, Tooltip, App as AntApp } from 'antd';
import { PlusOutlined, SearchOutlined, DownloadOutlined, MoreOutlined, TagOutlined, DeleteOutlined, CloseCircleOutlined, ReloadOutlined, SyncOutlined, DollarOutlined, UserOutlined, RollbackOutlined, LockOutlined, PauseCircleOutlined, PlayCircleOutlined, KeyOutlined, LaptopOutlined, SafetyOutlined, SettingOutlined } from '@ant-design/icons';
import { api, fetchAll } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import AddAccountModal from '../components/AddAccount.jsx';
import { fmt, pctOf, regionName, ago, labelsValid, noReading } from '../lib/format.js';
import { stoppedSlots, partlyStopped, stOf, sortAccounts, summarize, overPct, stopReason, deviceUsers, summaryType, reloginReadingText } from '../lib/accounts.js';
import { takeFocus } from '../lib/focus.js';
import { leaseEndText } from '../lib/lease.js';
import { modeText, modeTagColor } from '../lib/tokenMode.js';
import { AccountModeModal, GlobalModeModal, HoldersModal } from '../components/TokenMode.jsx';
import { DeviceLoginStart, DeviceLoginPanel } from '../components/DeviceLogin.jsx';

const FAINT = '#bfbfbf';
const DEV_LINES = 4;

const BASE = '/api/v1/admin/accounts/';

function SlotCell({ s, t, unread, lang }) {
  if (!s) return unread ? <Typography.Text type="secondary">{t('还没读到', 'Not read yet')}</Typography.Text>
    : <Tooltip title={t('这个区没开通', 'Not enabled in this region')}><span style={{ color: FAINT }}>--</span></Tooltip>;
  const relogin = reloginReadingText(s);
  if (relogin) return <Typography.Text type="secondary">{t(...relogin)}</Typography.Text>;
  if (!s.reading_at) return <Typography.Text type="secondary">{t('读不到额度', 'No reading')}</Typography.Text>;
  const over = s.overage > 0;
  const p = pctOf(s);
  const models = Array.isArray(s.models) ? s.models : [];
  const modelTag = models.length ? (
    <Tooltip title={<div style={{ maxWidth: 320 }}>{models.join(', ')}</div>}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid={'accounts-slot-models-' + (s.region || 'none')}>
        {t('模型', 'Models')} {models.length}
        {s.models_at ? ' · ' + ago(s.models_at, lang) : ''}
      </Typography.Text>
    </Tooltip>
  ) : null;
  return (
    <div style={{ minWidth: 150 }} data-testid={'accounts-slot-' + (s.region || 'none')}>
      <Progress percent={over ? 100 : Math.min(100, p)} size="small" showInfo={false} status={over ? 'exception' : 'normal'} strokeColor={over ? undefined : p >= 90 ? '#faad14' : undefined} />
      <div style={{ fontSize: 12 }}>
        {over ? <Typography.Text type="danger">{t('超', 'Over')} {overPct(s)}% · +{fmt(s.overage)}</Typography.Text> : <span>{p}% · {t('剩', 'left')} {fmt(Math.max(0, s.limit - s.used))}</span>}
        {s.reading_stale && <Tag color="warning" bordered={false} style={{ marginLeft: 6 }}>{t('读数过期', 'Stale')}</Tag>}
      </div>
      {modelTag}
    </div>
  );
}

export default function Accounts() {
  const { t, lang, mobile, isAdmin } = useApp();
  const { message, modal } = AntApp.useApp();
  const list = useLoad(() => fetchAll('/api/v1/web/accounts'), []);
  const all = list.data || [];
  const items = useMemo(() => all.filter((a) => !a.removed), [all]);   // 已移出的号默认不进摘要和列表
  const [focusAlias] = useState(() => takeFocus());   // 从人员页点号名跳来：只看这个号，并展开
  const [q, setQ] = useState(focusAlias);
  const [status, setStatus] = useState('all');
  const [label, setLabel] = useState('all');
  const [add, setAdd] = useState(false);
  const [relogin, setRelogin] = useState(null);
  const [restore, setRestore] = useState(null);
  const [labelsFor, setLabelsFor] = useState(null);
  const [labelsVal, setLabelsVal] = useState([]);
  const [removeFor, setRemoveFor] = useState(null);
  const [removeImmediate, setRemoveImmediate] = useState(false);
  const [confirmText, setConfirmText] = useState('');
  const [deleteFor, setDeleteFor] = useState(null);
  const [reading, setReading] = useState(false);
  const [modeFor, setModeFor] = useState(null);
  const [globalMode, setGlobalMode] = useState(false);
  const [holdersFor, setHoldersFor] = useState(null);
  const [loginFor, setLoginFor] = useState(null);
  const [loginId, setLoginId] = useState(null);

  const STATUS = { available: [t('可借', 'Lendable'), 'success'], needs_relogin: [t('需重新登录', 'Needs re-login'), 'error'], disabled: [t('已暂停', 'Paused'), 'default'], partial: [t('部分停借', 'Partly stopped'), 'warning'], stopped: [t('停借', 'Stopped'), 'error'], removed: [t('已移出', 'Removed'), 'default'] };
  // 区域怎么停、整行怎么算、怎么排序，都在 lib/accounts.js（纯函数，有单测）
  const allLabels = [...new Set(items.flatMap((a) => a.labels))];
  // 区域为空的旧数据：有读数才占一列；没读数的在账号名下写「额度未读到」
  const regions = useMemo(() => [...new Set(items.flatMap((a) => a.slots.filter((s) => s.region || s.reading_at).map((s) => s.region)))]
    .sort((x, y) => (x === '') - (y === '') || (y === 'us-east-1') - (x === 'us-east-1') || x.localeCompare(y)), [items]);
  const rows = useMemo(() => sortAccounts((status === 'removed' ? all : items).filter((a) => (status === 'all' || stOf(a) === status) && (label === 'all' || a.labels.includes(label))
    && a.alias.toLowerCase().includes(q.trim().toLowerCase()))), [all, items, q, status, label]);
  const slot = (a, r) => a.slots.find((s) => s.region === r);

  // 顶部一行摘要
  const sum = useMemo(() => summarize(items), [items]);

  // 改动：成功就刷新列表，失败把服务端的话原样弹出来
  const act = async (fn, okText) => {
    try { await fn(); message.success(okText); list.reload(); return true; } catch (e) { message.error(e.message); return false; }
  };
  // 刷新：先让号池马上去 Kiro 读额度（管理员），再重画列表；非管理员只重画
  const refresh = async (aid) => {
    if (!isAdmin) { list.reload(); return; }
    setReading(true);
    try {
      const r = await api(BASE + 'read-quota', { method: 'POST', body: aid ? { account_id: aid } : {} });
      const c = r.counts;
      message.info(t(`读了 ${c.read} 个，${c.failed} 个失败，${c.cooling} 个刚读过` + (c.pending ? `，${c.pending} 个还在读` : ''),
        `Read ${c.read}, ${c.failed} failed, ${c.cooling} just read` + (c.pending ? `, ${c.pending} still reading` : '')));
    } catch (e) { message.error(e.message); }
    setReading(false);
    list.reload();
  };
  const setOverage = (a, allow) => act(() => api(BASE + encodeURIComponent(a.account_id) + '/overage', { method: 'POST', body: { allow } }), allow ? t('已允许超额', 'Overage allowed') : t('已关闭超额', 'Overage turned off'));
  const setDedicated = (a, on) => act(() => api(BASE + encodeURIComponent(a.account_id) + '/dedicated', { method: 'POST', body: { dedicated: on } }), on ? t('已设为专用', 'Now dedicated') : t('已取消专用', 'Dedicated turned off'));
  const askDedicated = (a) => {
    if (a.dedicated) { setDedicated(a, false); return; }
    modal.confirm({ title: t(`把 ${a.alias} 设为专用？`, `Make ${a.alias} dedicated?`),
      content: t('专用的号只借给在「人员和设备」页指定了它的设备，其他设备挑号时跳过它。已经借着它的设备下次换号时才换走。', 'A dedicated account is lent only to devices pinned to it on the People & devices page; other devices skip it. Devices already using it leave at their next switch.'),
      okText: t('设为专用', 'Make dedicated'), cancelText: t('取消', 'Cancel'), onOk: () => setDedicated(a, true) });
  };
  const askPause = (a) => modal.confirm({ title: t(`暂停借出 ${a.alias}？`, `Pause lending ${a.alias}?`),
    content: t('令牌留着，号池照常刷新令牌、读额度，只是不再借出。正在用它的设备下次续租时自动换号。随时可以点「恢复借出」。', 'The token is kept and the pool keeps refreshing it and reading quota; it is just not lent. Devices using it switch at their next renewal. You can resume any time.'),
    okText: t('暂停借出', 'Pause lending'), cancelText: t('取消', 'Cancel'),
    onOk: () => act(() => api(BASE + encodeURIComponent(a.account_id) + '/pause', { method: 'POST', body: {} }), t(`已暂停 ${a.alias}`, `Paused ${a.alias}`)) });
  const doResume = (a) => act(async () => {
    const r = await api(BASE + encodeURIComponent(a.account_id) + '/resume', { method: 'POST', body: {} });
    if (r && r.status === 'needs_relogin') throw new Error(t(`${a.alias} 的令牌已经作废，已标成需重新登录`, `The token of ${a.alias} is no longer valid; marked as needing re-login`));
  }, t(`已恢复借出 ${a.alias}`, `${a.alias} is lendable again`));
  const askOverage = (a) => {
    if (a.allow_overage) { setOverage(a, false); return; }
    modal.confirm({ title: t(`允许 ${a.alias} 借进付费超额？`, `Allow paid overage on ${a.alias}?`),
      content: t('会产生真实费用。这里只改号池的借出规则，不改 Kiro 侧的超额设置；每月重置日自动关回。', 'This costs real money. It only changes pool lending rules, not Kiro-side settings; it turns off again on the monthly reset.'),
      okText: t('允许', 'Allow'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: () => setOverage(a, true) });
  };
  const saveLabels = async () => {
    const a = labelsFor;
    if (await act(() => api(BASE + encodeURIComponent(a.account_id) + '/labels', { method: 'PUT', body: { labels: labelsVal.map((s) => s.trim()).filter(Boolean) } }), t('标签已保存', 'Labels saved'))) setLabelsFor(null);
  };
  const doDelete = async () => {
    const a = deleteFor;
    if (await act(() => api(BASE + encodeURIComponent(a.account_id) + '/delete', { method: 'POST', body: { alias: a.alias } }), t(`已彻底删除 ${a.alias}`, `Deleted ${a.alias}`))) { setDeleteFor(null); setConfirmText(''); }
  };
  const doRemove = async () => {
    const a = removeFor;
    if (await act(() => api(BASE + encodeURIComponent(a.account_id) + '/remove', { method: 'POST', body: { immediate: removeImmediate } }), t(`已移出 ${a.alias}`, `Removed ${a.alias}`))) { setRemoveFor(null); setConfirmText(''); setRemoveImmediate(false); }
  };

  const columns = [
    { title: t('账号', 'Account'), dataIndex: 'alias', sorter: (a, b) => a.alias.localeCompare(b.alias), width: 170, fixed: mobile ? undefined : 'left', render: (v, a) => (
      <div><b style={{ whiteSpace: 'nowrap' }}>{v}</b>
        <div style={{ marginTop: 2 }}>
          {a.labels.map((l) => <Tag key={l} bordered={false}>{l}</Tag>)}
          {a.allow_overage && <Tag color="warning" bordered={false}>{t('允许超额', 'Overage on')}</Tag>}
          {a.dedicated && <Tag color="purple" bordered={false} data-testid={'accounts-dedicated-' + a.account_id}>{t('专用', 'Dedicated')}</Tag>}
          {a.in_review && <Tag color="warning" bordered={false}>{t('闲置复核', 'Idle review')}</Tag>}
          {!a.removed && a.slots.some((s) => !s.region && !s.reading_at) && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('额度未读到', 'Quota not read yet')}</Typography.Text>}
        </div></div>) },
    { title: t('状态', 'Status'), dataIndex: 'status', width: 150, sorter: (a, b) => stOf(a).localeCompare(stOf(b)), render: (v, a) => {
      if (a.removed) return <Tag>{STATUS.removed[0]}</Tag>;
      const st = stOf(a);
      const why = stopReason(a, (r) => regionName(r, lang));
      const [text, color] = STATUS[st] || [st, 'default'];
      return (
        <div>
          <Tag color={color} data-testid={st === 'partial' ? 'accounts-partial-' + a.account_id : undefined}>{text}</Tag>
          {why && <div style={{ fontSize: 12, color: 'rgba(0,0,0,.45)', marginTop: 2 }}>{t(why[0], why[1])}</div>}
        </div>); } },
    ...regions.map((r) => ({ title: regionName(r, lang), key: 'r-' + r, width: 200,
      sorter: (a, b) => (slot(a, r) ? pctOf(slot(a, r)) : -1) - (slot(b, r) ? pctOf(slot(b, r)) : -1), render: (_, a) => <SlotCell s={slot(a, r)} t={t} unread={noReading(a)} lang={lang} /> })),
    { title: t('令牌模式', 'Token mode'), key: 'tm', width: 150, render: (_, a) => (a.removed ? null : (
      <span>
        <Tag color={modeTagColor(a.token_mode_effective)} bordered={false} data-testid={'accounts-mode-' + a.account_id}>{modeText(a.token_mode, a.token_mode_effective, lang)}</Tag>
        {a.login_busy && <Tag color="processing" bordered={false}>{t('登录中', 'Signing in')}</Tag>}
      </span>)) },
    { title: t('设备', 'Devices'), key: 'dev', width: 240, sorter: (a, b) => a.device_count - b.device_count, render: (_, a) => { const du = deviceUsers(a, lang); return (
      <Tooltip title={(du.items.length ? du.items.map((it) => [it.device || it.person, it.region].filter(Boolean).join(' · ')).join('、') + ' · ' : '') + t(`每个号最多 ${a.max_devices} 台`, `At most ${a.max_devices} devices per account`)}>
        <div data-testid={'accounts-lend-' + a.account_id} style={{ minWidth: 48, maxWidth: '100%' }}>
          {du.items.length === 0 && <span>{du.text || <span style={{ color: FAINT }}>--</span>}</span>}
          {du.items.length > 0 && <div>{t(`${a.device_count} 台`, `${a.device_count} in use`)}
            {a.why === 'devices_full' && <Tag color="warning" bordered={false} style={{ marginLeft: 4 }}>{t('已满', 'Full')}</Tag>}</div>}
          {du.items.slice(0, DEV_LINES).map((it, i) => (
            <div key={i} data-testid="accounts-dev-line" title={[it.device, it.region ? regionName(it.region, lang) : '', it.person].filter(Boolean).join(' · ')}
              style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0, fontSize: 12 }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0, flex: '0 1 auto' }}>{it.device || it.person}</span>
              {it.device && it.region ? <Tag bordered={false} style={{ margin: 0, flex: 'none' }} data-testid="accounts-dev-region">{it.region}</Tag> : null}
              {it.device ? <span style={{ color: FAINT, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0, flex: '0 100 auto' }}>{it.person}</span> : null}
            </div>))}
          {du.items.length > DEV_LINES && <div style={{ fontSize: 12, color: FAINT }}>{t(`另 ${du.items.length - DEV_LINES} 台，悬停看全部`, `+${du.items.length - DEV_LINES} more, hover for all`)}</div>}
          {du.items.length === 0 && a.why === 'devices_full' && <Tag color="warning" bordered={false} style={{ marginLeft: 4 }}>{t('已满', 'Full')}</Tag>}
        </div></Tooltip>); } },
    { title: t('上次借出', 'Last lent out'), dataIndex: 'last_borrowed_at', width: 120, sorter: (a, b) => Date.parse(a.last_borrowed_at || 0) - Date.parse(b.last_borrowed_at || 0), render: (v) => <Tooltip title={t('上次把这个号借给设备的时间，不代表现在还在借', 'When this account was last lent to a device. It does not mean it is still lent')}>{v ? <span>{ago(v, lang)}</span> : <span style={{ color: FAINT }}>--</span>}</Tooltip> },
    ...(isAdmin ? [{ title: '', key: 'op', width: 64, fixed: mobile ? undefined : 'right', render: (_, a) => (
      <Dropdown trigger={['click']} menu={{ items: a.removed ? [
        { key: 'restore', icon: <RollbackOutlined />, label: t('恢复', 'Restore') },
        { key: 'delete', icon: <CloseCircleOutlined />, danger: true, label: t('彻底删除', 'Delete for good') },
      ] : [
        { key: 'labels', icon: <TagOutlined />, label: t('改标签', 'Edit labels') },
        a.status === 'needs_relogin' && { key: 'relogin', icon: <ReloadOutlined />, label: t('重新登录', 'Re-login') },
        (a.status === 'available' || a.status === 'disabled') && { key: 'read', icon: <SyncOutlined />, label: t('读一次额度', 'Read quota once') },
        { key: 'dedicated', icon: <LockOutlined />, label: a.dedicated ? t('取消专用', 'Turn off dedicated') : t('设为专用', 'Make dedicated') },
        a.status !== 'disabled' && { key: 'pause', icon: <PauseCircleOutlined />, label: t('暂停借出', 'Pause lending') },
        a.status === 'disabled' && { key: 'resume', icon: <PlayCircleOutlined />, label: t('恢复借出', 'Resume lending') },
        { key: 'overage', icon: <DollarOutlined />, label: a.allow_overage ? t('关闭超额', 'Turn off overage') : t('允许超额', 'Allow overage') },
        { key: 'mode', icon: <KeyOutlined />, label: t('令牌模式…', 'Token mode…') },
        { key: 'holders', icon: <SafetyOutlined />, label: t('持有完整令牌的设备', 'Machines with the full token') },
        a.token_mode_effective === 'device' && { key: 'devlogin', icon: <LaptopOutlined />, label: t('在一台机器上登录', 'Sign in on a machine') },
        { type: 'divider' },
        { key: 'remove', icon: <DeleteOutlined />, danger: true, label: t('移出号池', 'Remove from pool') },
      ].filter(Boolean), onClick: ({ key }) => {
        if (key === 'labels') { setLabelsFor(a); setLabelsVal(a.labels); }
        if (key === 'relogin') setRelogin(a);
        if (key === 'restore') setRestore(a);
        if (key === 'read') refresh(a.account_id);
        if (key === 'overage') askOverage(a);
        if (key === 'pause') askPause(a);
        if (key === 'resume') doResume(a);
        if (key === 'dedicated') askDedicated(a);
        if (key === 'remove') { setRemoveFor(a); setRemoveImmediate(false); }
        if (key === 'delete') setDeleteFor(a);
        if (key === 'mode') setModeFor(a);
        if (key === 'holders') setHoldersFor(a);
        if (key === 'devlogin') setLoginFor(a);
      } }}><Button type="text" icon={<MoreOutlined />} aria-label="more" data-testid={'accounts-menu-' + a.account_id} /></Dropdown>) }] : []),
  ];

  // 展开行：现在谁在借。真接口给的是每个区域的借用人和设备名；强制收回单台设备、每日曲线后端还没有
  const expanded = (a) => {
    const borrowers = a.slots.flatMap((s) => s.users.map((u) => ({ ...u, region: s.region })));
    return (
      <Row gutter={[24, 12]}>
        <Col xs={24} md={12}>
          <Typography.Text strong>{t('现在谁在借', 'Current borrowers')}</Typography.Text>
          {borrowers.length === 0 ? <div><Typography.Text type="secondary">{t('没人在用', 'Nobody is using it')}</Typography.Text></div> : borrowers.map((u) => (
            <div key={u.person_id + u.region} style={{ padding: '6px 0' }}>
              <UserOutlined /> {u.person_name}{u.devices.length ? ' · ' + u.devices.join('、') : ''} <Tag bordered={false}>{regionName(u.region, lang)}</Tag>
            </div>))}
          <div style={{ marginTop: 8 }} data-testid={'accounts-last-lease-' + a.account_id}>
            <Typography.Text strong>{t('最近一次租约', 'Latest lease')}</Typography.Text>{' '}
            {leaseEndText(a.last_lease, lang)}{a.last_lease && a.last_lease.device ? ' · ' + a.last_lease.device : ''}
            {a.last_lease && a.last_lease.ended_at ? ' · ' + ago(a.last_lease.ended_at, lang) : ''}
          </div>
          <div style={{ marginTop: 8 }}><Pending size="small" icon={<RollbackOutlined />} need={t('只收回单台设备租约的接口（现在只有吊销设备和移出账号）', 'an endpoint that reclaims one device lease (today only revoke-device and remove-account exist)')}>{t('强制收回', 'Force reclaim')}</Pending></div>
        </Col>
        <Col xs={24} md={12}>
          <Typography.Text strong>{t('近 14 天用量', 'Last 14 days')}</Typography.Text>
          <div><Pending need={t('按天用量的接口', 'a per-day usage endpoint')}>{t('用量曲线', 'Usage curve')}</Pending></div>
        </Col>
      </Row>
    );
  };

  const filtered = q || status !== 'all' || label !== 'all';
  return (
    <Page title={t('账号', 'Accounts')} desc={t('池里每个号、每个区域各自的额度，谁在用', 'Quota of every account per region, and who is using it')}
      loading={list.loading && !list.data} error={list.error} onRetry={list.reload}
      extra={<>
        <Pending icon={<DownloadOutlined />} need={t('导出 CSV 的接口（数据量大时要后端导出）', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>
        {isAdmin && <Button icon={<SettingOutlined />} onClick={() => setGlobalMode(true)} data-testid="accounts-token-mode-button">{t('令牌模式设置', 'Token mode settings')}</Button>}
        {isAdmin && <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdd(true)} data-testid="accounts-add-button">{t('入池新账号', 'Add account')}</Button>}
      </>}>
      <Alert type={summaryType(sum)} showIcon style={{ marginBottom: 16 }} data-testid="accounts-summary"
        message={t(`可借 ${sum.lendable} 个号 · 停借 ${sum.stopped} 个 · 在借设备 ${sum.devices} 台`, `${sum.lendable} lendable · ${sum.stopped} stopped · ${sum.devices} device(s) in use`)}
        description={(sum.over.length > 0 || sum.stale > 0) ? (
          <div>
            {sum.over.slice(0, 3).map((o) => <div key={o.alias + o.region} data-testid="accounts-summary-over">{t(`${o.alias} · ${regionName(o.region, lang)} 用到 ${o.pct}%，超 ${fmt(o.overage)}`, `${o.alias} · ${regionName(o.region, lang)} at ${o.pct}%, over by ${fmt(o.overage)}`)}</div>)}
            {sum.over.length > 3 && <div>{t(`还有 ${sum.over.length - 3} 格超额`, `${sum.over.length - 3} more slot(s) over quota`)}</div>}
            {sum.stale > 0 && <div>{t(`${sum.stale} 个号读数已过期（超过 2 小时）`, `${sum.stale} account(s) have stale readings (> 2 h)`)}</div>}
          </div>) : null} />
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索账号名', 'Search alias')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} data-testid="accounts-search" />
          <Select value={status} onChange={setStatus} style={{ width: 150 }} options={[{ value: 'all', label: t('全部状态', 'All statuses') }, ...Object.entries(STATUS).map(([v, s]) => ({ value: v, label: s[0] }))]} />
          <Select value={label} onChange={setLabel} style={{ width: 140 }} options={[{ value: 'all', label: t('全部标签', 'All labels') }, ...allLabels.map((l) => ({ value: l, label: l }))]} />
          <Pending need={t('批量操作的接口（现在一次只能改一个号）', 'bulk-action endpoints (today one account at a time)')}>{t('批量操作', 'Bulk actions')}</Pending>
          <Button icon={<ReloadOutlined />} loading={reading} onClick={() => refresh()} data-testid="accounts-refresh">{t('刷新', 'Refresh')}</Button>
        </Space>
        <Table rowKey="account_id" size="middle" dataSource={rows} columns={columns} scroll={{ x: 900 }} data-testid="accounts-table"
          expandable={{ expandedRowRender: expanded, defaultExpandedRowKeys: focusAlias ? items.filter((a) => a.alias === focusAlias).map((a) => a.account_id) : [] }} loading={list.loading}
          onRow={(a) => ({ 'data-testid': 'accounts-row-' + a.account_id })}
          pagination={{ pageSize: 8, showSizeChanger: true, pageSizeOptions: [8, 20, 50], showTotal: (n) => t(`共 ${n} 个`, `${n} total`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={filtered ? t('没有符合条件的账号', 'No matching accounts') : t('池里还没有账号', 'No accounts yet')}>
            {items.length === 0 && isAdmin && <Button type="primary" onClick={() => setAdd(true)} data-testid="accounts-empty-add">{t('入池新账号', 'Add account')}</Button>}</Empty> }} />
      </Card>

      <AddAccountModal open={add} onClose={() => setAdd(false)} onDone={list.reload} />
      <AddAccountModal open={!!relogin} relogin={relogin} onClose={() => setRelogin(null)} onDone={list.reload} />
      <AccountModeModal account={modeFor} onClose={() => setModeFor(null)} onDone={list.reload} />
      <GlobalModeModal open={globalMode} onClose={() => setGlobalMode(false)} onDone={list.reload} accounts={all} />
      <HoldersModal account={holdersFor} onClose={() => setHoldersFor(null)} />
      <DeviceLoginStart open={!!loginFor} account={loginFor} accounts={all} onClose={() => setLoginFor(null)} onStarted={setLoginId} />
      <DeviceLoginPanel loginId={loginId} onClose={() => { setLoginId(null); list.reload(); }} />
      <AddAccountModal open={!!restore} restore={restore} onClose={() => setRestore(null)} onDone={list.reload} />
      <Modal open={!!labelsFor} title={t('改标签 · ', 'Edit labels · ') + (labelsFor ? labelsFor.alias : '')} onCancel={() => setLabelsFor(null)} okText={t('保存', 'Save')} cancelText={t('取消', 'Cancel')} onOk={saveLabels} okButtonProps={{ disabled: !labelsValid(labelsVal.map((s) => s.trim())) }} data-testid="accounts-labels-dialog">
        <Select mode="tags" style={{ width: '100%' }} value={labelsVal} onChange={setLabelsVal} placeholder={t('输入后回车', 'Type and press Enter')} tokenSeparators={[',', '，']} status={labelsValid(labelsVal.map((s) => s.trim())) ? undefined : 'error'} data-testid="accounts-labels-input" />
        <Typography.Text type={labelsValid(labelsVal.map((s) => s.trim())) ? 'secondary' : 'danger'} style={{ fontSize: 12 }}>{t('标签只能用字母、数字、_ 和 -，每个最长 32 个字符，最多 20 个。', 'Labels: letters, digits, _ and - only, up to 32 characters each, at most 20.')}</Typography.Text>
      </Modal>
      <Modal open={!!deleteFor} title={t('彻底删除 ', 'Delete ') + (deleteFor ? deleteFor.alias : '') + '？'} onCancel={() => { setDeleteFor(null); setConfirmText(''); }} okText={t('确认删除', 'Delete')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, disabled: !deleteFor || confirmText !== deleteFor.alias, 'data-testid': 'accounts-delete-confirm' }} onOk={doDelete}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t('这个号的行、各区域额度、借用记录和用量记录都会删掉，不能恢复。这个号的历史用量和对账记录也会一起删除。审计记录保留。', 'The account row, its region quotas, leases and usage records are deleted for good. Its usage history and reconciliation records are deleted too. Audit records stay.')} />
        <Typography.Paragraph>{t('请输入账号名确认：', 'Type the alias to confirm: ')}<Typography.Text code>{deleteFor && deleteFor.alias}</Typography.Text></Typography.Paragraph>
        <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={deleteFor ? deleteFor.alias : ''} data-testid="accounts-delete-input" />
      </Modal>
      <Modal open={!!removeFor} title={t('移出 ', 'Remove ') + (removeFor ? removeFor.alias : '') + '？'} onCancel={() => { setRemoveFor(null); setConfirmText(''); setRemoveImmediate(false); }} okText={t('确认移出', 'Remove')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, disabled: !removeFor || confirmText !== removeFor.alias, 'data-testid': 'accounts-remove-confirm' }} onOk={doRemove}>
        {removeFor && <><Select value={removeImmediate ? 'immediate' : 'seamless'} onChange={(v) => setRemoveImmediate(v === 'immediate')} style={{ width: '100%', marginBottom: 12 }} options={[
          { value: 'seamless', label: t('移除并让设备无缝换号', 'Remove and let devices switch seamlessly') },
          { value: 'immediate', label: t('移除并立刻断开', 'Remove and disconnect immediately') },
        ]} data-testid="accounts-remove-mode" />
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={removeImmediate
          ? t(`正在用它的 ${removeFor.device_count} 台设备会被收回。设备下个周期删号，本机登录令牌到期前仍可用。`, `Devices using it (${removeFor.device_count}) are reclaimed. They delete it next cycle; the local login may work until its token expires.`)
          : t(`正在用它的 ${removeFor.device_count} 台设备会在约 60 秒内尝试无缝换号。令牌从池里删除，不能恢复，再入池要重新登录。`, `Devices using it (${removeFor.device_count}) try to switch seamlessly within about 60 seconds. The pool token is deleted for good; re-adding needs a new sign-in.`)} /></>}
        <Typography.Paragraph>{t('请输入账号名确认：', 'Type the alias to confirm: ')}<Typography.Text code>{removeFor && removeFor.alias}</Typography.Text></Typography.Paragraph>
        <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={removeFor ? removeFor.alias : ''} data-testid="accounts-remove-input" />
      </Modal>
    </Page>
  );
}
