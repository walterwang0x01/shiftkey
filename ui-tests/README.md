# ShiftKey 界面测试

jsdom + 固定版本 React，真实挂载 `../ui/dist` 的页面，fetch 换成假路由。
不起服务、不联网、不碰 ~/.shiftkey 和钥匙串。

跑法（需要 Node 22+）：

    cd ui-tests && npm ci && npm test

新流程：在 `tests/` 加 `xxx.test.mjs`，用 `tests/harness.mjs` 的 `mountPage(假路由)`。
没配假响应的接口会直接报错，不会悄悄放过。

## 约定

- 轮询类流程：测试里 `mock.timers.enable({ apis: ["setInterval", "setTimeout"] })`，再用 `tick(mock, 毫秒)` 推进。结束时 `mock.timers.reset()`。
- 同一接口要按次序回不同内容：`seq(a, b, c)`。
- 断言元素不存在用 `gone(el)`，取文字用 `txt(el)`。不要写 `assert.equal(el, null)`：失败时它会打印整个 DOM，慢到像卡死。
- CI：`.github/workflows/ui-tests.yml`，三系统，Node 22.14.0。
