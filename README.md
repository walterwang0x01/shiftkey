# ShiftKey

Unofficial. Not affiliated with or endorsed by Amazon, AWS or Kiro. Kiro is a
trademark of Amazon.com, Inc. or its affiliates.

ShiftKey is a Kiro Crew sidebar app that stores several `kiro-cli` logins,
switches between them by hand, and shows the credits left for each account and
each Kiro region.

## What it does

- Saves the `kiro-cli` login of every account you add.
- Switches the account and the Kiro region by hand. Nothing switches by itself.
- Shows the credits left and the overage estimate for each account and region.
- Sends a reminder when a slot reaches 95%, runs out, or starts overage.

## Who it is for

Your own accounts, or accounts your organization gives you, for example one
personal account and one work account. Do not use it to get around credit
limits, and do not use other people's accounts. Check that your Kiro plan terms
allow this before you use it. You use it at your own risk.

## Requirements

- macOS
- Kiro Crew
- `kiro-cli`
- Google Chrome

"Log in a new account" and "Log in again" open a Chrome incognito window. The
first time, macOS asks whether Kiro Crew may control Chrome. Choose OK. The
interface is currently Chinese only.

## Install

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.0.0
kirocrew app enable shiftkey
```

Enabling for the first time opens an authorization window. A third-party app
runs with the same permissions as Kiro Crew and has no sandbox. Install only
apps you trust.

## Update

Follow the instructions printed at the end of the install command, then run:

```
kirocrew app update shiftkey
```

## Data and security

- Backups live in `~/.shiftkey` (directory mode 700, files mode 600). They
  contain login credentials. Treat them like a password.
- Export files are encrypted with the password you set. Do not send them to
  anyone, and do not commit them to git.
- ShiftKey reads and writes two keychain items that belong to `kiro-cli`:
  `kirocli:odic:token` and `kirocli:odic:device-registration`.
- It connects to `management.us-east-1.kiro.dev` and
  `management.eu-central-1.kiro.dev` to read the regions and credits of an
  account, and to `oidc.<region>.amazonaws.com` to refresh the login stored by
  `kiro-cli`. Requests identify the client as ShiftKey.

## One switching tool per machine

Use only one account switching tool on a machine at a time. They all switch the
same `kiro-cli` login.

## Development

Run the tests with Python 3 from the standard library only:

```
python3 -s -m unittest discover -s tests
```

Check the page sources:

```
for f in ui/dist/*.mjs; do node --check "$f"; done
```

---

# ShiftKey（简体中文）

非官方项目。与 Amazon、AWS、Kiro 无关，也未获其认可。Kiro 是
Amazon.com, Inc. 或其关联公司的商标。

ShiftKey 是 Kiro Crew 的侧边栏应用：保存多个 `kiro-cli` 的登录，手动切换账号和
Kiro 区域，显示每个账号每个区域还剩多少额度。

## 它做什么

- 保存你添加的每个账号的 `kiro-cli` 登录。
- 手动切换账号和 Kiro 区域。不会自己切换。
- 显示每个账号、每个区域还能用多少额度，以及超额估算。
- 某一格到 95%、用完或开始超额时提醒你。

## 给谁用

你自己的账号，或者你的组织分给你的账号，比如一个个人号、一个公司号。不要用它
绕开额度限制，也不要用别人的账号。使用前自己确认你的 Kiro 方案条款允许，风险
自负。

## 需要

- macOS
- Kiro Crew
- `kiro-cli`
- Google Chrome

「登录新账号」和「重新登录」会打开 Chrome 无痕窗口。第一次 macOS 会问要不要让
Kiro Crew 控制 Chrome，要点「好」。界面目前只有中文。

## 安装

```
kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref v1.0.0
kirocrew app enable shiftkey
```

第一次启用会弹出授权窗口。第三方 App 和 Kiro Crew 用同样的权限运行，没有沙箱。
只装你信任的 App。

## 更新

照安装命令最后打印的说明做，然后运行：

```
kirocrew app update shiftkey
```

## 数据和安全

- 备份在 `~/.shiftkey`（目录权限 700，文件权限 600）。里面有登录凭证，要和密码
  一样保管。
- 导出文件用你设的密码加密。不要发给别人，也不要提交到 git。
- ShiftKey 会读写钥匙串里 `kiro-cli` 的两条记录：`kirocli:odic:token` 和
  `kirocli:odic:device-registration`。
- 它会联网访问 `management.us-east-1.kiro.dev` 和
  `management.eu-central-1.kiro.dev`（读账号能用的区域和额度），以及
  `oidc.<区域>.amazonaws.com`（用 `kiro-cli` 存的登录续期）。请求里的客户端标识
  写的是 ShiftKey。

## 一台电脑只用一个切换工具

一台电脑上同时只用一个账号切换工具，它们切的是同一个 `kiro-cli` 登录。

## 开发

只用 Python 标准库跑测试：

```
python3 -s -m unittest discover -s tests
```

检查页面源码：

```
for f in ui/dist/*.mjs; do node --check "$f"; done
```
