import React, { useEffect, useMemo, useState } from 'react';
import { Row, Col, Card, Table, Tag, Button, Alert, Progress, Empty, Space, Typography, List, theme } from 'antd';
import { CheckCircleOutlined, PauseCircleOutlined, WarningOutlined, DesktopOutlined, LineChartOutlined } from '@ant-design/icons';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Stat, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { fmt, regionName, ago, alertMeta } from '../lib/format.js';
import { beijingToday, dailyUpToToday, hasUsage, alertTargetText, usageCaption, overageText, tourLinkText, dailyEmptyText } from '../lib/overview.js';
import { dailyAxes, todayMark } from '../lib/trend.js';

// 图表库按需下载，和报告页是同一份
const Chart = React.lazy(() => import('../Chart.jsx'));

// 第一次登录的引导：关掉后记在服务端（按人），不再弹
const ADMIN_STEPS = [
  ['入池第一个号', 'Add the first account', '到「账号」页点「入池新账号」，用页面登录、上传 .skex 或在电脑上运行 sk pool push。', 'Open Accounts and click "Add account": sign in on the page, upload a .skex file, or run sk pool push.', 'accounts'],
  ['设池默认值', 'Set the pool default', '到「自动切换设置」页定好自动切换、阈值、固定用量线。', 'Open Auto-switch and set auto-switch, the threshold and the fixed line.', 'device-settings'],
  ['让人和服务器加入', 'Let people and servers join', '成员在自己电脑上运行 sk pool join；服务器到「服务器」页生成一次性命令，回来批准。', 'Members run sk pool join; for servers, make a one-time command in Servers and approve it here.', 'servers'],
  ['回总览看有没有要处理的事', 'Check Overview for open alerts', '告警写着下一步点哪里；用量和对账在「报告」页。', 'Each alert says what to do next. Usage and reconciliation are in Reports.', 'overview'],
];
const READ_STEPS = [
  ['看总览', 'Overview', '池子够不够用、有没有告警。', 'Is the pool big enough, any alerts?', 'overview'],
  ['看账号', 'Accounts', '每个号每个区域的额度，谁在用。', 'Quota per account and region, and who uses it.', 'accounts'],
  ['看人员和设备', 'People & devices', '谁借着哪个号，本月用了多少。', 'Who holds which account, and the usage this month.', 'people'],
  ['看报告和审计', 'Reports and audit', '按月用量、对账差额，以及谁改了什么。', 'Monthly usage, reconciliation gaps, and who changed what.', 'reports'],
];

function Tour() {
  const { t, lang, isAdmin, go } = useApp();
  const [show, setShow] = useState(false);
  useEffect(() => { api('/api/v1/web/tour').then((d) => setShow(!d.done), () => {}); }, []);
  if (!show) return null;
  const steps = isAdmin ? ADMIN_STEPS : READ_STEPS;
  const close = async () => {
    try { await api('/api/v1/web/tour', { method: 'PUT', body: { done: true } }); } catch (e) { /* 记不上也先关掉，下次再问 */ }
    setShow(false);
  };
  return (
    <Card size="small" style={{ marginBottom: 16 }} data-testid="tour" title={t('第一次用？四步走一遍', 'First time here? Four steps')}
      extra={<Button size="small" data-testid="tour-close" onClick={close}>{t('我知道了，不再显示', 'Got it, hide this')}</Button>}>
      <List size="small" dataSource={steps} renderItem={([zh, en, zt, et, to], i) => (
        <List.Item actions={[<a key="go" data-testid={'tour-go-' + to} onClick={() => go(to)}>{tourLinkText(to, lang)}</a>]}>
          <span><b>{i + 1}. {t(zh, en)}：</b>{t(zt, et)}</span>
        </List.Item>
      )} />
    </Card>
  );
}

export default function Overview() {
  const { t, lang, go, isAdmin, overview, dark } = useApp();
  const { token } = theme.useToken();
  const d = overview.data;
  const regions = d ? d.regions : [];
  const freeSlots = regions.reduce((s, r) => s + r.available_slots, 0);
  const totalSlots = regions.reduce((s, r) => s + r.total_slots, 0);
  const hasSnap = d && d.month_usage_snapshot != null;
  const usage = d ? { value: hasSnap ? d.month_usage_snapshot : d.month_usage_total, cap: usageCaption(hasSnap ? 'snapshot' : 'reported', d.month_usage_total, fmt, lang) } : { cap: {} };

  // 每日用量：和报告页同一个接口（默认本月，北京时间），今天以后的日子不画点
  const trend = useLoad(() => api('/api/v1/web/reports/trend'), []);
  const pts = useMemo(() => (trend.data ? dailyUpToToday(trend.data.daily, beijingToday(Date.now())) : []), [trend.data]);
  const line = useMemo(() => {
    if (!pts.length) return null;
    const ax = dailyAxes(pts);
    const mark = trend.data ? todayMark(pts, trend.data.today, trend.data.as_of, lang) : null;
    const markPoint = mark ? { symbol: 'circle', symbolSize: 8, itemStyle: { color: '#fa8c16' }, label: { show: true, position: 'top', color: dark ? '#ccc' : '#555', formatter: mark.text }, data: [{ coord: [mark.idx, mark.value] }] } : undefined;
    const grid = dark ? '#303030' : '#f0f0f0';
    return { grid: { left: 50, right: 24, top: 12, bottom: 24 }, tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: ax.days, boundaryGap: false }, yAxis: { type: 'value', splitLine: { lineStyle: { color: grid } } },
      series: [{ type: 'line', data: ax.values, symbol: 'circle', symbolSize: 4, itemStyle: { color: '#1668dc' }, areaStyle: { opacity: 0.08 }, markPoint }] };
  }, [pts, dark, lang, trend.data]);

  const cols = [
    { title: t('类型', 'Type'), dataIndex: 'type', render: (v) => { const a = alertMeta(v); return <Tag color={a[2]} bordered={false}>{lang === 'zh' ? a[0] : a[1]}</Tag>; } },
    { title: t('对象', 'Target'), dataIndex: 'target', render: (_, r) => alertTargetText(r, lang) },
    { title: t('发生时间', 'When'), dataIndex: 'triggered_at', render: (v) => ago(v, lang) },
    { title: t('建议下一步', 'Next step'), key: 'n', responsive: ['md'], render: (_, r) => { const a = alertMeta(r.type); return lang === 'zh' ? a[3] : a[4]; } },
    { title: '', key: 'op', align: 'right', render: (_, r) => (
      <Space>
        <Button size="small" type="link" data-testid={'alert-fix-' + r.type} onClick={() => go(alertMeta(r.type)[5])}>{t('去处理', 'Fix')}</Button>
        <Pending size="small" type="link" need={t('忽略告警的接口（现在处理好原因后告警自己消失）', 'an endpoint to dismiss an alert (today an alert clears once the cause is fixed)')}>{t('忽略', 'Dismiss')}</Pending>
      </Space>) },
  ];

  return (
    <Page title={t('总览', 'Overview')} desc={t('池子现在够不够用，有没有要处理的事', 'Is the pool big enough, and is anything waiting for you?')}
      loading={overview.loading && !d} error={overview.error} onRetry={overview.reload}>
      {d && (<>
        <Tour />
        {totalSlots === 0 && (
          <Alert type="info" showIcon style={{ marginBottom: 16 }} data-testid="overview-empty"
            message={t('池里还没有账号', 'No accounts in the pool yet')} description={t('先入池一个号，设备才有号可借。', 'Add an account first, so devices have something to borrow.')}
            action={isAdmin && <Button type="primary" data-testid="overview-go-accounts" onClick={() => go('accounts')}>{t('去「账号」页入池', 'Add accounts')}</Button>} />
        )}
        {totalSlots > 0 && freeSlots <= 4 && (
          <Alert type="warning" showIcon style={{ marginBottom: 16 }} data-testid="overview-low"
            message={t(`池里可借的格子只剩 ${freeSlots} 个`, `Only ${freeSlots} lendable slots left`)}
            action={<Button size="small" onClick={() => go('accounts')}>{t('去账号页', 'Open Accounts')}</Button>} />
        )}
        <Row gutter={[16, 16]}>
          <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat testid="overview-available" title={t('可借号', 'Lendable')} value={fmt(d.available_accounts)} icon={<CheckCircleOutlined />} sub={t('现在能借出', 'can be lent now')} /></Col>
          <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat testid="overview-stopped" title={t('停借号（到线了）', 'At stop line')} value={fmt(d.stopped_accounts)} tone={d.stopped_accounts ? 'warn' : ''} icon={<PauseCircleOutlined />} sub={t('等额度重置', 'wait for reset')} /></Col>
          <Col xs={12} md={8} xl={{ flex: '20%' }}><Stat testid="overview-relogin" title={t('需重新登录', 'Needs re-login')} value={fmt(d.needs_relogin_accounts)} tone={d.needs_relogin_accounts ? 'bad' : ''} icon={<WarningOutlined />} sub={t('到账号页重登', 'sign in again')} /></Col>
          <Col xs={12} md={12} xl={{ flex: '20%' }}><Stat testid="overview-devices" title={t('在线设备', 'Online devices')} value={fmt(d.online_devices)} icon={<DesktopOutlined />} sub={t('2 小时内续租', 'renewed within 2 h')} /></Col>
          <Col xs={24} md={12} xl={{ flex: '20%' }}><Stat testid="overview-usage" title={t('本月全池用量', 'Pool usage this month')} value={fmt(usage.value)} icon={<LineChartOutlined />} sub={usage.cap.sub} /></Col>
        </Row>
        <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }} data-testid="overview-usage-note">{t('本月全池用量：大数字是' , 'Pool usage: the big number is ')}{usage.cap.note}{t('；小字是各设备自己上报的用量。两个口径不同，每个号的差额在「报告」页。', '; the small line is what devices reported. The two differ by definition; the gap per account is in Reports.')}</Typography.Text>
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col xs={24} xl={16}>
            <Card title={t('本月每日用量', 'Daily usage this month')} style={{ height: '100%' }} data-testid="overview-daily"
              extra={<a onClick={() => go('reports')} data-testid="overview-daily-go">{t('去报告页', 'Open Reports')}</a>}>
              {trend.error && <Typography.Text type="danger">{trend.error.message}</Typography.Text>}
              {trend.data && !(line && hasUsage(pts)) && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={<span data-testid="overview-daily-empty">{dailyEmptyText(trend.data && trend.data.first_snapshot_day, lang)}</span>} />}
              {line && hasUsage(pts) && (
                <div onClick={() => go('reports')} style={{ cursor: 'pointer' }} data-testid="overview-daily-chart">
                  <React.Suspense fallback={null}><Chart option={line} dark={dark} height={200} /></React.Suspense>
                </div>
              )}
            </Card>
          </Col>
          <Col xs={24} xl={8}>
            <Card title={t('各区域额度', 'Quota by region')} style={{ height: '100%' }} data-testid="overview-regions">
              {regions.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('还没有区域数据', 'No region data yet')} />}
              {regions.map((x) => {
                const pct = x.limit_sum > 0 ? Math.round((x.used_sum / x.limit_sum) * 100) : 0;
                return (
                  <div key={x.region || 'none'} style={{ marginBottom: 20 }} data-testid={'overview-region-' + (x.region || 'none')}>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <b>{regionName(x.region, lang)}</b>
                      <Typography.Text type="secondary">{t('可借格', 'Lendable')} {x.available_slots} / {x.total_slots}</Typography.Text>
                    </div>
                    <Progress percent={Math.min(100, pct)} status={x.overage_sum > 0 ? 'exception' : 'normal'} strokeColor={x.overage_sum > 0 ? undefined : token.colorPrimary} />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>{fmt(x.used_sum)} / {fmt(x.limit_sum)}
                      {x.overage_sum > 0 && <Typography.Text type="danger"> · {overageText(x.overage_slots, fmt, lang) || `${t('超额', 'Overage')} +${fmt(x.overage_sum)}`}</Typography.Text>}</Typography.Text>
                  </div>
                );
              })}
            </Card>
          </Col>
        </Row>
        <Card title={<Space>{t('未处理告警', 'Open alerts')}{d.open_alerts.length > 0 && <Tag color="error" bordered={false}>{d.open_alerts.length}</Tag>}<a onClick={() => go('alert-help')} data-testid="overview-alert-help" style={{ fontSize: 12, fontWeight: 400 }}>{t('告警说明', 'Alert guide')}</a></Space>} style={{ marginTop: 16 }} data-testid="overview-alerts">
          <Table size="middle" rowKey={(r) => r.type + '|' + r.target + '|' + r.triggered_at} dataSource={d.open_alerts} columns={cols} pagination={false} scroll={{ x: 560 }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={<span data-testid="overview-no-alerts">{t('现在没有要处理的事', 'Nothing to handle right now')}</span>} /> }} />
        </Card>
      </>)}
    </Page>
  );
}
