import React, { useMemo, useState } from 'react';
import { Row, Col, Card, Table, DatePicker, Button, Tag, Progress, Typography, Space, Empty, Dropdown } from 'antd';
import { DownloadOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { Page, Chart, Stat } from '../ui.jsx';
import { useLang, useDB, useWhen, fmt, downloadCsv } from '../store.jsx';
import { dailyUsage, sum, recon0 } from '../data.js';

export default function Reports({ dark, mobile }) {
  const { t } = useLang();
  const when = useWhen();
  const db = useDB();
  const [month, setMonth] = useState(dayjs());
  const empty = !month.isSame(dayjs(), 'month');           // 演示：只有本月有数据
  const total = sum(db.accounts, (a) => sum(a.slots, (s) => s.used));
  const people = db.people.filter((p) => p.month_usage > 0).sort((a, b) => b.month_usage - a.month_usage);
  const perAcc = db.accounts.map((a) => ({ ...a, credit: sum(a.slots, (s) => s.used) })).sort((x, y) => y.credit - x.credit);
  const maxAcc = Math.max(1, ...perAcc.map((a) => a.credit));
  const daily = useMemo(() => dailyUsage(total), [total]);
  const recon = recon0.map((r) => { const a = db.acc(r.account_id); const diff = r.used_delta - r.reported_sum; return { ...r, alias: a?.alias || r.account_id, diff, ratio: diff / r.used_delta }; }).filter((r) => db.acc(r.account_id));
  const review = db.accounts.filter((a) => a.status !== 'disabled' ? (!a.last_borrowed || Date.now() - Date.parse(a.last_borrowed) > 7 * 86400000) : true);
  const stops = db.accounts.filter((a) => a.slots.some((s) => s.reading_at && s.used >= s.limit)).length;

  const exportAll = (kind) => {
    const m = month.format('YYYY-MM');
    if (kind === 'person') downloadCsv(`report-${m}-per-person.csv`, ['person', 'usage'], people.map((p) => [p.name, p.month_usage]));
    if (kind === 'account') downloadCsv(`report-${m}-per-account.csv`, ['account', 'usage'], perAcc.map((a) => [a.alias, a.credit]));
    if (kind === 'recon') downloadCsv(`report-${m}-recon.csv`, ['account', 'delta', 'reported', 'diff', 'ratio'], recon.map((r) => [r.alias, r.used_delta, r.reported_sum, r.diff, r.ratio.toFixed(3)]));
    if (kind === 'daily') downloadCsv(`report-${m}-daily.csv`, ['day', 'usage'], daily.map((d) => [d.day, d.used]));
    db.notify.success(t('已导出 CSV', 'CSV exported'));
  };

  const trend = { grid: { left: 48, right: 16, top: 16, bottom: 28 }, tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: daily.map((d) => d.day), axisLabel: { interval: 4 } }, yAxis: { type: 'value', splitLine: { lineStyle: { color: dark ? '#303030' : '#f0f0f0' } } },
    series: [{ type: 'bar', data: daily.map((d) => d.used), itemStyle: { color: '#1668dc', borderRadius: [3, 3, 0, 0] } }] };
  const bar = { grid: { left: 64, right: 24, top: 8, bottom: 8 }, tooltip: {}, xAxis: { type: 'value', splitLine: { lineStyle: { color: dark ? '#303030' : '#f0f0f0' } } }, yAxis: { type: 'category', inverse: true, data: people.map((p) => p.name) },
    series: [{ type: 'bar', data: people.map((p) => p.month_usage), barWidth: 18, itemStyle: { color: '#1668dc', borderRadius: [0, 4, 4, 0] }, label: { show: true, position: 'right', color: dark ? '#ccc' : '#555' } }] };

  return (
    <Page title={t('报告', 'Reports')} desc={t('按月看谁用了多少、哪个号对不上账、哪些号没人用', 'Monthly usage, reconciliation gaps and idle accounts')}
      extra={<><DatePicker picker="month" allowClear={false} value={month} onChange={(v) => v && setMonth(v)} disabledDate={(d) => d.isAfter(dayjs())} />
        <Dropdown menu={{ items: [{ key: 'daily', label: t('每日用量', 'Daily usage') }, { key: 'person', label: t('每人用量', 'Per person') }, { key: 'account', label: t('每号用量', 'Per account') }, { key: 'recon', label: t('每号差额', 'Reconciliation') }], onClick: ({ key }) => exportAll(key) }} disabled={empty}>
          <Button icon={<DownloadOutlined />} disabled={empty}>{t('导出 CSV', 'Export CSV')}</Button></Dropdown></>}>
      {empty ? <Card><Empty description={t('这个月还没有数据（演示只有本月）', 'No data for this month (demo has only the current month)')} /></Card> : (<>
        <Row gutter={[16, 16]}>
          <Col xs={12} md={6}><Stat title={t('全池用量', 'Pool usage')} value={fmt(total)} /></Col>
          <Col xs={12} md={6}><Stat title={t('停借次数', 'Stop events')} value={stops} tone={stops ? 'warn' : ''} /></Col>
          <Col xs={12} md={6}><Stat title={t('参与人数', 'People')} value={people.length} /></Col>
          <Col xs={12} md={6}><Stat title={t('闲置待复核', 'Idle to review')} value={review.length} /></Col>
        </Row>
        <Card title={t('每日用量', 'Daily usage')} style={{ marginTop: 16 }}><Chart option={trend} dark={dark} height={240} /></Card>
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col xs={24} xl={12}><Card title={t('每人用量', 'Usage per person')}><Chart option={bar} dark={dark} height={220} /></Card></Col>
          <Col xs={24} xl={12}><Card title={t('每号用量', 'Usage per account')} styles={{ body: { padding: 0 } }}>
            <Table size="small" rowKey="account_id" dataSource={perAcc} pagination={{ pageSize: 5, size: 'small', hideOnSinglePage: true }} columns={[
              { title: t('账号', 'Account'), dataIndex: 'alias' },
              { title: t('用量', 'Usage'), dataIndex: 'credit', sorter: (a, b) => a.credit - b.credit, defaultSortOrder: 'descend', width: 90, render: fmt },
              { title: '', key: 'b', width: 160, render: (_, a) => <Progress percent={(a.credit / maxAcc) * 100} showInfo={false} size="small" /> }]} />
          </Card></Col>
        </Row>
        <Card title={t('每号差额', 'Reconciliation gap')} extra={<Typography.Text type="secondary">{t('号上涨的点数减去设备上报之和，不摊给个人', 'Account increase minus device reports; not charged to people')}</Typography.Text>} style={{ marginTop: 16 }}>
          <Table size="middle" rowKey="account_id" dataSource={recon} pagination={false} scroll={{ x: 520 }} columns={[
            { title: t('账号', 'Account'), dataIndex: 'alias' },
            { title: t('号上涨', 'Account delta'), dataIndex: 'used_delta', render: fmt },
            { title: t('设备上报', 'Reported'), dataIndex: 'reported_sum', render: fmt },
            { title: t('差额', 'Gap'), dataIndex: 'diff', sorter: (a, b) => a.diff - b.diff, render: fmt },
            { title: t('占比', 'Ratio'), dataIndex: 'ratio', sorter: (a, b) => a.ratio - b.ratio, render: (v) => (v >= 0.3 ? <Tag color="error">{(v * 100).toFixed(1)}% {t('偏高', 'high')}</Tag> : (v * 100).toFixed(1) + '%') }]} />
        </Card>
        <Card title={t('闲置复核名单', 'Idle accounts to review')} style={{ marginTop: 16 }}>
          <Table size="middle" rowKey="account_id" dataSource={review} pagination={false} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('没有闲置的号', 'No idle accounts')} /> }} columns={[
            { title: t('账号', 'Account'), dataIndex: 'alias' },
            { title: t('最后被借', 'Last borrowed'), dataIndex: 'last_borrowed', render: (v) => when(v, t('从没被借', 'Never')) },
            { title: t('建议', 'Suggestion'), key: 's', render: () => <Typography.Text type="secondary">{t('确认还要不要，不要就移出', 'Keep it or remove it')}</Typography.Text> }]} />
        </Card></>)}
    </Page>
  );
}
