import React, { useMemo, useState } from 'react';
import { Table, Tag, Button, Input, Select, Space, Progress, Dropdown, Modal, Alert, Typography, Card, Row, Col, Empty, Tooltip, App as AntApp } from 'antd';
import { PlusOutlined, SearchOutlined, DownloadOutlined, MoreOutlined, TagOutlined, DeleteOutlined, CloseCircleOutlined, ReloadOutlined, SyncOutlined, DollarOutlined, UserOutlined, RollbackOutlined } from '@ant-design/icons';
import { api, fetchAll } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import AddAccountModal from '../components/AddAccount.jsx';
import { fmt, pctOf, regionName, ago, labelsValid, noReading } from '../lib/format.js';

const BASE = '/api/v1/admin/accounts/';

function SlotCell({ s, t, unread }) {
  if (!s) return <Typography.Text type="secondary">{unread ? t('还没读到', 'Not read yet') : t('没开', 'Not enabled')}</Typography.Text>;
  if (!s.reading_at) return <Typography.Text type="secondary">{t('读不到额度', 'No reading')}</Typography.Text>;
  const over = s.overage > 0;
  const p = pctOf(s);
  return (
    <div style={{ minWidth: 150 }} data-testid={'accounts-slot-' + (s.region || 'none')}>
      <Progress percent={Math.min(100, p)} size="small" showInfo={false} status={over ? 'exception' : 'normal'} strokeColor={over ? undefined : p >= 90 ? '#faad14' : undefined} />
      <div style={{ fontSize: 12 }}>
        {over ? <Typography.Text type="danger">{t('超额', 'Over')} +{fmt(s.overage)}</Typography.Text> : <span>{p}% · {t('剩', 'left')} {fmt(Math.max(0, s.limit - s.used))}</span>}
        {s.reading_stale && <Tag color="warning" bordered={false} style={{ marginLeft: 6 }}>{t('读数过期', 'Stale')}</Tag>}
      </div>
      {!s.lendable && <Tag color={s.block_reason === 'stop_line' || s.block_reason === 'needs_relogin' ? 'error' : 'warning'} bordered={false}>{t('不借：', 'Not lent: ') + s.why_text}</Tag>}
    </div>
  );
}

export default function Accounts() {
  const { t, lang, mobile, isAdmin } = useApp();
  const { message, modal } = AntApp.useApp();
  const list = useLoad(() => fetchAll('/api/v1/web/accounts'), []);
  const all = list.data || [];
  const items = useMemo(() => all.filter((a) => !a.removed), [all]);   // 已移出的号默认不进摘要和列表
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const [label, setLabel] = useState('all');
  const [add, setAdd] = useState(false);
  const [relogin, setRelogin] = useState(null);
  const [labelsFor, setLabelsFor] = useState(null);
  const [labelsVal, setLabelsVal] = useState([]);
  const [removeFor, setRemoveFor] = useState(null);
  const [confirmText, setConfirmText] = useState('');
  const [deleteFor, setDeleteFor] = useState(null);
  const [reading, setReading] = useState(false);

  const STATUS = { available: [t('可借', 'Lendable'), 'success'], needs_relogin: [t('需重新登录', 'Needs re-login'), 'error'], disabled: [t('已停用', 'Disabled'), 'default'], partial: [t('部分停借', 'Partly stopped'), 'warning'], removed: [t('已移出', 'Removed'), 'default'] };
  // 借号按区域停：每个已开的区域各算各的（后端 lend_state 按「号 + 区域」的槽判断）。全停才算整行停借，停了一部分算「部分停借」
  const openSlots = (a) => a.slots.filter((s) => s.region || s.reading_at);
  const stoppedSlots = (a) => openSlots(a).filter((s) => s.block_reason === 'stop_line');
  const partlyStopped = (a) => a.status === 'available' && stoppedSlots(a).length > 0 && stoppedSlots(a).length < openSlots(a).length;
  const stOf = (a) => (a.removed ? 'removed' : partlyStopped(a) ? 'partial' : a.status);
  const allLabels = [...new Set(items.flatMap((a) => a.labels))];
  // 区域为空的旧数据：有读数才占一列；没读数的在账号名下写「额度未读到」
  const regions = useMemo(() => [...new Set(items.flatMap((a) => a.slots.filter((s) => s.region || s.reading_at).map((s) => s.region)))]
    .sort((x, y) => (x === '') - (y === '') || (y === 'us-east-1') - (x === 'us-east-1') || x.localeCompare(y)), [items]);
  const rows = useMemo(() => (status === 'removed' ? all : items).filter((a) => (status === 'all' || stOf(a) === status) && (label === 'all' || a.labels.includes(label))
    && a.alias.toLowerCase().includes(q.trim().toLowerCase())), [all, items, q, status, label]);
  const slot = (a, r) => a.slots.find((s) => s.region === r);

  // 顶部摘要和两张大卡
  const slots = items.flatMap((a) => a.slots.filter((s) => s.reading_at).map((s) => ({ a, s })));
  const top = slots.slice().sort((x, y) => pctOf(y.s) - pctOf(x.s))[0];
  const worst = slots.filter((x) => x.s.overage > 0).sort((x, y) => y.s.overage - x.s.overage)[0];
  const overCount = slots.filter((x) => x.s.overage > 0).length;
  const staleCount = items.filter((a) => a.slots.some((s) => s.reading_stale)).length;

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
    if (await act(() => api(BASE + encodeURIComponent(a.account_id) + '/remove', { method: 'POST' }), t(`已移出 ${a.alias}`, `Removed ${a.alias}`))) { setRemoveFor(null); setConfirmText(''); }
  };

  const columns = [
    { title: t('账号', 'Account'), dataIndex: 'alias', sorter: (a, b) => a.alias.localeCompare(b.alias), width: 170, fixed: mobile ? undefined : 'left', render: (v, a) => (
      <div><b style={{ whiteSpace: 'nowrap' }}>{v}</b>
        <div style={{ marginTop: 2 }}>
          {a.labels.map((l) => <Tag key={l} bordered={false}>{l}</Tag>)}
          {a.allow_overage && <Tag color="warning" bordered={false}>{t('允许超额', 'Overage on')}</Tag>}
          {a.in_review && <Tag color="warning" bordered={false}>{t('闲置复核', 'Idle review')}</Tag>}
          {!a.removed && a.slots.some((s) => !s.region && !s.reading_at) && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('额度未读到', 'Quota not read yet')}</Typography.Text>}
        </div></div>) },
    { title: t('状态', 'Status'), dataIndex: 'status', width: 120, sorter: (a, b) => stOf(a).localeCompare(stOf(b)), render: (v, a) => {
      if (a.removed) return <Tag>{STATUS.removed[0]}</Tag>;
      if (partlyStopped(a)) return <Tooltip title={t('停借的区域：', 'Stopped regions: ') + stoppedSlots(a).map((s) => regionName(s.region, lang)).join('、')}><Tag color="orange" data-testid={'accounts-partial-' + a.account_id}>{STATUS.partial[0]}</Tag></Tooltip>;
      const stopped = v === 'available' && stoppedSlots(a).length > 0;
      const st = STATUS[v] || [v, 'default'];
      return stopped ? <Tag color="error">{t('停借', 'Stopped')}</Tag> : <Tag color={st[1]}>{st[0]}</Tag>; } },
    ...regions.map((r) => ({ title: regionName(r, lang), key: 'r-' + r, width: 200,
      sorter: (a, b) => (slot(a, r) ? pctOf(slot(a, r)) : -1) - (slot(b, r) ? pctOf(slot(b, r)) : -1), render: (_, a) => <SlotCell s={slot(a, r)} t={t} unread={noReading(a)} /> })),
    { title: t('设备', 'Devices'), key: 'dev', width: 100, sorter: (a, b) => a.device_count - b.device_count, render: (_, a) => (
      <span data-testid={'accounts-lend-' + a.account_id}>{a.device_count} / {a.max_devices}{a.why === 'devices_full' && <Tag color="warning" bordered={false} style={{ marginLeft: 4 }}>{t('已满', 'Full')}</Tag>}</span>) },
    { title: t('上次借出', 'Last lent out'), dataIndex: 'last_borrowed_at', width: 120, sorter: (a, b) => Date.parse(a.last_borrowed_at || 0) - Date.parse(b.last_borrowed_at || 0), render: (v) => <Tooltip title={t('上次把这个号借给设备的时间，不代表现在还在借', 'When this account was last lent to a device. It does not mean it is still lent')}><span>{ago(v, lang, t('从未', 'Never'))}</span></Tooltip> },
    ...(isAdmin ? [{ title: '', key: 'op', width: 64, fixed: mobile ? undefined : 'right', render: (_, a) => (
      <Dropdown trigger={['click']} menu={{ items: a.removed ? [
        { key: 'delete', icon: <CloseCircleOutlined />, danger: true, label: t('彻底删除', 'Delete for good') },
      ] : [
        { key: 'labels', icon: <TagOutlined />, label: t('改标签', 'Edit labels') },
        a.status === 'needs_relogin' && { key: 'relogin', icon: <ReloadOutlined />, label: t('重新登录', 'Re-login') },
        a.status === 'available' && { key: 'read', icon: <SyncOutlined />, label: t('读一次额度', 'Read quota once') },
        { key: 'overage', icon: <DollarOutlined />, label: a.allow_overage ? t('关闭超额', 'Turn off overage') : t('允许超额', 'Allow overage') },
        { type: 'divider' },
        { key: 'remove', icon: <DeleteOutlined />, danger: true, label: t('移出号池', 'Remove from pool') },
      ].filter(Boolean), onClick: ({ key }) => {
        if (key === 'labels') { setLabelsFor(a); setLabelsVal(a.labels); }
        if (key === 'relogin') setRelogin(a);
        if (key === 'read') refresh(a.account_id);
        if (key === 'overage') askOverage(a);
        if (key === 'remove') setRemoveFor(a);
        if (key === 'delete') setDeleteFor(a);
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

  const bigCard = (x, title, over, id) => x && (
    <Card size="small" data-testid={id}><div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
      <Progress type="circle" size={72} percent={Math.min(100, pctOf(x.s))} status={over ? 'exception' : 'normal'} />
      <div>
        <Typography.Text type="secondary">{title} · {regionName(x.s.region, lang)}</Typography.Text>
        <div style={{ fontWeight: 600, fontSize: 16 }}>{x.a.alias}{x.s.users.length > 0 && <Tag color="blue" bordered={false} style={{ marginLeft: 8 }}>{t(`${x.s.users.length} 人在用`, `${x.s.users.length} in use`)}</Tag>}</div>
        <Typography.Text type={over ? 'danger' : 'secondary'}>{over ? `${t('超额', 'Overage')} +${fmt(x.s.overage)}` : `${t('已用', 'Used')} ${fmt(x.s.used)} / ${fmt(x.s.limit)}`}</Typography.Text>
      </div></div></Card>
  );

  const filtered = q || status !== 'all' || label !== 'all';
  return (
    <Page title={t('账号', 'Accounts')} desc={t('池里每个号、每个区域各自的额度，谁在用', 'Quota of every account per region, and who is using it')}
      loading={list.loading && !list.data} error={list.error} onRetry={list.reload}
      extra={<>
        <Pending icon={<DownloadOutlined />} need={t('导出 CSV 的接口（数据量大时要后端导出）', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>
        {isAdmin && <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdd(true)} data-testid="accounts-add-button">{t('入池新账号', 'Add account')}</Button>}
      </>}>
      {(staleCount > 0 || overCount > 0) && (
        <Alert type="warning" showIcon style={{ marginBottom: 16 }} data-testid="accounts-summary" message={[
          overCount ? t(`超额 ${overCount} 格`, `${overCount} slot(s) over quota`) : '',
          staleCount ? t(`${staleCount} 个号读数已过期（超过 2 小时）`, `${staleCount} account(s) have stale readings (> 2 h)`) : ''].filter(Boolean).join(' · ')} />)}
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} md={12}>{bigCard(top, t('用得最多的号', 'Most used'), false, 'accounts-big-top')}</Col>
        <Col xs={24} md={12}>{bigCard(worst, t('超额最多', 'Most overage'), true, 'accounts-big-over')}</Col>
      </Row>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索账号名', 'Search alias')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} data-testid="accounts-search" />
          <Select value={status} onChange={setStatus} style={{ width: 150 }} options={[{ value: 'all', label: t('全部状态', 'All statuses') }, ...Object.entries(STATUS).map(([v, s]) => ({ value: v, label: s[0] }))]} />
          <Select value={label} onChange={setLabel} style={{ width: 140 }} options={[{ value: 'all', label: t('全部标签', 'All labels') }, ...allLabels.map((l) => ({ value: l, label: l }))]} />
          <Pending need={t('批量操作的接口（现在一次只能改一个号）', 'bulk-action endpoints (today one account at a time)')}>{t('批量操作', 'Bulk actions')}</Pending>
          <Button icon={<ReloadOutlined />} loading={reading} onClick={() => refresh()} data-testid="accounts-refresh">{t('刷新', 'Refresh')}</Button>
        </Space>
        <Table rowKey="account_id" size="middle" dataSource={rows} columns={columns} scroll={{ x: 900 }} data-testid="accounts-table"
          expandable={{ expandedRowRender: expanded }} loading={list.loading}
          onRow={(a) => ({ 'data-testid': 'accounts-row-' + a.account_id })}
          pagination={{ pageSize: 8, showSizeChanger: true, pageSizeOptions: [8, 20, 50], showTotal: (n) => t(`共 ${n} 个`, `${n} total`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={filtered ? t('没有符合条件的账号', 'No matching accounts') : t('池里还没有账号', 'No accounts yet')}>
            {items.length === 0 && isAdmin && <Button type="primary" onClick={() => setAdd(true)} data-testid="accounts-empty-add">{t('入池新账号', 'Add account')}</Button>}</Empty> }} />
      </Card>

      <AddAccountModal open={add} onClose={() => setAdd(false)} onDone={list.reload} />
      <AddAccountModal open={!!relogin} relogin={relogin} onClose={() => setRelogin(null)} onDone={list.reload} />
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
      <Modal open={!!removeFor} title={t('移出 ', 'Remove ') + (removeFor ? removeFor.alias : '') + '？'} onCancel={() => { setRemoveFor(null); setConfirmText(''); }} okText={t('确认移出', 'Remove')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, disabled: !removeFor || confirmText !== removeFor.alias, 'data-testid': 'accounts-remove-confirm' }} onOk={doRemove}>
        {removeFor && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t(`正在用它的 ${removeFor.device_count} 台设备会被收回，下次续租时换号。令牌从池里删除，不能恢复，再入池要重新登录。账号会先留在「已移出」里，可在那里彻底删除。`, `Devices using it (${removeFor.device_count}) are reclaimed and switch at the next renewal. The token is deleted for good; re-adding needs a new sign-in. The row stays under "Removed", where you can delete it for good.`)} />}
        <Typography.Paragraph>{t('请输入账号名确认：', 'Type the alias to confirm: ')}<Typography.Text code>{removeFor && removeFor.alias}</Typography.Text></Typography.Paragraph>
        <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={removeFor ? removeFor.alias : ''} data-testid="accounts-remove-input" />
      </Modal>
    </Page>
  );
}
