import React from 'react';
import { Skeleton, Result, Button, Card, Space, Typography, Tag, Tooltip, theme } from 'antd';
import { useApp } from './ctx.jsx';

// 每页的外壳：标题、说明、右侧按钮；加载中出骨架屏；出错出错误页（带重试）。
export function Page({ title, desc, extra, loading, error, onRetry, children }) {
  const { t } = useApp();
  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>{title}</Typography.Title>
          {desc && <Typography.Text type="secondary">{desc}</Typography.Text>}
        </div>
        {!loading && !error && <Space wrap>{extra}</Space>}
      </div>
      {loading && !error && (
        <Card data-testid="page-loading"><Skeleton active paragraph={{ rows: 2 }} /><Skeleton active paragraph={{ rows: 6 }} style={{ marginTop: 24 }} /></Card>
      )}
      {error && (
        <Card data-testid="page-error">
          <Result status="error" title={t('加载失败', 'Failed to load')} subTitle={error.message}
            extra={onRetry && <Button type="primary" onClick={onRetry}>{t('重试', 'Retry')}</Button>} />
        </Card>
      )}
      {!loading && !error && children}
    </div>
  );
}

export function Stat({ title, value, sub, note, tone, icon, testid }) {
  const { token } = theme.useToken();
  const color = tone === 'bad' ? token.colorError : tone === 'warn' ? token.colorWarning : undefined;
  return (
    <Card size="small" styles={{ body: { padding: 20 } }} data-testid={testid}>
      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <Typography.Text type="secondary">{title}</Typography.Text>
        <span style={{ color: token.colorPrimary, fontSize: 18 }}>{icon}</span>
      </div>
      {note && <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{note}</Typography.Text></div>}
      <div style={{ fontSize: 28, fontWeight: 600, marginTop: 6, color }}>{value}</div>
      {sub && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{sub}</Typography.Text>}
    </Card>
  );
}

// 后端还没有接口的功能。现在整个藏起来（不渲染）：SHOW_PENDING 改成 true 就恢复成灰按钮加「待后端」标签，鼠标放上去说明缺什么。
export const SHOW_PENDING = false;
export function Pending({ children, icon, need, size, type }) {
  const { t } = useApp();
  if (!SHOW_PENDING) return null;
  return (
    <Tooltip title={t('待后端：', 'Needs backend: ') + need}>
      <span data-testid="pending-backend">
        <Button disabled icon={icon} size={size} type={type}>{children}</Button>
        <Tag bordered={false} style={{ marginInlineStart: 6 }}>{t('待后端', 'Backend needed')}</Tag>
      </span>
    </Tooltip>
  );
}
