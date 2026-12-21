import React, { useState } from 'react';
import { Card, Table, Tag, Input, Select, DatePicker, Button, Space, Typography, Empty } from 'antd';
import { DownloadOutlined, SearchOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { Page } from '../ui.jsx';
import { useLang, useDB } from '../store.jsx';
import { downloadCsv } from '../store.jsx';

const kindOf = (a) => (/revoke|remove|delete|clear|reclaim|reject/.test(a) ? 'error' : /settings|update|set|labels|transfer/.test(a) ? 'processing' : 'default');
const short = (v) => (v == null ? '—' : typeof v === 'object' ? Object.entries(v).map(([k, x]) => k + ': ' + (typeof x === 'object' ? JSON.stringify(x) : x)).join('，') : String(v));

export default function Audit({ mobile }) {
  const { t } = useLang();
  const db = useDB();
  const [q, setQ] = useState('');
  const [actor, setActor] = useState('all');
  const [action, setAction] = useState('all');
  const [range, setRange] = useState(null);
  const actors = [...new Set(db.audit.map((a) => a.actor_name))];
  const actions = [...new Set(db.audit.map((a) => a.action))];
  const rows = db.audit.filter((r) => (actor === 'all' || r.actor_name === actor) && (action === 'all' || r.action === action)
    && (!range || (dayjs(r.ts).isAfter(range[0].startOf('day')) && dayjs(r.ts).isBefore(range[1].endOf('day'))))
    && (r.target + r.action).toLowerCase().includes(q.trim().toLowerCase()));
  const exportCsv = () => { downloadCsv('audit.csv', ['time', 'actor', 'action', 'target', 'before', 'after'], rows.map((r) => [r.ts, r.actor_name, r.action, r.target, JSON.stringify(r.before), JSON.stringify(r.after)])); db.notify.success(t(`已导出 ${rows.length} 条`, `Exported ${rows.length} rows`)); };
  const cols = [
    { title: t('时间', 'Time'), dataIndex: 'ts', width: 170, sorter: (a, b) => Date.parse(a.ts) - Date.parse(b.ts), defaultSortOrder: 'descend', render: (v) => dayjs(v).format('YYYY-MM-DD HH:mm') },
    { title: t('谁', 'Who'), dataIndex: 'actor_name', width: 110 },
    { title: t('动作', 'Action'), dataIndex: 'action', render: (v) => <Tag color={kindOf(v)} bordered={false}>{v}</Tag> },
    { title: t('对象', 'Target'), dataIndex: 'target' },
    { title: t('改前 → 改后', 'Before → after'), key: 'd', responsive: ['lg'], ellipsis: true, render: (_, r) => <Typography.Text type="secondary">{short(r.before)} → {short(r.after)}</Typography.Text> },
  ];
  return (
    <Page title={t('审计', 'Audit log')} desc={t('谁在什么时候改了什么。只读，不能改', 'Who changed what and when. Read-only')} extra={<Button icon={<DownloadOutlined />} onClick={exportCsv}>{t('导出 CSV', 'Export CSV')}</Button>}>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索对象或动作', 'Search target or action')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} />
          <Select value={actor} onChange={setActor} style={{ width: 140 }} options={[{ value: 'all', label: t('所有人', 'Everyone') }, ...actors.map((a) => ({ value: a, label: a }))]} />
          <Select value={action} onChange={setAction} style={{ width: 220 }} options={[{ value: 'all', label: t('所有动作', 'All actions') }, ...actions.map((a) => ({ value: a, label: a }))]} />
          <DatePicker.RangePicker value={range} onChange={setRange} allowClear />
        </Space>
        <Table rowKey="audit_id" size="middle" dataSource={rows} columns={cols} scroll={{ x: 560 }}
          expandable={{ expandedRowRender: (r) => (
            <Space align="start" size={24} wrap>
              <div><Typography.Text type="secondary">{t('改前', 'Before')}</Typography.Text><pre style={{ margin: 0 }}>{JSON.stringify(r.before, null, 2) ?? 'null'}</pre></div>
              <div><Typography.Text type="secondary">{t('改后', 'After')}</Typography.Text><pre style={{ margin: 0 }}>{JSON.stringify(r.after, null, 2) ?? 'null'}</pre></div>
            </Space>) }}
          pagination={{ pageSize: 6, showSizeChanger: true, pageSizeOptions: [6, 20, 50], showTotal: (n) => t(`共 ${n} 条`, `${n} total`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={t('没有符合条件的记录。换个时间范围或清空条件再查。', 'No matching records. Try a wider range or clear the filters.')} /> }} />
      </Card>
    </Page>
  );
}
