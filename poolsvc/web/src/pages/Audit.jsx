import React, { useMemo, useState } from 'react';
import { Card, Table, Tag, Input, Select, DatePicker, Button, Space, Typography, Empty, Tooltip } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { actionText, actionTip } from '../lib/auditActions.js';

const kindOf = (a) => (/revoke|remove|delete|clear|reclaim|reject|locked/.test(a) ? 'error' : /settings|update|set|labels|transfer/.test(a) ? 'processing' : 'default');
const short = (v) => (v == null ? '—' : typeof v === 'object' ? Object.entries(v).map(([k, x]) => k + ': ' + (typeof x === 'object' ? JSON.stringify(x) : x)).join('，') : String(v));
const utc = (d) => d.utc().format('YYYY-MM-DDTHH:mm:ss') + 'Z';

export default function Audit() {
  const { t, lang, mobile } = useApp();
  const [q, setQ] = useState('');
  const [actor, setActor] = useState('');
  const [action, setAction] = useState('');
  const [range, setRange] = useState(null);
  const [extra, setExtra] = useState({ items: [], next: null, busy: false, err: null });

  // 服务端按 actor（人员编号）、action（完全一致）、from、to 过滤；搜索框只在已加载的这些行里找
  const query = (cursor) => {
    const p = new URLSearchParams({ limit: '100' });
    if (actor) p.set('actor', actor.trim());
    if (action) p.set('action', action.trim());
    if (range && range[0]) p.set('from', utc(range[0].startOf('day')));
    if (range && range[1]) p.set('to', utc(range[1].endOf('day')));
    if (cursor) p.set('cursor', cursor);
    return '/api/v1/web/audit?' + p.toString();
  };
  const first = useLoad(async () => { setExtra({ items: [], next: null, busy: false, err: null }); return api(query('')); }, [actor, action, range]);
  const more = async () => {
    const cursor = extra.next || first.data.next_cursor;
    setExtra((e) => ({ ...e, busy: true, err: null }));
    try {
      const d = await api(query(cursor));
      setExtra((e) => ({ items: [...e.items, ...d.items], next: d.next_cursor || '', busy: false, err: null }));
    } catch (err) { setExtra((e) => ({ ...e, busy: false, err })); }
  };
  const items = first.data ? [...first.data.items, ...extra.items] : [];
  const hasMore = first.data && (extra.next === null ? !!first.data.next_cursor : !!extra.next);
  const rows = useMemo(() => items.filter((r) => (String(r.target) + r.action + actionText(r.action, lang) + (r.actor_name || '')).toLowerCase().includes(q.trim().toLowerCase())), [items, q, lang]);

  const cols = [
    { title: t('时间', 'Time'), dataIndex: 'ts', width: 170, sorter: (a, b) => Date.parse(a.ts) - Date.parse(b.ts), defaultSortOrder: 'descend', render: (v) => dayjs(v).format('YYYY-MM-DD HH:mm') },
    { title: t('谁', 'Who'), key: 'who', width: 130, render: (_, r) => r.actor_name || r.actor },
    { title: t('动作', 'Action'), dataIndex: 'action', render: (v) => <Tooltip title={actionTip(v, lang) || undefined}><Tag color={kindOf(v)} bordered={false}>{actionText(v, lang)}</Tag></Tooltip> },
    { title: t('对象', 'Target'), dataIndex: 'target' },
    { title: t('改前 → 改后', 'Before → after'), key: 'd', responsive: ['lg'], ellipsis: true, render: (_, r) => <Typography.Text type="secondary">{short(r.before)} → {short(r.after)}</Typography.Text> },
  ];
  return (
    <Page title={t('审计', 'Audit log')} desc={t('谁在什么时候改了什么。只读，不能改', 'Who changed what and when. Read-only')}
      loading={first.loading && !first.data} error={first.error} onRetry={first.reload}
      extra={<Pending need={t('导出 CSV 的接口', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>}>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('在已加载的记录里搜索', 'Search the loaded rows')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} data-testid="audit-search" />
          <Input allowClear placeholder={t('谁（人员编号）', 'Who (person id)')} style={{ width: 160 }} onPressEnter={(e) => setActor(e.target.value)} onBlur={(e) => setActor(e.target.value)} data-testid="audit-filter-actor" />
          <Input allowClear placeholder={t('动作（完全一致）', 'Action (exact)')} style={{ width: 200 }} onPressEnter={(e) => setAction(e.target.value)} onBlur={(e) => setAction(e.target.value)} data-testid="audit-filter-action" />
          <DatePicker.RangePicker value={range} onChange={setRange} allowClear data-testid="audit-range" />
          <Pending need={t('按对象搜索的接口（真接口有 target 精确匹配，没有模糊搜索）', 'fuzzy target search (the API only filters target exactly)')}>{t('搜索对象', 'Search target')}</Pending>
        </Space>
        <Table rowKey="audit_id" size="middle" dataSource={rows} columns={cols} scroll={{ x: 560 }} loading={first.loading} data-testid="audit-table"
          onRow={(r) => ({ 'data-testid': 'audit-row-' + r.audit_id })}
          expandable={{ expandedRowRender: (r) => (
            <Space align="start" size={24} wrap>
              <div><Typography.Text type="secondary">{t('改前', 'Before')}</Typography.Text><pre style={{ margin: 0 }}>{JSON.stringify(r.before, null, 2) ?? 'null'}</pre></div>
              <div><Typography.Text type="secondary">{t('改后', 'After')}</Typography.Text><pre style={{ margin: 0 }}>{JSON.stringify(r.after, null, 2) ?? 'null'}</pre></div>
            </Space>) }}
          pagination={{ pageSize: 10, showSizeChanger: true, pageSizeOptions: [10, 20, 50], showTotal: (n) => t(`已加载 ${n} 条`, `${n} loaded`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={<span data-testid="audit-empty">{t('没有符合条件的记录。换个时间范围或清空条件再查。', 'No matching records. Try a wider range or clear the filters.')}</span>} /> }} />
        {extra.err && <Typography.Text type="danger">{extra.err.message}</Typography.Text>}
        {hasMore && <div style={{ textAlign: 'center', marginTop: 12 }}><Button loading={extra.busy} onClick={more} data-testid="audit-more-button">{t('加载更多', 'Load more')}</Button></div>}
      </Card>
    </Page>
  );
}
