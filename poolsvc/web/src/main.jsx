import React from 'react';
import { createRoot } from 'react-dom/client';
import 'antd/dist/reset.css';
import './base.css';
import App from './App.jsx';

// 服务端把本次请求的 nonce 写在 index.html 的 meta 里，antd 插 <style> 时要带上，CSP 才放行。
const meta = document.querySelector('meta[name="csp-nonce"]');
const nonce = meta ? meta.getAttribute('content') : undefined;

createRoot(document.getElementById('root')).render(<App nonce={nonce} />);
