# ShiftKey UI 原型 v2 / ShiftKey UI prototypes v2

## 中文

这是什么：两个可点击的界面原型，用来评审改版方向。
- `pool/`：号池管理页（Ant Design），10 个页面，中英文、深浅色、手机宽度。详见 [pool/README.md](pool/README.md)。
- `sidebar/`：侧边栏页面（纯静态 HTML），含各种状态与弹窗。详见 [sidebar/README.md](sidebar/README.md)。
- `background-pool-loop-probe-check.md`：背景报告，检查 `feat/pool-loop-probe` 分支（可选阅读）。

怎么打开：
- 号池页：安装 Node.js 后，双击 `pool/open.cmd`（用已提交的 `pool/dist` 起本地小服务，不需要安装依赖）。要改源码时：在 `pool/` 里 `npm install`，再 `npx vite build`。
- 侧边栏：双击 `sidebar/index.html`，或 `sidebar/open.cmd`。

注意：只是假数据原型，不连任何后端，不改产品代码。登录页里的账号、密码、飞书 ID 等全是演示用假值。
需要后端新接口的功能（原型里是模拟的）：见两个子 README 里关于“后端接口 / 需要后端”的部分。

## English

What it is: two clickable UI prototypes for design review.
- `pool/`: pool admin pages (Ant Design), 10 pages, zh/en, light/dark, mobile width. See [pool/README.md](pool/README.md).
- `sidebar/`: the sidebar page (plain static HTML) with its states and dialogs. See [sidebar/README.md](sidebar/README.md).
- `background-pool-loop-probe-check.md`: background report on the `feat/pool-loop-probe` branch (optional).

How to open:
- Pool admin: with Node.js installed, double-click `pool/open.cmd`. It serves the committed `pool/dist` locally; no install needed. To change the source, run `npm install` then `npx vite build` in `pool/`.
- Sidebar: open `sidebar/index.html` or run `sidebar/open.cmd`.

Notes: these are fake-data prototypes. They call no backend and change no product code. All accounts, passwords and Feishu IDs shown are demo values.
Features that would need new backend endpoints are mocked here; the lists are in the two sub-READMEs above.
