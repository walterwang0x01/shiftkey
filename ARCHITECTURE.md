# ShiftKey 架构速览

一张图说清各模块怎么接在一起。细节以各文件 docstring 为准。

## 分层

```
Kiro Crew 网关
  └─ apps/shiftkey（本 App）
       ├─ ui/                页面（打包成 dist/index.mjs，app.json 声明）
       ├─ backend/server.py  HTTP 后台：GET_ROUTES / POST_ROUTES 路由表 → 处理函数
       │    ├─ 验签 proxy_guard（网关代理的 v2 签名，/health 免签）
       │    ├─ 运行检查 running_check / process_check（Crew 有没有对话在跑）
       │    └─ 手动切换 manual_switch（切完核对，没生效照留底换回）
       ├─ backend/account_store.py  账号备份存取（token/devreg/auth_kv/state/whoami）
       │    ├─ backup_files / backup_crypto  备份加密（SKENC1，钥匙在钥匙串/DPAPI）
       │    ├─ kiro_db                       kiro-cli data.sqlite3 的读写（sqlite3 CLI 优先，Python 兜底）
       │    ├─ keychain                      钥匙串访问（各 OS 一个实现）
       │    └─ os_select → os_mac / os_linux / os_windows   平台层（路径、浏览器、通知、区域选择方式）
       ├─ backend/pool_state.py     账号池状态：每账号×每区域的读数、提醒、手动 use_slot
       │    ├─ pool_credits         直接调 Kiro 接口读额度（不开 kiro-cli），令牌内存缓存 + 写回
       │    ├─ auto_switch          自动切换（到切换线就换下一格）
       │    └─ daily / usage_history / usage_curve / usage_export   用量记录与导出
       ├─ backend/crew_vault.py     把 kiro-cli 当前登录同步进 Kiro Crew 自己的 vault（只给 access_token）
       │    └─ crew_hooks           网关 on_startup 拉起同步守护（macOS / Windows）
       ├─ backend/login_flow.py     登录新账号/重新登录（单独 HOME + 无痕窗口 + 区域选择）
       ├─ backend/export_import.py  账号备份整包导出/导入（.skex，AES-256-GCM）
       ├─ backend/pool_client.py + pool_agent.py   号池设备端（借号/续租/换号，配合 poolsvc 服务端）
       └─ backend/bridge_*  模型网关（P1）：账号库 bridge_accounts（DPAPI 密封凭据）、
            厂商适配器 bridge_vendors（统一 probe/quota/checkin）、
            MCP 服务 bridge_mcp（stdio 只读三件套）；页面入口 ui/dist/bridge.mjs
```

## 关键约定

- **一个账号** = 同一邮箱 + 同一公司登录地址（login_key）；Kiro 区域是账号上的一个开关。
- **切换的事务性**：`switch_check.take` 内存留底 → 写库 → `whoami` 核对 → 不对就 `restore` 原样写回。
- **平台差异只写在 os_*.py**：`profile_select_mode()` 返回 `PICK_PTY`（Mac/Linux 走 kiro-cli 选择器）
  或 `PICK_STATE`（Windows 直写 state 表，见 `pool_state._select_profile_verified` 的 win32 收窄）。
- **原子写**：所有落盘走 `backend/atomic.py`（临时文件 → chmod → replace）。
- **测试**：`tests/run_windows_suite.py`（Windows 用例，CI: windows-test）、
  `tests/run_posix_suite.py`（其余用例，CI: posix-tests）、poolsvc 服务端用例也在 posix 里。
- **路由**：`server.py` 里新增接口 = 写一个 `_post_xxx(h)` 处理函数 + 在 `POST_ROUTES` 加一行。
