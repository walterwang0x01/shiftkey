import React, { useMemo, useState } from 'react';
import { Table, Tag, Button, Input, Select, Space, Progress, Dropdown, Modal, Alert, Typography, Tabs, Upload, Steps, Card, Row, Col, Popconfirm, Empty, Tooltip, theme, Segmented } from 'antd';
import {
  PlusOutlined, SearchOutlined, DownloadOutlined, MoreOutlined, TagOutlined, DeleteOutlined, RollbackOutlined, ReloadOutlined,
  DollarOutlined, InboxOutlined, CopyOutlined, UserOutlined,
} from '@ant-design/icons';
import { Page, Chart } from '../ui.jsx';
import { useLang, useDB, useWhen, fmt, regionName, downloadCsv } from '../store.jsx';
import { slotStopped } from './Overview.jsx';
import { dailyUsage, REGIONS } from '../data.js';

const pct = (s) => (s.limit > 0 ? Math.round((s.used / s.limit) * 1000) / 10 : 0);

function SlotCell({ s, region, lang, t }) {
  if (!s) return <Typography.Text type="secondary">{t('没开', 'Not enabled')}</Typography.Text>;
  if (!s.reading_at) return <Typography.Text type="secondary">{t('读不到额度', 'No reading')}</Typography.Text>;
  const over = s.overage > 0;
  const p = pct(s);
  return (
    <div style={{ minWidth: 150 }}>
      <Progress percent={Math.min(100, p)} size="small" showInfo={false} status={over ? 'exception' : p >= 95 ? 'normal' : 'normal'} strokeColor={over ? undefined : p >= 90 ? '#faad14' : undefined} />
      <div style={{ fontSize: 12 }}>
        {over ? <Typography.Text type="danger">{t('超额', 'Over')} +{fmt(s.overage)}</Typography.Text> : <span>{p}% · {t('剩', 'left')} {fmt(Math.max(0, s.limit - s.used))}</span>}
        {s.reading_stale && <Tag color="warning" bordered={false} style={{ marginLeft: 6 }}>{t('读数过期', 'Stale')}</Tag>}
      </div>
    </div>
  );
}

export function AddAccountModal({ open, onClose, onDone, relogin }) {
  const { t } = useLang();
  const db = useDB();
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const close = () => { setStep(0); onClose(); };
  const finish = () => { setBusy(true); setTimeout(() => { setBusy(false); db.notify.success(relogin ? t('已重新登录（演示）', 'Re-logged in (demo)') : t('账号已入池（演示：没有真的加号）', 'Account added (demo: nothing real)')); if (onDone) onDone(); close(); }, 900); };
  return (
    <Modal open={open} onCancel={close} title={relogin ? t('重新登录 ', 'Re-login ') + relogin.alias : t('入池新账号', 'Add account to pool')} footer={null} width={560} destroyOnClose>
      <Tabs items={[
        { key: 'web', label: t('页面登录', 'Sign in here'), children: (
          <div>
            <Steps size="small" current={step} items={[{ title: t('获取验证码', 'Get code') }, { title: t('在浏览器授权', 'Authorize') }, { title: t('完成', 'Done') }]} style={{ margin: '8px 0 20px' }} />
            {step === 0 && <Button type="primary" onClick={() => setStep(1)}>{t('开始登录', 'Start')}</Button>}
            {step === 1 && (<Space direction="vertical" style={{ width: '100%' }}>
              <Alert type="info" showIcon message={t('在新页面输入验证码：', 'Enter this code on the page that opens:')} description={<Typography.Text copyable strong style={{ fontSize: 22, letterSpacing: 3 }}>QX7K-92PD</Typography.Text>} />
              <Button type="primary" loading={busy} onClick={finish}>{t('我已授权', 'I have authorized')}</Button>
            </Space>)}
          </div>) },
        { key: 'skex', label: t('上传 .skex 文件', 'Upload .skex'), children: (
          <Upload.Dragger accept=".skex" beforeUpload={() => false} maxCount={1} onChange={(i) => i.fileList.length && finish()}>
            <p className="ant-upload-drag-icon"><InboxOutlined /></p>
            <p>{t('点击或拖拽 .skex 文件到这里', 'Click or drop a .skex file here')}</p>
          </Upload.Dragger>) },
        { key: 'cli', label: t('命令行', 'Command line'), children: (
          <div>
            <Typography.Paragraph type="secondary">{t('在已登录该账号的机器上运行（网页不收账号令牌）：', 'Run on a machine that is already signed in (the web page never sees tokens):')}</Typography.Paragraph>
            <Typography.Paragraph code copyable>sk pool push</Typography.Paragraph>
            <Typography.Paragraph type="secondary">{t('批量：', 'Bulk:')} <Typography.Text code copyable>sk pool import</Typography.Text></Typography.Paragraph>
          </div>) },
      ]} />
    </Modal>
  );
}

export default function Accounts({ go, dark, mobile }) {
  const { t, lang } = useLang();
  const when = useWhen();
  const db = useDB();
  const { token } = theme.useToken();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('all');
  const [label, setLabel] = useState('all');
  const [sel, setSel] = useState([]);
  const [add, setAdd] = useState(false);
  const [relogin, setRelogin] = useState(null);
  const [labelsFor, setLabelsFor] = useState(null);
  const [labelsVal, setLabelsVal] = useState([]);
  const [removeFor, setRemoveFor] = useState(null);
  const [confirmText, setConfirmText] = useState('');

  const STATUS = {
    available: [t('可借', 'Lendable'), 'success'], needs_relogin: [t('需重新登录', 'Needs re-login'), 'error'], disabled: [t('已停用', 'Disabled'), 'default'],
  };
  const allLabels = [...new Set(db.accounts.flatMap((a) => a.labels))];
  const rows = useMemo(() => db.accounts.filter((a) => (status === 'all' || a.status === status) && (label === 'all' || a.labels.includes(label)) && a.alias.toLowerCase().includes(q.trim().toLowerCase())), [db.accounts, q, status, label]);
  const slot = (a, r) => a.slots.find((s) => s.region === r);
  const maxDev = 3;

  // 顶部两张卡
  const slots = db.accounts.flatMap((a) => a.slots.filter((s) => s.reading_at).map((s) => ({ a, s })));
  const top = slots.slice().sort((x, y) => pct(y.s) - pct(x.s))[0];
  const worst = slots.filter((x) => x.s.overage > 0).sort((x, y) => y.s.overage - x.s.overage)[0];
  const staleCount = db.accounts.filter((a) => a.slots.some((s) => s.reading_stale)).length;

  const doReclaim = (devId, name) => { db.reclaim([devId]); db.notify.success(t(`已收回 ${name} 借的号，下次续租会换号`, `Reclaimed from ${name}; it will switch at next renewal`)); };
  const doRemove = () => { db.removeAccounts([removeFor.account_id]); db.notify.success(t(`已移出 ${removeFor.alias}`, `Removed ${removeFor.alias}`)); setRemoveFor(null); setConfirmText(''); setSel((s) => s.filter((x) => x !== removeFor.account_id)); };

  const columns = [
    { title: t('账号', 'Account'), dataIndex: 'alias', sorter: (a, b) => a.alias.localeCompare(b.alias), width: 170, fixed: mobile ? undefined : 'left', render: (v, a) => (
      <div><b style={{ whiteSpace: 'nowrap' }}>{v}</b>
        <div style={{ marginTop: 2 }}>
          {a.labels.map((l) => <Tag key={l} bordered={false}>{l}</Tag>)}
          {a.allow_overage && <Tag color="warning" bordered={false}>{t('允许超额', 'Overage on')}</Tag>}
        </div></div>) },
    { title: t('状态', 'Status'), dataIndex: 'status', width: 120, sorter: (a, b) => a.status.localeCompare(b.status), render: (v, a) => {
      const stopped = v === 'available' && a.slots.some(slotStopped);
      return stopped ? <Tag color="error">{t('停借', 'Stopped')}</Tag> : <Tag color={STATUS[v][1]}>{STATUS[v][0]}</Tag>; } },
    ...Object.keys(REGIONS).map((r) => ({ title: regionName(r, lang), key: r, width: 190,
      sorter: (a, b) => (slot(a, r) ? pct(slot(a, r)) : -1) - (slot(b, r) ? pct(slot(b, r)) : -1), render: (_, a) => <SlotCell s={slot(a, r)} region={r} lang={lang} t={t} /> })),
    { title: t('设备', 'Devices'), key: 'dev', width: 90, sorter: (a, b) => db.usersOf(a.account_id).length - db.usersOf(b.account_id).length, render: (_, a) => {
      const n = db.usersOf(a.account_id).length; return <span>{n} / {maxDev}{n >= maxDev && <Tag color="warning" bordered={false} style={{ marginLeft: 4 }}>{t('已满', 'Full')}</Tag>}</span>; } },
    { title: t('最后被借', 'Last borrowed'), dataIndex: 'last_borrowed', width: 120, sorter: (a, b) => Date.parse(a.last_borrowed || 0) - Date.parse(b.last_borrowed || 0), render: (v) => when(v, t('从未', 'Never')) },
    { title: '', key: 'op', width: 64, fixed: mobile ? undefined : 'right', render: (_, a) => (
      <Dropdown trigger={['click']} menu={{ items: [
        { key: 'labels', icon: <TagOutlined />, label: t('改标签', 'Edit labels') },
        a.status === 'needs_relogin' && { key: 'relogin', icon: <ReloadOutlined />, label: t('重新登录', 'Re-login') },
        { key: 'overage', icon: <DollarOutlined />, label: a.allow_overage ? t('关闭超额', 'Turn off overage') : t('允许超额', 'Allow overage') },
        { type: 'divider' },
        { key: 'remove', icon: <DeleteOutlined />, danger: true, label: t('移出号池', 'Remove from pool') },
      ].filter(Boolean), onClick: ({ key }) => {
        if (key === 'labels') { setLabelsFor(a); setLabelsVal(a.labels); }
        if (key === 'relogin') setRelogin(a);
        if (key === 'overage') {
          if (a.allow_overage) { db.setOverage([a.account_id], false); db.notify.success(t('已关闭超额', 'Overage turned off')); }
          else Modal.confirm({ title: t(`允许 ${a.alias} 借进付费超额？`, `Allow paid overage on ${a.alias}?`), content: t('会产生真实费用。这里只改号池的借出规则，不改 Kiro 侧设置；每月重置日自动关回。', 'This costs real money. It only changes pool lending rules, not Kiro-side settings; it turns off again on the monthly reset.'), okText: t('允许', 'Allow'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true },
            onOk: () => { db.setOverage([a.account_id], true); db.notify.success(t('已允许超额', 'Overage allowed')); } });
        }
        if (key === 'remove') setRemoveFor(a);
      } }}><Button type="text" icon={<MoreOutlined />} aria-label="more" /></Dropdown>) },
  ];

  const expanded = (a) => {
    const users = db.usersOf(a.account_id);
    const data = dailyUsage(a.slots.reduce((t0, s) => t0 + s.used, 0), 14);
    return (
      <Row gutter={[24, 12]}>
        <Col xs={24} md={12}>
          <Typography.Text strong>{t('现在谁在借', 'Current borrowers')}</Typography.Text>
          {users.length === 0 ? <div><Typography.Text type="secondary">{t('没人在用', 'Nobody is using it')}</Typography.Text></div> : users.map((d) => (
            <div key={d.device_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '6px 0' }}>
              <span><UserOutlined /> {db.personName(d.person_id)} · {d.name} <Tag bordered={false}>{regionName(d.lease.region, lang)}</Tag></span>
              <Popconfirm title={t('强制收回？', 'Force reclaim?')} description={t('这台设备下次续租时会换号。', 'The device will switch accounts at its next renewal.')} okText={t('收回', 'Reclaim')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }} onConfirm={() => doReclaim(d.device_id, d.name)}>
                <Button size="small" icon={<RollbackOutlined />}>{t('收回', 'Reclaim')}</Button>
              </Popconfirm>
            </div>))}
        </Col>
        <Col xs={24} md={12}>
          <Typography.Text strong>{t('近 14 天用量', 'Last 14 days')}</Typography.Text>
          <Chart dark={dark} height={120} option={{ grid: { left: 36, right: 8, top: 8, bottom: 20 }, tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: data.map((d) => d.day), axisLabel: { interval: 3 } }, yAxis: { type: 'value', splitNumber: 2, splitLine: { lineStyle: { color: dark ? '#303030' : '#f0f0f0' } } }, series: [{ type: 'bar', data: data.map((d) => d.used), itemStyle: { color: '#1668dc', borderRadius: [3, 3, 0, 0] } }] }} />
        </Col>
      </Row>
    );
  };

  const exportCsv = (list) => {
    downloadCsv('accounts.csv', ['alias', 'status', 'labels', ...Object.keys(REGIONS).map((r) => r + '_used'), 'devices'],
      list.map((a) => [a.alias, a.status, a.labels.join('|'), ...Object.keys(REGIONS).map((r) => (slot(a, r) ? slot(a, r).used : '')), db.usersOf(a.account_id).length]));
    db.notify.success(t(`已导出 ${list.length} 个账号`, `Exported ${list.length} accounts`));
  };
  const picked = db.accounts.filter((a) => sel.includes(a.account_id));
  const batchRemove = () => Modal.confirm({ title: t(`移出选中的 ${picked.length} 个账号？`, `Remove ${picked.length} selected accounts?`), content: t('正在用它们的设备会被收回。令牌从池里删除，不能恢复。', 'Devices using them are reclaimed. Tokens are deleted and cannot be restored.'), okText: t('确认移出', 'Remove'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true },
    onOk: () => { db.removeAccounts(sel); db.notify.success(t(`已移出 ${sel.length} 个`, `Removed ${sel.length}`)); setSel([]); } });
  const batchReclaim = () => {
    const ids = picked.flatMap((a) => db.usersOf(a.account_id).map((d) => d.device_id));
    Modal.confirm({ title: t(`收回 ${ids.length} 台设备借的号？`, `Reclaim from ${ids.length} devices?`), content: t('这些设备下次续租时换号。', 'They switch at next renewal.'), okText: t('收回', 'Reclaim'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true },
      onOk: () => { db.reclaim(ids); db.notify.success(t(`已收回 ${ids.length} 台`, `Reclaimed ${ids.length}`)); setSel([]); } });
  };
  const bigCard = (x, title, over) => x && (
    <Card size="small"><div style={{ display: 'flex', gap: 16, alignItems: 'center' }}>
      <Progress type="circle" size={72} percent={Math.min(100, pct(x.s))} status={over ? 'exception' : 'normal'} />
      <div>
        <Typography.Text type="secondary">{title} · {regionName(x.s.region, lang)}</Typography.Text>
        <div style={{ fontWeight: 600, fontSize: 16 }}>{x.a.alias}</div>
        <Typography.Text type={over ? 'danger' : 'secondary'}>{over ? `${t('超额', 'Overage')} +${fmt(x.s.overage)}` : `${t('已用', 'Used')} ${fmt(x.s.used)} / ${fmt(x.s.limit)}`}</Typography.Text>
      </div></div></Card>
  );

  return (
    <Page title={t('账号', 'Accounts')} desc={t('池里每个号、每个区域各自的额度，谁在用', 'Quota of every account per region, and who is using it')}
      extra={<><Button icon={<DownloadOutlined />} onClick={() => exportCsv(rows)}>{t('导出 CSV', 'Export CSV')}</Button><Button type="primary" icon={<PlusOutlined />} onClick={() => setAdd(true)}>{t('入池新账号', 'Add account')}</Button></>}>
      {(staleCount > 0 || slots.some((x) => x.s.overage > 0)) && (
        <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={[
          slots.filter((x) => x.s.overage > 0).length ? t(`超额 ${slots.filter((x) => x.s.overage > 0).length} 格`, `${slots.filter((x) => x.s.overage > 0).length} slot(s) over quota`) : '',
          staleCount ? t(`${staleCount} 个号读数已过期（超过 2 小时）`, `${staleCount} account(s) have stale readings (> 2 h)`) : ''].filter(Boolean).join(' · ')} />)}
      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={24} md={12}>{bigCard(top, t('用得最多的号', 'Most used'), false)}</Col>
        <Col xs={24} md={12}>{bigCard(worst, t('超额最多', 'Most overage'), true)}</Col>
      </Row>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索账号名', 'Search alias')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} />
          <Select value={status} onChange={setStatus} style={{ width: 150 }} options={[{ value: 'all', label: t('全部状态', 'All statuses') }, ...Object.entries(STATUS).map(([v, s]) => ({ value: v, label: s[0] }))]} />
          <Select value={label} onChange={setLabel} style={{ width: 140 }} options={[{ value: 'all', label: t('全部标签', 'All labels') }, ...allLabels.map((l) => ({ value: l, label: l }))]} />
        </Space>
        {sel.length > 0 && (
          <Alert style={{ marginBottom: 12 }} type="info" message={
            <Space wrap><span>{t(`已选 ${sel.length} 个`, `${sel.length} selected`)}</span>
              <Button size="small" onClick={() => { db.setOverage(sel, false); db.notify.success(t('已关闭超额', 'Overage off')); }}>{t('关闭超额', 'Overage off')}</Button>
              <Button size="small" onClick={batchReclaim}>{t('收回借出的号', 'Reclaim leases')}</Button>
              <Button size="small" onClick={() => exportCsv(picked)}>{t('导出所选', 'Export selected')}</Button>
              <Button size="small" danger onClick={batchRemove}>{t('移出', 'Remove')}</Button>
              <Button size="small" type="link" onClick={() => setSel([])}>{t('取消选择', 'Clear')}</Button></Space>} />)}
        <Table rowKey="account_id" size="middle" dataSource={rows} columns={columns} scroll={{ x: 900 }}
          rowSelection={{ selectedRowKeys: sel, onChange: setSel }} expandable={{ expandedRowRender: expanded }}
          pagination={{ pageSize: 8, showSizeChanger: true, pageSizeOptions: [8, 20, 50], showTotal: (n) => t(`共 ${n} 个`, `${n} total`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={q || status !== 'all' || label !== 'all' ? t('没有符合条件的账号', 'No matching accounts') : t('池里还没有账号', 'No accounts yet')}>{db.accounts.length === 0 && <Button type="primary" onClick={() => setAdd(true)}>{t('入池新账号', 'Add account')}</Button>}</Empty> }} />
      </Card>

      <AddAccountModal open={add} onClose={() => setAdd(false)} />
      <AddAccountModal open={!!relogin} relogin={relogin} onClose={() => setRelogin(null)} onDone={() => db.relogin(relogin.account_id)} />
      <Modal open={!!labelsFor} title={t('改标签 · ', 'Edit labels · ') + (labelsFor?.alias || '')} onCancel={() => setLabelsFor(null)} okText={t('保存', 'Save')} cancelText={t('取消', 'Cancel')}
        onOk={() => { db.setLabels(labelsFor.account_id, labelsVal); db.notify.success(t('标签已保存', 'Labels saved')); setLabelsFor(null); }}>
        <Select mode="tags" style={{ width: '100%' }} value={labelsVal} onChange={setLabelsVal} placeholder={t('输入后回车', 'Type and press Enter')} tokenSeparators={[',', '，']} />
      </Modal>
      <Modal open={!!removeFor} title={t('移出 ', 'Remove ') + (removeFor?.alias || '') + '？'} onCancel={() => { setRemoveFor(null); setConfirmText(''); }} okText={t('确认移出', 'Remove')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true, disabled: confirmText !== removeFor?.alias }} onOk={doRemove}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t(`正在用它的 ${removeFor ? db.usersOf(removeFor.account_id).length : 0} 台设备会被收回。令牌从池里删除，不能恢复，再入池要重新 push。`, `Devices using it (${removeFor ? db.usersOf(removeFor.account_id).length : 0}) are reclaimed. The token is deleted for good; re-adding needs another push.`)} />
        <Typography.Paragraph>{t('请输入账号名确认：', 'Type the alias to confirm: ')}<Typography.Text code>{removeFor?.alias}</Typography.Text></Typography.Paragraph>
        <Input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder={removeFor?.alias} />
      </Modal>
    </Page>
  );
}

