# Changelog

所有 notable 变更记录在此。版本号与 `app.json` 一致；tag 形如 `v1.12.0`。

## 1.12.0 - 2027-01-02

### 新增

- 模型网关 P1（测试版）：多厂商账号库 `bridge_accounts.py`（SQLite + DPAPI/Keychain 密封凭据、状态机、额度/签到记录、事件流）；厂商适配器框架 `bridge_vendors.py`（WorkBuddy / WorkBuddy AI / Loomy 骨架，端点验证前不发真实请求）；MCP stdio 服务 `bridge_mcp.py`（`bridge_status` / `bridge_list_accounts` / `bridge_checkin` 只读三件套）；页面新增「模型网关」入口（账号表、添加、巡检、签到协助、删除）。对话接入（P2）与自动切换（P3）不在本版。

## 1.11.3 - 2027-01-01

### 性能

- 账号池额度刷新并行化：各账号用小线程池（最多 4 个）并发读取，`_fresh` 令牌缓存加锁；7 个账号 14 格的刷新时间约缩短到 1/3。
- `current_for_display` 加 stale-while-revalidate：whoami 网络失败时页面先回上一次的邮箱并起后台线程重试，列表不再干等网络。
- `whoami.json` 解析按（路径, mtime, 大小）缓存，账号列表重复读盘减少。

### 结构

- `server.py` 路由改为 `GET_ROUTES` / `POST_ROUTES` 表驱动，各分支搬进独立处理函数；验签与 /health 探活留在 Handler。
- 新增 `backend/atomic.py` 统一原子写；`pool_state` / `notes` / `usage_history` / `account_store` 的四份重复实现改用它。
- `/api/list` 一次读 `pool.json` 计算过期账号，不再重复读盘。

### 文档 / CI

- 新增 `ARCHITECTURE.md`；`CHANGELOG.md` 从本版开始维护。
- 新增 `posix-tests` workflow（ubuntu 跑全部非 Windows 用例，含 poolsvc 服务端用例），补上原先只有本地能跑的 POSIX 用例缺口。

## 1.11.2 - 2026-12-27

- 切换前先用备份里的刷新令牌续期访问令牌并写回备份；号池短期令牌过期时给出明确提示。
- 切换后 whoami 核对重试 8×0.75s，减少网络抖动误回滚；未登录回滚使用专用文案。
- `PICK_STATE` 直写 state 表仅限 Windows；Linux 恢复 kiro-cli 选择器路径。
- 池子续期后的访问令牌总是写回备份 / kiro-cli 库；Windows 号池设备令牌用当前用户 DPAPI 加密。

## 1.11.1 - 2026-12-26

- Windows 支持回归修复（DPAPI 备份钥匙、无痕窗口、进程检查、号池令牌权限位）。
- crew vault 同步：网关 lifecycle hooks 拉起守护线程，把 kiro-cli 当前登录的 access_token 同步进 Kiro Crew。
