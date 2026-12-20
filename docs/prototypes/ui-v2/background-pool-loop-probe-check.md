verdict: fail

分支：feat/pool-loop-probe（仓库 walterwang0x01/shiftkey，最新提交 f6116f9，"S2: …"）。
一句话结论：功能基本写完，但没有被完整验证过；在本机 Windows 上原样不能启动；用一个临时绕过才跑起来，接口都正常。这不代表 Linux 上有问题，只是我这里没有 Linux 或 Docker 可验证。

## 一、做完没有

分支里没有计划文件或待办清单，只有提交记录、DEPLOY.md 和代码里的 `shortcut:` 注释。我只能按提交记录核对：

| 编号 | 状态 | 内容（提交记录原话大意） |
|---|---|---|
| A–H（早期） | 做完 | 配额按区域、一设备一租约、按槽停借、一键安装服务器、页面登录、Feishu 登录 |
| T35、T37、T39、T40 | 做完 | 告警名、重置日、V3 用量读取等 |
| T50-1 到 T50-9 | 做完 | 新页面样式、总览、账号、人员、设备设置、引导 |
| J-1 到 J-5 | 做完 | 设备只拿短令牌，长令牌留在池里，池自己刷新 |
| S1–S7 | 提交里都有 | S1 快过期的号不借；S2 短令牌只在切走时更新本地备份；S3 刷新用比较后写入；S4 令牌寿命封顶 3600 秒；S5 备份文件 0600；S6 部署手册加回滚；S7 安装脚本不再中途退出 |
| M1、M2、M3 | 提交里都有 | M1 池剥不了的令牌不发；M2 部署手册写已知限制；M3 设备确认绑浏览器 cookie（在 T37 里） |
| loopprobe | 做完 | 试平台入口：自签证书、空库、/probe、/health、转发到池 HTTPS（8080 → 8443） |

注意：S1–S7 在分支里有好几组（T35-S1…S8 和后面的 S1…S7），不是同一批；没有清单说明"计划一共几项"，所以我不能保证"全部计划项都做了"。

已写明的已知限制（DEPLOY.md 第 11 节 + 代码里的 `shortcut:`）：
- 批准服务器加入的人可能就是主人；只有一位管理员时等于自己批准自己。
- 登记接口的限速用 `X-Forwarded-For` 头，客户端可以每次换值绕开。
- 设备拿到的令牌约 60 分钟失效；真正失效时间以 AWS 为准。
- Kiro 登录会话放在进程内存里，服务重启就作废。
- 停借次数按告警记录数算，没有单独的表。
- 群成员最多翻 200 页。
- 租约的"标签"目前只存不过滤。
- 读数 2 小时算过期，是先定的数。

还有一个我这次发现的、没写在文档里的问题（见下，Windows 上池服务启动不了），不过部署目标是 Ubuntu，所以可能算不上问题。

## 二、验证没有

**GitHub CI（读自 GitHub API）**
- 配置只有两个：`ui-tests`（前端 node 测试，三个系统）和 `windows-test`（只跑 `test_os_windows*.py`）。
- **CI 不跑号池服务的 Python 测试（poolsvc、loopprobe 那些）。** 所以这条线没有被 CI 验证过。
- 最近一次（提交 f6116f9，12-18 17:25Z）：
  - windows-test：success
  - ui-tests：failure，但细看只有 macOS 那一格是 "cancelled"（被取消），Windows 和 Ubuntu 都是 success。不是测试失败。
- 前几次：ui-tests 有一次 failure（4e3d017，同样未细查），其余全 success。
- 运行页：https://github.com/walterwang0x01/shiftkey/actions/runs/50349136330

**本机跑测试**（Python 3.11.5，venv 在 `%TEMP%\skvenv`，cryptography 51.0.1，命令 `python -m unittest discover -s tests`）
- 全部：跑了 2475 个，失败 74，出错 643，跳过 6。耗时约 10 分钟。
- 号池相关的 `test_poolsvc*` 单独看：573 个，失败 5，出错 67（用了临时绕过之后）。
- `loopprobe` 的 2 个测试文件：9 个全过。
- 失败原因（我查到的）：
  1. 池服务要求密钥文件权限是 0600，Windows 没有这个权限位，所以直接拒绝启动、测试出错。大头在这。
  2. 池服务生成密钥时没按二进制写；Windows 会把随机字节里的 0x0A 变成 0x0D 0x0A，密钥变成 33 字节，服务就说"密钥必须正好 32 字节"。这是随机的，约每 8 次会撞上一次（我的第一次启动就撞上了）。
  3. 另有 `AssertionError: 438 != 384`（权限断言）、`FileNotFoundError`（找不到 bash 等命令）、`UnicodeDecodeError`（Windows 编码）等，都像是 Windows 环境问题。
- 这些我没在 Linux 上对照过，所以"在 Linux 上会全过"只是推测，没有证据。

## 三、演示结果

环境：Windows，无 Docker（`docker` 命令不存在），所以用本机 Python 直接跑。数据都在 `%TEMP%\skdata`，是空池、自签证书、临时管理员账号，没有任何真实账号或凭据，也没连 Kiro 生产接口。

**1. 原样启动（失败）**
```
python -m loopprobe.entry
[loopprobe] poolsvc exited rc=2; probe keeps running on 8080
拒绝启动：key file mode must be 0600: ...\skdata\pool.key
```
探测口 8080 还活着，但池服务本身没起来。另一次是：`拒绝启动：key file must hold exactly 32 bytes`（上面第 2 点）。

**2. 临时绕过后启动（成功）**
我在仓库外写了 `%TEMP%\serve_demo.py`：只把"权限必须 0600"这一项检查关掉，再启动 `poolsvc.main serve`，端口 18443；同时另起 `loopprobe.entry` 做 8080 探测口。没改仓库。

```
> curl.exe -sk -i https://127.0.0.1:18443/health
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8
Cache-Control: no-store
X-Content-Type-Options: nosniff

{"status": "ok", "version": "0.1.0", "time": "2026-12-20T12:55:36Z"}

> curl.exe -s -i http://127.0.0.1:8080/health
HTTP/1.0 200 OK
Content-Type: text/plain

probe-ok

> curl.exe -s http://127.0.0.1:8080/probe
{
 "started_at": "2026-12-20T12:55:09.426654+00:00",
 "boot_count_in_volume": 1,
 "marker_existed_at_boot": false,
 "pool_key_existed_at_boot": true,
 "pool_db_existed_at_boot": true,
 "fake_secret_env_present": "没有",
 "feishu_open.feishu.cn:443": "ok",
 "pool_health_https_inside_container": "200 {\"status\": \"ok\", \"version\": \"0.1.0\", \"time\": \"2026-12-20T12:55:36Z\"}"
}
（"boots" 列表省略）

> 管理页 GET https://127.0.0.1:18443/login
login page 200 text/html; charset=utf-8 916B

> 经探测口转发 GET http://127.0.0.1:8080/
root via probe port 200 text/html; charset=utf-8 768B

> GET /web/app.js
200 text/javascript; charset=utf-8 3257B

> GET /api/v1/me（不带令牌）
HTTP/1.1 401 Unauthorized
{"code": "token_missing", "message": "没有带设备令牌", ...}

> POST /login（临时 admin，表单带 form_token），Cookie 值已隐去
HTTP/1.1 302 Found
Location: /
Set-Cookie: pool_session=<hidden>; Path=/; Max-Age=28800; Secure; HttpOnly; SameSite=Strict

> GET /api/v1/web/session（登录后）
{"person": {"person_id": "p_local_admin", "name": "管理员（本地账号）", "role": "admin"}, "csrf_token": "…", "local_login": true, "must_change_password": true}

> GET /api/v1/web/overview（还没改初始密码）
{"code": "password_change_required", "message": "先改掉初始密码", ...}

> PUT /api/v1/web/password（改掉临时密码）
{"changed": true, "other_sessions_ended": 0}

> GET /api/v1/web/overview（空池）
{"available_accounts": 0, "stopped_accounts": 0, "needs_relogin_accounts": 0, "online_devices": 0, "month_usage_total": 0, "open_alerts": [], "regions": []}

> GET /api/v1/web/accounts（空池）
{"items": [], "next_cursor": null}
```
没有测试"借号"接口（它需要设备令牌，要走 Feishu 登录，我没有）。

**3. 收尾**
两个进程已停；停后 `curl http://127.0.0.1:8080/health` 返回码 7（连不上）。
临时文件在 `%TEMP%` 下（`sk`、`skvenv`、`skdata`、`serve_demo.py` 等），用户可自行删除。仓库未改、未推送。

## 判断 verdict: fail 的理由
- 在 Windows 上原样不能启动；测试大批出错。
- CI 没覆盖号池服务的 Python 测试，分支没有自动化证据证明它对。
- 绕过 Windows 问题后，服务启动、登录、管理页、空池接口都正常。部署目标是 Ubuntu，所以很可能没问题，但需要在 Linux 或 Docker 上跑一次才能确认。

## 用户自己怎么再启动一次
Windows 上要用绕过方式（示例，在 PowerShell 里，数据目录会放在 %TEMP%\skdata，已存在）：
```
cd $env:TEMP\sk; $d="$env:TEMP\skdata"; $env:PYTHONUTF8=1; $env:POOL_DATA_DIR=$d; $env:POOL_PORT="18443"; $env:POOL_CERT_FILE="$d\tls\server.crt"; $env:POOL_KEY_FILE="$d\tls\server.key"; ..\skvenv\Scripts\python ..\serve_demo.py
```
然后浏览器打开 https://127.0.0.1:18443/login（证书是自签，要点"继续访问"）。管理员初始密码已改，如要重来先删 `%TEMP%\skdata`。
在 Linux 或有 Docker 的机器上更直接：`docker build -t pool-probe . && docker run --rm -p 8080:8080 pool-probe`，再打开 http://127.0.0.1:8080/probe（我没有验证这条）。
