import React, { useMemo, useState } from 'react';
import { Row, Col, Card, Table, DatePicker, Tag, Progress, Typography, Empty, Select, Space } from 'antd';
import dayjs from 'dayjs';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Stat, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { fmt, ago } from '../lib/format.js';
import { deviceLabel } from '../lib/devices.js';
import { usageCaption } from '../lib/overview.js';
import { compareText, compareRange, forecastVerdict, dailyAxes, sourceNote, startNote, compareSince, reconZeroNote, todayMark, forecastNote } from '../lib/trend.js';

// 图表库只在这一页用到，进这一页才下载
const Chart = React.lazy(() => import('../Chart.jsx'));

export default function Reports() {
  const { t, lang, dark } = useApp();
  const [month, setMonth] = useState(dayjs());
  const m = month.format('YYYY-MM');
  const data = useLoad(() => api('/api/v1/web/reports?month=' + m), [m]);
  const d = data.data;
  const [accId, setAccId] = useState(undefined);
  const [perId, setPerId] = useState(undefined);
  const trend = useLoad(() => api('/api/v1/web/reports/trend?month=' + m + (accId ? '&account_id=' + encodeURIComponent(accId) : '') + (perId ? '&person_id=' + encodeURIComponent(perId) : '')), [m, accId, perId]);
  const tr = trend.data;
  const verdict = tr ? forecastVerdict(tr.forecast, lang) : null;
  const maxAcc = d ? Math.max(1, ...d.per_account.map((a) => a.credit)) : 1;
  const people = useMemo(() => (d ? d.per_person.slice().sort((a, b) => b.credit - a.credit) : []), [d]);
  const grid = dark ? '#303030' : '#f0f0f0';
  const bar = useMemo(() => ({ grid: { left: 80, right: 40, top: 8, bottom: 8 }, tooltip: {}, xAxis: { type: 'value', splitLine: { lineStyle: { color: grid } } }, yAxis: { type: 'category', inverse: true, data: people.map((p) => p.name) },
    series: [{ type: 'bar', data: people.map((p) => p.credit), barWidth: 18, itemStyle: { color: '#1668dc', borderRadius: [0, 4, 4, 0] }, label: { show: true, position: 'right', color: dark ? '#ccc' : '#555' } }] }), [people, grid, dark]);
  const line = useMemo(() => {
    if (!tr) return null;
    const ax = dailyAxes(tr.daily);
    const mark = todayMark(tr.daily, tr.today, tr.as_of, lang);
    const markPoint = mark ? { symbol: 'circle', symbolSize: 9, itemStyle: { color: '#fa8c16' }, label: { show: true, position: 'top', color: dark ? '#ccc' : '#555', formatter: mark.text }, data: [{ coord: [mark.idx, mark.value] }] } : undefined;
    return { grid: { left: 50, right: 24, top: 16, bottom: 28 }, tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: ax.days, boundaryGap: false }, yAxis: { type: 'value', splitLine: { lineStyle: { color: grid } } },
      series: [{ type: 'line', data: ax.values, smooth: false, symbol: 'circle', symbolSize: 5, itemStyle: { color: '#1668dc' }, areaStyle: { opacity: 0.08 }, markPoint }] };
  }, [tr, grid, lang, dark]);
  const none = d && d.per_person.length === 0 && d.per_account.length === 0 && d.recon.length === 0;

  return (
    <Page title={t('报告', 'Reports')} desc={t('按月看谁用了多少、哪个号对不上账、哪些号没人用', 'Monthly usage, reconciliation gaps and idle accounts')}
      loading={data.loading && !d} error={data.error} onRetry={data.reload}
      extra={<>
        <DatePicker picker="month" allowClear={false} value={month} onChange={(v) => v && setMonth(v)} disabledDate={(x) => x.isAfter(dayjs())} data-testid="reports-month-input" />
        <Pending need={t('导出 CSV 的接口', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>
      </>}>
      {d && (<>
        {none && <Card style={{ marginBottom: 16 }}><Empty description={<span data-testid="reports-empty">{t('这个月还没有数据', 'No data for this month yet')}</span>} /></Card>}
        <Row gutter={[16, 16]}>
          <Col xs={12} md={6}><Stat testid="reports-total" title={t('全池用量', 'Pool usage')} value={fmt(d.pool_usage_total)} note={usageCaption(d.pool_usage_source, d.pool_usage_reported, fmt, lang).note} sub={usageCaption(d.pool_usage_source, d.pool_usage_reported, fmt, lang).sub} /></Col>
          <Col xs={12} md={6}><Stat testid="reports-stop-count" title={t('停借次数', 'Stop events')} value={fmt(d.stop_count)} tone={d.stop_count ? 'warn' : ''} /></Col>
          <Col xs={12} md={6}><Stat title={t('参与人数', 'People')} value={fmt(d.per_person.length)} /></Col>
          <Col xs={12} md={6}><Stat title={t('闲置待复核', 'Idle to review')} value={fmt(d.review_list.length)} /></Col>
        </Row>
        <Card title={t('每日用量', 'Daily usage')} style={{ marginTop: 16 }} data-testid="reports-daily"
          extra={<Space wrap>
            <Select allowClear placeholder={t('全部账号', 'All accounts')} style={{ width: 160 }} value={accId} onChange={setAccId} options={d.per_account.map((a) => ({ value: a.account_id, label: a.alias }))} data-testid="reports-daily-account" />
            <Select allowClear placeholder={t('全部人员', 'All people')} style={{ width: 140 }} value={perId} onChange={setPerId} options={d.per_person.map((p) => ({ value: p.person_id, label: p.name }))} data-testid="reports-daily-person" />
          </Space>}>
          {trend.error && <Typography.Text type="danger">{trend.error.message}</Typography.Text>}
          {line && (
            <React.Suspense fallback={<div style={{ height: 260 }} />}>
              <Chart option={line} dark={dark} height={260} />
            </React.Suspense>)}
          {tr && startNote(tr.first_snapshot_day, lang) && <div><Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid="reports-daily-start">{startNote(tr.first_snapshot_day, lang)}</Typography.Text></div>}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>{sourceNote(tr && tr.source, t)}</Typography.Text>
        </Card>
        {tr && (
          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} xl={12}><Card title={t('本月对比上月同期', 'This month vs same period last month')} data-testid="reports-compare">
              <Space size="large" wrap>
                <Typography.Text>{t('本月', 'This month')} <b data-testid="reports-compare-this">{fmt(tr.compare.this_total)}</b></Typography.Text>
                <Typography.Text>{t('上月同期', 'Last month')} <b data-testid="reports-compare-prev">{tr.compare.prev_has_data ? fmt(tr.compare.prev_total) : '—'}</b></Typography.Text>
                <Typography.Text>{t('差', 'Diff')} <b>{tr.compare.prev_has_data ? fmt(tr.compare.diff) : '—'}</b></Typography.Text>
                <Tag color={!tr.compare.prev_has_data ? 'default' : tr.compare.pct > 0 ? 'warning' : 'success'} data-testid="reports-compare-pct">{compareText(tr.compare, lang)}</Tag>
              </Space>
              <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{compareRange(tr.compare, lang)}</Typography.Text></div>
              {compareSince(tr.first_snapshot_day, lang) && <div><Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid="reports-compare-since">{compareSince(tr.first_snapshot_day, lang)}</Typography.Text></div>}
            </Card></Col>
            <Col xs={24} xl={12}><Card title={t('月底预测', 'Month-end forecast')} data-testid="reports-forecast">
              {tr.forecast ? (<>
                <Space size="large" wrap>
                  <Typography.Text>{t('日均', 'Daily avg')} <b>{fmt(Math.round(tr.forecast.daily_avg))}</b></Typography.Text>
                  <Typography.Text>{t('预计月底共用', 'Month-end total')} <b data-testid="reports-forecast-total">{fmt(Math.round(tr.forecast.predicted_month_total))}</b></Typography.Text>
                  <Typography.Text>{t('号池总额度', 'Pool quota')} <b>{fmt(tr.forecast.quota_total)}</b></Typography.Text>
                  <Typography.Text>{t('还能借', 'Can still lend')} <b data-testid="reports-forecast-remaining">{fmt(Math.round(tr.forecast.remaining_quota))}</b></Typography.Text>
                </Space>
                <div style={{ marginTop: 8 }}><Tag color={verdict.tone === 'warn' ? 'warning' : verdict.tone === 'ok' ? 'success' : 'default'} data-testid="reports-forecast-verdict">{verdict.text}</Tag></div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{forecastNote(t)}</Typography.Text>
              </>) : <Typography.Text type="secondary">{t('只预测当前这个月', 'Only the current month is forecast')}</Typography.Text>}
            </Card></Col>
          </Row>)}
        <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
          <Col xs={24} xl={12}><Card title={t('每人用量', 'Usage per person')} data-testid="reports-per-person">
            {people.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} /> : (
              <React.Suspense fallback={<div style={{ height: Math.max(120, people.length * 36 + 16) }} />}>
                <Chart option={bar} dark={dark} height={Math.max(120, people.length * 36 + 16)} />
              </React.Suspense>)}
          </Card></Col>
          <Col xs={24} xl={12}><Card title={t('每号用量', 'Usage per account')} styles={{ body: { padding: 0 } }} data-testid="reports-per-account">
            <Table size="small" rowKey="account_id" dataSource={d.per_account} pagination={{ pageSize: 5, size: 'small', hideOnSinglePage: true }} columns={[
              { title: t('账号', 'Account'), dataIndex: 'alias' },
              { title: t('用量', 'Usage'), dataIndex: 'credit', sorter: (a, b) => a.credit - b.credit, defaultSortOrder: 'descend', width: 90, render: fmt },
              { title: '', key: 'b', width: 160, render: (_, a) => <Progress percent={(a.credit / maxAcc) * 100} showInfo={false} size="small" /> }]} />
          </Card></Col>
        </Row>
        <Card title={t('每台设备用量', 'Usage per device')} extra={<Typography.Text type="secondary">{t('删掉的设备，用量仍算在原来的人名下', 'Usage of deleted devices still counts for the same person')}</Typography.Text>} style={{ marginTop: 16 }} styles={{ body: { padding: 0 } }} data-testid="reports-per-device">
          <Table size="small" rowKey={(r) => r.device_id + '|' + r.person_name} dataSource={d.per_device || []} pagination={{ pageSize: 8, size: 'small', hideOnSinglePage: true }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('这个月还没有数据', 'No data for this month yet')} /> }} columns={[
              { title: t('设备', 'Device'), key: 'n', render: (_, r) => <span data-testid={'reports-device-' + r.device_id}>{deviceLabel(r, lang)}</span> },
              { title: t('人员', 'Person'), dataIndex: 'person_name' },
              { title: t('用量', 'Usage'), dataIndex: 'credit', sorter: (a, b) => a.credit - b.credit, defaultSortOrder: 'descend', width: 100, render: fmt }]} />
        </Card>
        <Card title={t('每号差额', 'Reconciliation gap') + '（' + (m === dayjs().format('YYYY-MM') ? t('本月', 'this month') : m) + '）'} extra={<Typography.Text type="secondary">{t('号上涨的点数减去设备上报之和，不摊给个人；不含已移出的号', 'Account increase minus device reports; not charged to people; removed accounts excluded')}</Typography.Text>} style={{ marginTop: 16 }} data-testid="reports-recon">
          {reconZeroNote(d.pool_usage_reported, lang) && <Typography.Text type="warning" style={{ display: 'block', marginBottom: 8 }} data-testid="reports-recon-zero">{reconZeroNote(d.pool_usage_reported, lang)}</Typography.Text>}
          <Table size="middle" rowKey="account_id" dataSource={d.recon} pagination={false} scroll={{ x: 520 }} columns={[
            { title: t('账号', 'Account'), dataIndex: 'alias' },
            { title: t('号上涨', 'Account delta'), dataIndex: 'used_delta', render: fmt },
            { title: t('设备上报', 'Reported'), dataIndex: 'reported_sum', render: fmt },
            { title: t('差额', 'Gap'), dataIndex: 'diff', sorter: (a, b) => a.diff - b.diff, render: fmt },
            { title: t('占比', 'Ratio'), dataIndex: 'diff_ratio', sorter: (a, b) => a.diff_ratio - b.diff_ratio, render: (v) => (v >= 0.3 ? <Tag color="error">{(v * 100).toFixed(1)}% {t('偏高', 'high')}</Tag> : (v * 100).toFixed(1) + '%') }]}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('这个月还没有数据', 'No data for this month yet')} /> }} />
        </Card>
        <Card title={t('闲置复核名单', 'Idle accounts to review')} style={{ marginTop: 16 }} data-testid="reports-review">
          <Table size="middle" rowKey="account_id" dataSource={d.review_list} pagination={false} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('没有闲置的号', 'No idle accounts')} /> }} columns={[
            { title: t('账号', 'Account'), dataIndex: 'alias' },
            { title: t('最后被借', 'Last borrowed'), dataIndex: 'last_borrowed_at', render: (v) => ago(v, lang, t('从没被借', 'Never')) },
            { title: t('建议', 'Suggestion'), key: 's', render: () => <Typography.Text type="secondary">{t('确认还要不要，不要就到「账号」页移出', 'Keep it, or remove it on the Accounts page')}</Typography.Text> }]} />
        </Card></>)}
    </Page>
  );
}
