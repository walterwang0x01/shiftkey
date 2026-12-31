# Key 账号池（Kiro API Key / `ksk_`）说明

> 默认关闭（`keypool_enabled=0`）。开启前**必须**先完成 B00 实测并满足通过条件。

## 1. 用途与边界

给公司服务器上由 Loopool（或其它执行器）拉起的**官方 `kiro-cli` 无头模式**提供 `KIRO_API_KEY`。与旧的登录账号池（存 OAuth 令牌、下发登录包给设备）**并存**，互不改表。

- 只用官方 `ksk_` Key + 官方 `kiro-cli chat --no-interactive`；**不要**把 Key 或订阅路由给第三方模型网关/反代（Kiro 条款不允许第三方 harness 路由订阅）。
- Key 只借给 `kiro-cli` 子进程环境变量，不写 `data.sqlite3`（已登录会话优先级高于 `KIRO_API_KEY`）。
- 一个 Key 同一时刻只借给一个执行者（数据库部分唯一索引 + 客户端在本地到期时刻强停；号池侧宽限期只用于等待停进程，不借给别人）。

## 2. 开启步骤

1. 管理员在 Kiro 控制台打开 API Key 生成开关（组织 profile 默认关闭）。
2. 用专门的测试账号生成一把测试 Key，先在任意服务器上跑 B00：
   ```bash
   python3 scripts/keypool_b00.py --key-file /path/to/test-ksk --profile-arn <ARN> --json-out /tmp/b00.json
   ```
   要求输出 `required_passed: true`（T1、T2、T3、T4、T8、T9 通过）。`scripts/keypool_b00.py` 随备份/基础 PR 提供；若单独部署本 PR，也可从该分支取此文件。
3. 在管理网页「Key 账号」页打开总开关（也可用接口 `PUT /api/v1/admin/keys/settings` `{ "changes": { "keypool_enabled": 1 } }`）。
4. 添加 Key：填别名、`ksk_`、月度额度、重置日期（可选，默认自然月 1 号 UTC 重置）、可用模型列表（可选但强烈建议填），**必须勾选确认已在 Kiro 侧关闭超额/自动加购扣费**。
5. 创建执行端专用设备令牌（默认 `max_leases=1`，即一台 runner 同时最多持有 1 个 Key 租约），把只显示一次的令牌写入 runner 上权限 `0600` 的文件。

## 3. Loopool 对接配置（在 runner / 平台进程环境）

- `LOOPOOL_KEYPOOL=1`
- `LOOPOOL_KEYPOOL_URL=https://<号池地址>`
- `LOOPOOL_KEYPOOL_TOKEN_FILE=/run/secrets/keypool-token`（0600 文件；**不要**把令牌放进环境变量）
- `LOOPOOL_KEYPOOL_FALLBACK=wait`（默认：领不到 Key 有限退避等待后节点失败；设为 `legacy` 可在号池明确关闭 Key 功能时退回旧 OAuth 登录复制——前提是服务器仍保留有效登录）

## 4. 额度记账与限流策略（保守模式）

- `ksk_` 不保证能直接调用控制面 `GetUsageLimits`（B00 的 T5 专门验证；默认 `keypool_quota_read=0` 不依赖它）。
- 运行端通过流里的 `turn_credits`（本次调用增量）在释放租约时上报 `trusted=true` 累加进 Key 账本；拿不到本次用量时上报 `trusted=false`，只记流水不累加主账，由人工校准补。
- 停借线：`quota_limit * stop_pct / 100 - node_reserve`（默认 95% 与预留 50）。建议同时保留**小时滚动限流** `keypool_spike_per_hour`（默认 200 credits/小时）作为兜底防线：单小时自报用量超阈值会自动冷却并触发 `key_spike` 告警。
- 到换号线只让续租返回 `switch_next`（当前节点跑完再换），**不在工具执行中途换 Key**。
- `quota_error` 先冷却并计数，连续 `quota_fail_n` 次且账本接近停借线 90% 才转 `exhausted`；重置周期到来自动清零恢复。
- 每把 Key 超过 24 小时未人工校准会出 `key_stale` 提醒；告警恢复时自动发恢复卡片。

## 5. 模型过滤

- 添加 Key 或点页面「模型」按钮可维护该 Key 可用模型 ID 列表（例如 `["auto", "claude-sonnet-5.5", "claude-haiku-5.5"]`）。B00 输出也带有 `models_available_sample` 可直接复制。
- 租约请求带 `model` 时，只借给模型列表包含该模型的 Key；未设置模型列表的 Key 默认仍可借（设置 `keypool_require_models_known=1` 后只允许已明确录入模型列表且匹配的 Key）。用于把 `loopool-04` 这类服务端无 Claude 的 Key 排除在 Claude 任务之外。

## 6. 权限与安全

- Key 专用令牌（`key_devices.token_hash` 存哈希）与旧 `devices` 令牌互不相通：互调对方接口都返回 401。专用令牌只能调 `/api/v1/keys/lease`、续租、释放，调不了管理接口和旧租约接口。
- 开关关闭时：除 `/api/v1/admin/keys/enabled` 外所有 Key 接口返回 **503 `keypool_disabled` 并带 `Retry-After: 30`**。开关由开启改关闭的 `PUT settings` 本身返回 200 并返回最新设置。
- 审计中不出现明文 Key：库只存 SHA-256 前 16 位指纹 `key_fp`，`audit` 模块对字符串中的 `ksk_...` 也做兜底打码；明文 Key 用 AES-256-GCM 加密（AAD 绑定 key id）落库，库备份不含密钥文件。
- 沙箱/容器内运行 agent 时其工具进程理论上能读到自身环境变量里的 `KIRO_API_KEY`（B00 的 T8 验证并记录）：Key 不自动过期，请定期轮换、不用时在 Kiro 网页撤销，并依靠小时用量突增熔断限制损失。非沙箱的 runner 上同系统用户的代理进程也能读到 runner 令牌文件，建议生产开启 runner 沙箱或用独立系统用户运行 runner 守护进程。
