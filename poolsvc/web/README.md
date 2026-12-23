# 号池管理页（poolsvc/web）

React 18 + Ant Design 5 + Vite。源码 `src/`，打包产物 `dist/`（要提交，部署用 `git archive`，服务器上没有 node）。

```
npm ci --ignore-scripts
npm test           # 纯函数单元测试
npm run build
```

`npm run build` 会把源码哈希写进 `dist/source-hash.txt`；CI 的 `npm run check-dist` 重新算源码哈希，对不上就失败。所以改了源码后要重新打包并提交 `dist/`。不逐字节比较 dist：同一份源码在不同系统上压缩后的变量名和文件名哈希可能不同（功能一样）。

## 安全约定

- 脚本里不用 innerHTML、eval，不写 localStorage、sessionStorage、document.cookie。
- 服务端每次请求换一个 nonce：写进 CSP 的 `style-src 'self' 'nonce-…'`（没有 `unsafe-inline`）和 `index.html` 的 `<meta name="csp-nonce">`；Ant Design 用同一个 nonce 插样式。

## 待后端

后端还没有对应接口的功能，页面里保留位置，按钮是灰的并标「待后端」，不做假功能：

- 每日用量曲线（总览、报告、账号展开行）
- 强制收回单台设备借的号
- 导出 CSV（账号、人员和设备、报告、审计）
- 批量操作（账号、人员和设备、自动切换设置）
- 告警忽略（总览的「忽略」；现在要处理掉原因，告警才会消失）
- 审计按对象模糊搜索（接口只有 target 精确匹配）