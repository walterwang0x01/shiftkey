import React, { useMemo } from 'react';
import { Row, Col, Card, Table, Tag, Button, Alert, Progress, Empty, Space, Typography, theme } from 'antd';
import { CheckCircleOutlined, PauseCircleOutlined, WarningOutlined, DesktopOutlined, LineChartOutlined } from '@ant-design/icons';
import { Page, Chart, Stat } from '../ui.jsx';
import { useLang, useDB, useDark, useWhen, fmt, regionName } from '../store.jsx';
import { dailyUsage, sum, REGIONS } from '../data.js';

const ALERTS = {
  token_invalid: ['号需重新登录', 'Needs re-login', 'error', '在「账号」页点它的「重新登录」', 'Open Accounts and click Re-login', 'accounts'],
  pool_low: ['可借号偏少', 'Few lendable accounts', 'warning', '到「账号」页入池新号', 'Add new accounts', 'accounts'],
  account_stopped: ['号到停借线', 'Account at stop line', 'warning', '等额度重置，或入池新号', 'Wait for reset or add accounts', 'accounts'],
  device_offline: ['设备长时间没续租', 'Device offline', 'warning', '到「人员和设备」页看这台机器', 'Check the device', 'people'],
  recon_diff_high: ['对账差额偏高', 'Reconciliation gap', 'warning', '到「报告」页看每号差额', 'See Reports', 'reports'],
  feishu_sync_failed: ['飞书同步失败', 'Feishu sync failed', 'error', '检查飞书应用 ID 和密钥', 'Check Feishu app ID and secret', 'sensitive'],
};

export const slotStopped = (s) => s.reading_at && s.used >= s.limit;

export default function Overview({ go, dark }) {
  const { t, lang } = useLang();
  const when = useWhen();
  const db = useDB();
  const { token } = theme.useToken();
  const accs = db.accounts;
  const stopped = accs.filter((a) => a.status === 'available' && a.slots.some(slotStopped));
  const available = accs.filter((a) => a.status === 'available' && !a.slots.some(slotStopped));
  const relogin = accs.filter((a) => a.status === 'needs_relogin');
  const online = db.devices.filter((d) => !d.revoked && d.last_report_at && Date.now() - Date.parse(d.last_report_at) < 7200000);
  const total = sum(accs, (a) => sum(a.slots, (s) => s.used));
  const daily = useMemo(() => dailyUsage(total), [total]);

  const regions = Object.keys(REGIONS).map((r) => {
    const slots = accs.flatMap((a) => a.slots.filter((s) => s.region === r && a.status !== 'disabled'));
    const used = sum(slots, (s) => s.used), limit = sum(slots, (s) => s.limit);
    return { r, slots: slots.length, free: slots.filter((s) => s.reading_at && !slotStopped(s)).length, used, limit, over: sum(slots, (s) => s.overage) };
  });
  const freeSlots = sum(regions, (x) => x.free);

  const option = {
    grid: { left: 48, right: 16, top: 24, bottom: 28 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: daily.map((d) => d.day), boundaryGap: false, axisLabel: { interval: 4 } },
    yAxis: { type: 'value', splitLine: { lineStyle: { color: dark ? '#303030' : '#f0f0f0' } } },
    series: [{ name: t('用量', 'Usage'), type: 'line', smooth: true, showSymbol: false, data: daily.map((d) => d.used), lineStyle: { color: '#1668dc', width: 2 },
      areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: 'rgba(22,104,220,.35)' }, { offset: 1, color: 'rgba(22,104,220,0)' }] } } }],
  };

  const cols = [
    { title: t('类型', 'Type'), dataIndex: 'type', render: (v) => { const a = ALERTS[v]; return <Tag color={a[2]} bordered={false}>{lang === 'zh' ? a[0] : a[1]}</Tag>; } },
    { title: t('对象', 'Target'), dataIndex: 'target' },
    { title: t('发生时间', 'When'), dataIndex: 'triggered_at', render: (v) => when(v) },
    { title: t('建议下一步', 'Next step'), dataIndex: 'type', key: 'n', responsive: ['md'], render: (v) => (lang === 'zh' ? ALERTS[v][3] : ALERTS[v][4]) },
    { title: '', key: 'op', align: 'right', render: (_, r) => (
      <Space><Button size="small" type="link" onClick={() => go(ALERTS[r.type][5])}>{t('去处理', 'Fix')}</Button>
        <Button size="small" type="link" onClick={() => { db.resolveAlert(r.id); db.notify.success(t('已标为处理', 'Marked as handled')); }}>{t('忽略', 'Dismiss')}</Button></Space>) },
  ];

  return (
    <Page title={t('总览', 'Overview')} desc={t('池子现在够不够用，有没有要处理的事', 'Is the pool big enough, and is anything waiting for you?')}>
      {freeSlots <= 4 && <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={t(`池里可借的格子只剩 ${freeSlots} 个`, `Only ${freeSlots} lendable slots left`)}
        action={<Button size="small" onClick={() => go('accounts')}>{t('去账号页', 'Open Accounts')}</Button>} />}
      <Row gutter={[16, 16]}>
        <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat title={t('可借号', 'Lendable')} value={available.length} icon={<CheckCircleOutlined />} sub={t(`共 ${accs.length} 个号`, `${accs.length} accounts in total`)} /></Col>
        <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat title={t('停借号（到线了）', 'At stop line')} value={stopped.length} tone={stopped.length ? 'warn' : ''} icon={<PauseCircleOutlined />} /></Col>
        <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat title={t('需重新登录', 'Needs re-login')} value={relogin.length} tone={relogin.length ? 'bad' : ''} icon={<WarningOutlined />} /></Col>
        <Col xs={12} md={12} xl={{ flex: '20%' }}><Stat title={t('在线设备', 'Online devices')} value={online.length} icon={<DesktopOutlined />} sub={t('2 小时内续租', 'renewed within 2 h')} /></Col>
        <Col xs={24} md={12} xl={{ flex: '20%' }}><Stat title={t('本月全池用量', 'Pool usage this month')} value={fmt(total)} icon={<LineChartOutlined />} /></Col>
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} xl={16}>
          <Card title={t('本月每日用量', 'Daily usage this month')} extra={<Typography.Text type="secondary">{t('合计', 'Total')} {fmt(total)}</Typography.Text>}>
            <Chart option={option} dark={dark} />
          </Card>
        </Col>
        <Col xs={24} xl={8}>
          <Card title={t('各区域额度', 'Quota by region')} style={{ height: '100%' }}>
            {regions.map((x) => {
              const pct = Math.round((x.used / x.limit) * 100);
              return (
                <div key={x.r} style={{ marginBottom: 20 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <b>{regionName(x.r, lang)}</b>
                    <Typography.Text type="secondary">{t('可借格', 'Lendable')} {x.free} / {x.slots}</Typography.Text>
                  </div>
                  <Progress percent={Math.min(100, pct)} status={x.over > 0 ? 'exception' : 'normal'} strokeColor={x.over > 0 ? undefined : token.colorPrimary} />
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>{fmt(x.used)} / {fmt(x.limit)}{x.over > 0 && <Typography.Text type="danger"> · {t('超额', 'Overage')} +{fmt(x.over)}</Typography.Text>}</Typography.Text>
                </div>
              );
            })}
          </Card>
        </Col>
      </Row>
      <Card title={<Space>{t('未处理告警', 'Open alerts')}{db.alerts.length > 0 && <Tag color="error" bordered={false}>{db.alerts.length}</Tag>}</Space>} style={{ marginTop: 16 }}>
        <Table size="middle" rowKey="id" dataSource={db.alerts} columns={cols} pagination={false} scroll={{ x: 560 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('现在没有要处理的事', 'Nothing to handle right now')} /> }} />
      </Card>
    </Page>
  );
}
