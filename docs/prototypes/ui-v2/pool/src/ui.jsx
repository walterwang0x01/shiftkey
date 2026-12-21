import React, { useEffect, useRef } from 'react';
import { Skeleton, Result, Button, Card, Space, Typography, theme } from 'antd';
import * as echarts from 'echarts/core';
import { LineChart, BarChart, PieChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent, MarkLineComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { usePageLoad, useLang, useDark } from './store.jsx';

echarts.use([LineChart, BarChart, PieChart, GridComponent, TooltipComponent, LegendComponent, MarkLineComponent, CanvasRenderer]);

// 每个页面的外壳：标题、说明、右侧按钮；骨架屏；出错页
export function Page({ title, desc, extra, children }) {
  const { t } = useLang();
  const { state, retry } = usePageLoad();
  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
        <div>
          <Typography.Title level={4} style={{ margin: 0 }}>{title}</Typography.Title>
          {desc && <Typography.Text type="secondary">{desc}</Typography.Text>}
        </div>
        {state === 'ok' && <Space wrap>{extra}</Space>}
      </div>
      {state === 'loading' && (
        <Card><Skeleton active paragraph={{ rows: 2 }} /><Skeleton active paragraph={{ rows: 6 }} style={{ marginTop: 24 }} /></Card>
      )}
      {state === 'error' && (
        <Card>
          <Result status="error" title={t('加载失败', 'Failed to load')} subTitle={t('服务器没有回应（演示：模拟出错已打开）。', 'The server did not respond (demo: simulated error is on).')}
            extra={<Button type="primary" onClick={retry}>{t('重试', 'Retry')}</Button>} />
        </Card>
      )}
      {state === 'ok' && children}
    </div>
  );
}

// 通用图表。option 变了就重画；暗色时换字色。
export function Chart({ option, height = 280, dark }) {
  const el = useRef(null);
  const chart = useRef(null);
  useEffect(() => {
    chart.current = echarts.init(el.current, null, { renderer: 'canvas' });
    const ro = new ResizeObserver(() => chart.current && chart.current.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); chart.current.dispose(); chart.current = null; };
  }, []);
  useEffect(() => {
    const text = dark ? '#a6a6a6' : '#666';
    chart.current.setOption({ backgroundColor: 'transparent', textStyle: { color: text }, animationDuration: 500, ...option }, true);
  }, [option, dark]);
  return <div ref={el} style={{ width: '100%', height }} />;
}


export function Stat({ title, value, sub, tone, icon }) {
  const { token } = theme.useToken();
  const color = tone === 'bad' ? token.colorError : tone === 'warn' ? token.colorWarning : undefined;
  return (
    <Card size="small" styles={{ body: { padding: 20 } }}>
      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <Typography.Text type="secondary">{title}</Typography.Text>
        <span style={{ color: token.colorPrimary, fontSize: 18 }}>{icon}</span>
      </div>
      <div style={{ fontSize: 28, fontWeight: 600, marginTop: 6, color }}>{value}</div>
      {sub && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{sub}</Typography.Text>}
    </Card>
  );
}

