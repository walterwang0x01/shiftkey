import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { writeFileSync } from 'node:fs';
import { sourceHash } from './source-hash.mjs';

// base 必须是 /web/：服务端从 /web/ 下发静态文件，index.html 里的资源地址都以它开头。
//
// rc-util 的 injectCSS 在 antd 之外的地方（量滚动条宽度、弹窗和抽屉锁页面滚动）插 <style> 时不带 nonce，
// 被 CSP（style-src 只认 nonce）拦下，控制台报错。这里在打包时让它默认用页面 meta 里的 nonce。
// 没匹配到就让构建失败：升级 rc-util 后要重新确认这个补丁还需不需要。
const defaultNonceForInjectedStyles = () => ({
  name: 'default-nonce-for-rc-util-injected-styles',
  transform(code, id) {
    if (!id.replace(/\\/g, '/').endsWith('rc-util/es/Dom/dynamicCSS.js')) return null;
    const from = 'var csp = option.csp,';
    if (!code.includes(from)) throw new Error('rc-util dynamicCSS 的写法变了，补丁要重新对');
    return code.replace(from, 'var csp = option.csp || { nonce: (document.querySelector(\'meta[name="csp-nonce"]\') || {}).content },');
  },
});
// 打包完把源码哈希写进 dist，CI 用它检查提交的 dist 没有过期（见 source-hash.mjs）。
const stampSource = () => ({
  name: 'stamp-source-hash',
  closeBundle() { writeFileSync('dist/source-hash.txt', sourceHash() + '\n'); },
});

export default defineConfig({
  base: '/web/',
  plugins: [react(), defaultNonceForInjectedStyles(), stampSource()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        // 组件库单独一块，换页面代码时它的缓存不失效
        manualChunks: (id) => (id.includes('node_modules') && !id.includes('echarts') && !id.includes('zrender') ? 'vendor' : undefined),
      },
    },
  },
});
