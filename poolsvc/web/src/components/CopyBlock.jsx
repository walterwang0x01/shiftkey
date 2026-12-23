import React, { useEffect, useRef, useState } from 'react';
import { Button, Typography, theme } from 'antd';
import { CopyOutlined, CheckOutlined } from '@ant-design/icons';
import { useApp } from '../ctx.jsx';

// 命令框：右上角一个带文字的「复制」按钮，复制后变「已复制」
export default function CopyBlock({ text, testid }) {
  const { t } = useApp();
  const { token } = theme.useToken();
  const [state, setState] = useState('');          // '' | ok | fail
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setState('ok'); } catch (e) { setState('fail'); }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState(''), 2500);
  };
  return (
    <div style={{ position: 'relative', marginBottom: 16, border: `1px solid ${token.colorBorderSecondary}`, borderRadius: token.borderRadius, background: token.colorFillAlter, padding: '40px 12px 12px' }}>
      <Button size="small" style={{ position: 'absolute', top: 8, right: 8 }} icon={state === 'ok' ? <CheckOutlined /> : <CopyOutlined />} onClick={copy} data-testid={testid ? testid + '-copy' : undefined}>
        {state === 'ok' ? t('已复制', 'Copied') : state === 'fail' ? t('复制失败，请手动选中', 'Copy failed, select by hand') : t('复制', 'Copy')}
      </Button>
      <Typography.Text code style={{ wordBreak: 'break-all', whiteSpace: 'pre-wrap', userSelect: 'all' }} data-testid={testid}>{text}</Typography.Text>
    </div>
  );
}
