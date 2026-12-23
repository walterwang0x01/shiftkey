import React, { useMemo, useState } from 'react';
import { Row, Col, Card, Table, DatePicker, Tag, Progress, Typography, Empty, Select, Space, Tabs, Collapse, Popover, theme } from 'antd';
import { InfoCircleOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Stat, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { fmt, ago } from '../lib/format.js';
import { deviceLabel } from '../lib/devices.js';
import { usageCaption } from '../lib/overview.js';
import { capacityHead, noReport, reportWords } from '../lib/reportLayout.js';
import { compareText, compareRange, dailyAxes, sourceNote, startNote, compareSince, reconZeroNote, todayMark, forecastNote } from '../lib/trend.js';

// 图表库只在这一页用到，进这一页才下载
const Chart = React.lazy(() => import('../Chart.jsx'));

export default function Reports() {
  const { t, lang, dark } = useApp();
  const { token } = theme.useToken();
  const W = reportWords(lang);
  const [month, setMonth] = useState(dayjs());
  const m = month.format('YYYY-MM');
  const data = useLoad(() => api('/api/v1/web/reports?month=' + m), [m]);
  const d = data.data;
  const [accId, setAccId] = useState(undefined);
  const [perId, setPerId] = useState(undefined);
  const trend = useLoad(() => api('/api/v1/web/reports/trend?month=' + m + (accId ? '&account_id=' + encodeURIComponent(accId) : '') + (perId ? '&person_id=' + encodeURIComponent(perId) : '')), [m, accId, perId]);
  const tr = trend.data;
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
  const isCurrent = m === dayjs().format('YYYY-MM');
  const head = d ? capacityHead({ month: m, current: isCurrent, used: d.pool_usage_total, forecast: tr ? tr.forecast : undefined, fmt, lang }) : null;
  const none = d && d.per_person.length === 0 && d.per_account.length === 0 && d.recon.length === 0;

  return (
    <Page title={t('报告', 'Reports')} desc={t('按月看够不够用、谁用了多少、哪些号没人用', 'Is the quota enough, who used how much, which accounts sit idle')}
      loading={data.loading && !d} error={data.error} onRetry={data.reload}
      extra={<>
        <DatePicker picker="month" allowClear={false} value={month} onChange={(v) => v && setMonth(v)} disabledDate={(x) => x.isAfter(dayjs())} data-testid="reports-month-input" />
        <Pending need={t('导出 CSV 的接口', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>
      </>}>
      {d && (<>
        {none && <Card style={{ marginBottom: 16 }}><Empty description={<span data-testid="reports-empty">{t('这个月还没有数据', 'No data for this month yet')}</span>} /></Card>}
        <Card data-testid="reports-head" style={head.tone === 'warn' ? { background: token.colorWarningBg, borderColor: token.colorWarningBorder } : undefined}>
          <Typography.Text type="secondary">{head.title}</Typography.Text>
          <div style={{ display: 'flex', alignItems: 'baseline', flexWrap: 'wrap', gap: '0 8px', marginTop: 4 }}>
            <span style={{ fontSize: 32, fontWeight: 600, lineHeight: 1.2 }} data-testid="reports-total">{fmt(d.pool_usage_total)}</span>
            {head.quota != null && <Typography.Text type="secondary" style={{ fontSize: 18 }}>/ {t('总额度', 'quota')} {fmt(head.quota)}</Typography.Text>}
          </div>
          {head.line && <div style={{ marginTop: 6, fontSize: 16, fontWeight: 500, color: head.tone === 'warn' ? token.colorWarning : head.tone === 'ok' ? token.colorSuccess : undefined }} data-testid="reports-head-line"><span data-testid="reports-forecast-verdict">{head.line}</span></div>}
          <div style={{ marginTop: 6 }}><Typography.Text type="secondary" style={{ fontSize: 12 }}>{usageCaption(d.pool_usage_source, d.pool_usage_reported, fmt, lang).note}{t('；', '; ')}{usageCaption(d.pool_usage_source, d.pool_usage_reported, fmt, lang).sub}</Typography.Text></div>
          {tr && tr.forecast && (
            <div style={{ marginTop: 6 }} data-testid="reports-forecast">
              <Space size={[16, 0]} wrap>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('日均', 'Daily avg')} <b>{fmt(Math.round(tr.forecast.daily_avg))}</b></Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('预计月底共用', 'Month-end total')} <b data-testid="reports-forecast-total">{fmt(Math.round(tr.forecast.predicted_month_total))}</b></Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('号池总额度', 'Pool quota')} <b>{fmt(tr.forecast.quota_total)}</b></Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('还能借', 'Can still lend')} <b data-testid="reports-forecast-remaining">{fmt(Math.round(tr.forecast.remaining_quota))}</b></Typography.Text>
                <Popover trigger={['hover', 'click']} content={<div style={{ maxWidth: 'min(360px, 80vw)' }}>{forecastNote(t)}</div>}>
                  <Typography.Text type="secondary" style={{ fontSize: 12, cursor: 'help' }}><InfoCircleOutlined /> {t('怎么算的', 'How it is counted')}</Typography.Text>
                </Popover>
              </Space>
            </div>)}
        </Card>
        <Row gutter={[16, 16]} style={{ marginTop: 16 }} data-testid="reports-cards">
          <Col xs={24} sm={8}><Stat testid="reports-stop-count" title={W.stops} value={fmt(d.stop_count)} tone={d.stop_count ? 'warn' : ''} sub={t('本月停借过的号·区个数', 'Accounts and regions stopped this month')} /></Col>
          <Col xs={24} sm={8}><Stat testid="reports-people-count" title={t('在用的人', 'People using it')} value={fmt(d.per_person.length)} sub={t('本月有用量的人', 'People with usage this month')} /></Col>
          <Col xs={24} sm={8}><Stat testid="reports-idle-count" title={W.idle}
            value={d.review_list.length === 0 ? fmt(0) : (
              <Popover trigger={['click', 'hover']} title={W.idle} content={<div data-testid="reports-idle-pop" style={{ maxWidth: 'min(320px, 80vw)' }}>
                {d.review_list.map((r) => <div key={r.account_id}>{r.alias} <Typography.Text type="secondary">{ago(r.last_borrowed_at, lang, t('从没被借', 'Never'))}</Typography.Text></div>)}</div>}>
                <a style={{ cursor: 'pointer' }}>{fmt(d.review_list.length)}</a>
              </Popover>)}
            sub={d.review_list.length === 0 ? t('没有闲置的号', 'No idle accounts') : t('点数字看是哪些号', 'Click the number to see which')} /></Col>
        </Row>
        <Card title={<Space size={8} wrap>{t('每日用量', 'Daily usage')}
          <Popover trigger={['hover', 'click']} content={<div style={{ maxWidth: 'min(360px, 80vw)' }}>{sourceNote(tr && tr.source, t)}</div>}>
            <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400, cursor: 'help' }} data-testid="reports-daily-help"><InfoCircleOutlined /> {t('怎么算的', 'How it is counted')}</Typography.Text>
          </Popover></Space>} style={{ marginTop: 16 }} data-testid="reports-daily"
>
          <Space wrap style={{ marginBottom: 12 }}>
            <Select allowClear placeholder={t('全部账号', 'All accounts')} style={{ width: 150 }} value={accId} onChange={setAccId} options={d.per_account.map((a) => ({ value: a.account_id, label: a.alias }))} data-testid="reports-daily-account" />
            <Select allowClear placeholder={t('全部人员', 'All people')} style={{ width: 130 }} value={perId} onChange={setPerId} options={d.per_person.map((p) => ({ value: p.person_id, label: p.name }))} data-testid="reports-daily-person" />
          </Space>
          {trend.error && <Typography.Text type="danger">{trend.error.message}</Typography.Text>}
          {line && (
            <React.Suspense fallback={<div style={{ height: 260 }} />}>
              <Chart option={line} dark={dark} height={260} />
            </React.Suspense>)}
          {tr && startNote(tr.first_snapshot_day, lang) && <div><Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid="reports-daily-start">{startNote(tr.first_snapshot_day, lang)}</Typography.Text></div>}
        </Card>
        <Card title={t('谁用了多少', 'Who used how much')} style={{ marginTop: 16 }} data-testid="reports-who">
          {noReport(d) ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={<span data-testid="reports-who-empty">{W.noReport}</span>} /> : (
            <Tabs size="small" items={[
              { key: 'person', label: t('每人', 'By person'), children: (
                <div data-testid="reports-per-person">
                  {people.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} /> : (
                    <React.Suspense fallback={<div style={{ height: Math.max(120, people.length * 36 + 16) }} />}>
                      <Chart option={bar} dark={dark} height={Math.max(120, people.length * 36 + 16)} />
                    </React.Suspense>)}
                </div>) },
              { key: 'account', label: t('每号', 'By account'), children: (
                <div data-testid="reports-per-account">
                  <Table size="small" rowKey="account_id" dataSource={d.per_account} pagination={{ pageSize: 5, size: 'small', hideOnSinglePage: true }} scroll={{ x: 360 }} columns={[
                    { title: t('账号', 'Account'), dataIndex: 'alias' },
                    { title: t('用量', 'Usage'), dataIndex: 'credit', sorter: (a, b) => a.credit - b.credit, defaultSortOrder: 'descend', width: 90, render: fmt },
                    { title: '', key: 'b', width: 160, render: (_, a) => <Progress percent={(a.credit / maxAcc) * 100} showInfo={false} size="small" /> }]} />
                </div>) },
              { key: 'device', label: t('每台设备', 'By device'), children: (
                <div data-testid="reports-per-device">
                  <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>{t('删掉的设备，用量仍算在原来的人名下', 'Usage of deleted devices still counts for the same person')}</Typography.Paragraph>
                  <Table size="small" rowKey={(r) => r.device_id + '|' + r.person_name} dataSource={d.per_device || []} pagination={{ pageSize: 8, size: 'small', hideOnSinglePage: true }} scroll={{ x: 360 }}
                    locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('这个月还没有数据', 'No data for this month yet')} /> }} columns={[
                      { title: t('设备', 'Device'), key: 'n', render: (_, r) => <span data-testid={'reports-device-' + r.device_id}>{deviceLabel(r, lang)}</span> },
                      { title: t('人员', 'Person'), dataIndex: 'person_name' },
                      { title: t('用量', 'Usage'), dataIndex: 'credit', sorter: (a, b) => a.credit - b.credit, defaultSortOrder: 'descend', width: 100, render: fmt }]} />
                </div>) }]} />)}
        </Card>
        <Collapse style={{ marginTop: 16 }} data-testid="reports-admin" items={[{ key: 'admin', label: t('管理员看', 'For admins'), children: (
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            {tr && (
              <Card size="small" title={t('本月对比上月同期', 'This month vs same period last month')} data-testid="reports-compare">
                <Space size="large" wrap>
                  <Typography.Text>{t('本月', 'This month')} <b data-testid="reports-compare-this">{fmt(tr.compare.this_total)}</b></Typography.Text>
                  <Typography.Text>{t('上月同期', 'Last month')} <b data-testid="reports-compare-prev">{tr.compare.prev_has_data ? fmt(tr.compare.prev_total) : '—'}</b></Typography.Text>
                  <Typography.Text>{t('差', 'Diff')} <b>{tr.compare.prev_has_data ? fmt(tr.compare.diff) : '—'}</b></Typography.Text>
                  <Tag color={!tr.compare.prev_has_data ? 'default' : tr.compare.pct > 0 ? 'warning' : 'success'} data-testid="reports-compare-pct">{compareText(tr.compare, lang)}</Tag>
                </Space>
                <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{compareRange(tr.compare, lang)}</Typography.Text></div>
                {compareSince(tr.first_snapshot_day, lang) && <div><Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid="reports-compare-since">{compareSince(tr.first_snapshot_day, lang)}</Typography.Text></div>}
              </Card>)}
            <Card size="small" title={W.gap + t('（', ' (') + (isCurrent ? t('本月', 'this month') : m) + t('）', ')')} data-testid="reports-recon">
              <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>{W.gapHint}</Typography.Paragraph>
              {reconZeroNote(d.pool_usage_reported, lang) && <Typography.Text type="warning" style={{ display: 'block', marginBottom: 8 }} data-testid="reports-recon-zero">{reconZeroNote(d.pool_usage_reported, lang)}</Typography.Text>}
              <Table size="middle" rowKey="account_id" dataSource={d.recon} pagination={false} scroll={{ x: 520 }} columns={[
                { title: t('账号', 'Account'), dataIndex: 'alias' },
                { title: t('号上涨', 'Account delta'), dataIndex: 'used_delta', render: fmt },
                { title: t('设备上报', 'Reported'), dataIndex: 'reported_sum', render: fmt },
                { title: t('没人认领', 'Unclaimed'), dataIndex: 'diff', sorter: (a, b) => a.diff - b.diff, render: fmt },
                { title: t('占比', 'Ratio'), dataIndex: 'diff_ratio', sorter: (a, b) => a.diff_ratio - b.diff_ratio, render: (v) => (v >= 0.3 ? <Tag color="error">{(v * 100).toFixed(1)}% {t('偏高', 'high')}</Tag> : (v * 100).toFixed(1) + '%') }]}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('这个月还没有数据', 'No data for this month yet')} /> }} />
            </Card>
            <Card size="small" title={W.idle} data-testid="reports-review">
              <Table size="middle" rowKey="account_id" dataSource={d.review_list} pagination={false} scroll={{ x: 420 }} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('没有闲置的号', 'No idle accounts')} /> }} columns={[
                { title: t('账号', 'Account'), dataIndex: 'alias' },
                { title: t('最后被借', 'Last borrowed'), dataIndex: 'last_borrowed_at', render: (v) => ago(v, lang, t('从没被借', 'Never')) },
                { title: t('建议', 'Suggestion'), key: 's', render: () => <Typography.Text type="secondary">{t('确认还要不要，不要就到「账号」页移出', 'Keep it, or remove it on the Accounts page')}</Typography.Text> }]} />
            </Card>
          </Space>) }]} />
      </>)}
    </Page>
  );
}
