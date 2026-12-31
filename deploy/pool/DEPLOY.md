# 池服务部署手册

照着做。每一步开头写了在哪台机器执行。

三台机器：

| 名字 | 是什么 |
|---|---|
| 你的 Mac | 打代码包、传文件 |
| 池服务器 | 测试服务器（Ubuntu 24.04），跑池服务 |
| 备份机 | 另一台机器，放数据库备份 |

下面用到的尖括号内容要换成真实值：`<池服务器>` 是池服务器的地址，`<备份机>` 是备份机的地址。

## 1. 取代码包

在你的 Mac 上执行，目录是 ShiftKey 仓库：

```bash
cd <ShiftKey 仓库目录>
git archive --format=tar.gz --prefix=shiftkey/ -o /tmp/shiftkey-pool.tar.gz HEAD poolsvc deploy/pool backend app.json
scp /tmp/shiftkey-pool.tar.gz ubuntu@<池服务器>:/tmp/
```

成功：`scp` 打印传输完成，没有报错。包内必须带 `backend/`（号池登录与设备令牌模式共用 `backend/kiro_oidc.py`，客户端升级包也用 `backend/pool_build.py`）；缺了 `backend/kiro_oidc.py` 号池服务起不来。

## 2. 装环境

在池服务器上执行：

```bash
sudo apt-get install -y python3 python3-cryptography sqlite3
sudo mkdir -p /opt
sudo tar -xzf /tmp/shiftkey-pool.tar.gz -C /opt
python3 -c "import cryptography; print('cryptography ok')"
```

成功：最后一行打印 `cryptography ok`。

建服务用户和目录：

```bash
sudo useradd --system --home-dir /var/lib/shiftkey-pool --shell /usr/sbin/nologin shiftkey-pool
sudo mkdir -p /etc/shiftkey-pool/tls
sudo mkdir -p /var/lib/shiftkey-pool
sudo chown shiftkey-pool:shiftkey-pool /var/lib/shiftkey-pool
sudo chmod 700 /var/lib/shiftkey-pool
```

成功：没有输出。

## 3. 写配置

在池服务器上执行：

```bash
sudo cp /opt/shiftkey/deploy/pool/pool.env.example /etc/shiftkey-pool/pool.env
sudo chmod 600 /etc/shiftkey-pool/pool.env
sudoedit /etc/shiftkey-pool/pool.env
```

在编辑器里填写空着的值（飞书应用密钥、告警群机器人地址等）。密钥只在编辑器里填，不要写进命令行。

只看有哪些键，不看值：

```bash
sudo cut -d= -f1 /etc/shiftkey-pool/pool.env
```

成功：打印 10 个键名，从 `POOL_DATA_DIR` 到 `POOL_ALERT_WEBHOOK`。

上线后，飞书参数、公网地址和告警群机器人地址也可以在管理网页的「敏感参数」页改，只有管理员能进。那里设的值用 `pool.key` 加密后存进数据库，优先于 `pool.env`，保存后马上生效。密钥类的值保存后不再显示。飞书参数也可以先不填：用第 5 步生成的本地管理员账号 `admin` 在 `https://<池服务器>:8443/login` 用用户名密码登录，再到「敏感参数」页填。飞书用户的角色仍然来自飞书群。

如果在网页里填错了飞书参数，导致没人能登录，在池服务器上执行下面两条，清掉网页里设的值，回到 `pool.env`：

```bash
cd /opt/shiftkey
sudo -u shiftkey-pool env POOL_DATA_DIR=/var/lib/shiftkey-pool python3 -m poolsvc.main clear-sensitive
sudo systemctl restart shiftkey-pool
```

成功：第一条打印 `已清除 N 项网页里设的敏感参数。…`。只清一项时加 `--name 项名`，比如 `--name feishu_app_secret`。

## 4. 放证书

在你的 Mac 上执行，把公司内网证书传到池服务器：

```bash
scp server.crt server.key ubuntu@<池服务器>:/tmp/
```

在池服务器上执行：

```bash
sudo mv /tmp/server.crt /etc/shiftkey-pool/tls/server.crt
sudo mv /tmp/server.key /etc/shiftkey-pool/tls/server.key
sudo chown shiftkey-pool:shiftkey-pool /etc/shiftkey-pool/tls/server.crt /etc/shiftkey-pool/tls/server.key
sudo chmod 600 /etc/shiftkey-pool/tls/server.key
```

成功：没有输出。

## 5. 初始化

在池服务器上执行：

```bash
sudo chown root:shiftkey-pool /etc/shiftkey-pool
sudo chmod 770 /etc/shiftkey-pool
cd /opt/shiftkey
sudo -u shiftkey-pool env POOL_DATA_DIR=/var/lib/shiftkey-pool POOL_KEY_PATH=/etc/shiftkey-pool/pool.key python3 -m poolsvc.main init
sudo chmod 750 /etc/shiftkey-pool
```

密钥文件放在 `/etc/shiftkey-pool/`，和数据库不在同一个目录，按目录做的备份或快照不会把两者一起带走。上面前两条和最后一条只是让服务用户在 init 时能写入，init 完把目录收回 750。

成功：打印四行，`已生成密钥文件（0600）：/etc/shiftkey-pool/pool.key。...`、`数据库已就绪：/var/lib/shiftkey-pool/pool.db`，以及本地管理员账号的两行：`已建本地管理员账号：用户名 admin，密码 <随机密码>` 和密码文件的位置 `/var/lib/shiftkey-pool/admin-initial-password`。重复执行时第一行变成「密钥文件已存在，保持不动」，不会覆盖，也不再生成管理员密码。

用 `admin` 和这个密码在 `https://<池服务器>:8443/login` 登录，系统会直接打开「修改密码」页，先改成自己的密码。改完后密码文件自动删除。

忘了 admin 密码时，在池服务器上执行下面两条，重新生成一个，旧密码和 admin 已登录的网页马上失效，不用重启服务：

```bash
cd /opt/shiftkey
sudo -u shiftkey-pool env POOL_DATA_DIR=/var/lib/shiftkey-pool POOL_KEY_PATH=/etc/shiftkey-pool/pool.key python3 -m poolsvc.main reset-admin-password
```

成功：打印 `已重置本地管理员账号：用户名 admin，密码 <新随机密码>`。

马上把密钥文件另存两处离线保管。备份不带它，丢了它，库里的令牌就解不开。

在池服务器上执行，看权限：

```bash
sudo ls -l /etc/shiftkey-pool/pool.key
```

成功：权限显示 `-rw-------`，属主 `shiftkey-pool`。用公司批准的方式把这个文件存到两处离线位置。

## 6. 启动

在池服务器上执行：

```bash
sudo cp /opt/shiftkey/deploy/pool/shiftkey-pool.service /etc/systemd/system/shiftkey-pool.service
sudo systemctl daemon-reload
sudo systemctl enable --now shiftkey-pool
sudo systemctl status shiftkey-pool --no-pager
```

成功：状态行是 `active (running)`。

## 7. 查健康

在池服务器上执行：

```bash
curl --cacert /etc/shiftkey-pool/tls/server.crt https://localhost:8443/health
```

成功：返回 `{"status": "ok", "version": ..., "time": ...}`，状态码 200。如果证书名和 `localhost` 对不上，把地址换成证书上的域名。

看日志，确认没有令牌：

```bash
sudo journalctl -u shiftkey-pool -n 20 --no-pager
```

成功：有 `serve 0.0.0.0:8443`，没有报错。

## 8. 每天备份

先在池服务器上手动备份一次。

先让池服务器能免密码登录备份机（只做一次）。在池服务器上执行：

```bash
sudo ssh-keygen -t ed25519 -f /root/.ssh/id_ed25519_pool_backup -N ""
sudo ssh-copy-id -i /root/.ssh/id_ed25519_pool_backup.pub backup@<备份机>
```

在备份机上先建目录：

```bash
mkdir -p /srv/shiftkey-pool-backup
```

在池服务器上执行：

```bash
sudo env POOL_DATA_DIR=/var/lib/shiftkey-pool BACKUP_DIR=/var/backups/shiftkey-pool BACKUP_REMOTE=backup@<备份机>:/srv/shiftkey-pool-backup bash /opt/shiftkey/deploy/pool/backup.sh
```

成功：打印 `已备份：/var/backups/shiftkey-pool/pool-<时间>.db` 和 `已拷到另一台机器：...`。

确认备份机上有文件，在备份机上执行：

```bash
ls -l /srv/shiftkey-pool-backup
```

成功：看到 `pool-<时间>.db`，且没有 `pool.key`。

每天自动跑。在池服务器上执行：

```bash
sudo crontab -e
```

加一行：

```text
17 3 * * * POOL_DATA_DIR=/var/lib/shiftkey-pool BACKUP_DIR=/var/backups/shiftkey-pool BACKUP_REMOTE=backup@<备份机>:/srv/shiftkey-pool-backup /opt/shiftkey/deploy/pool/backup.sh
```

成功：第二天 `ls -l /srv/shiftkey-pool-backup` 多一份。超过 30 份时最旧的自动清掉。

## 9. 恢复演练（上线前一次，之后每季度一次）

在一台不是正式池服务器的机器上演练，或在池服务器上先停服务。下面按池服务器写。

先取回最近一份备份。在池服务器上执行：

```bash
mkdir -p /tmp/restore-drill
scp backup@<备份机>:/srv/shiftkey-pool-backup/pool-*.db /tmp/restore-drill/
ls -1 /tmp/restore-drill
```

成功：列出备份文件。

恢复，需要第 5 步另存的密钥文件副本，下面假设放在 `/root/pool.key.offline`。在池服务器上执行：

```bash
sudo env POOL_DATA_DIR=/var/lib/shiftkey-pool POOL_KEY_PATH=/etc/shiftkey-pool/pool.key BACKUP_DIR=/tmp/restore-drill bash /opt/shiftkey/deploy/pool/restore.sh /root/pool.key.offline
```

成功：打印 `已恢复：/var/lib/shiftkey-pool/pool.db（来自 /tmp/restore-drill/pool-<时间>.db）`。脚本会停服务、放回密钥文件和最近一份库、再启动。如果密钥文件和现有的不一样，脚本报「已存在且和你给的密钥文件不同，不覆盖」并停下，这时先核对密钥。

再查一次健康：

```bash
curl --cacert /etc/shiftkey-pool/tls/server.crt https://localhost:8443/health
```

成功：返回 `"status": "ok"`。设备下次续租会自动恢复。

演练完删临时文件：

```bash
rm -rf /tmp/restore-drill
```

## 10. 回滚到旧版本

发布升级前先手动备份一份数据库文件（例如 `sudo cp -p /var/lib/shiftkey-pool/pool.db /var/lib/shiftkey-pool/pool.db.before-upgrade`）。有些升级只给表加列，不会自动备份。

升级后的第一次启动会先把旧库备份到 `pool.db.v<旧版本>-backup`（权限 0600），再改表结构。新版把 `used_delta` 的主键改成了 `(day, account_id, region)`，旧版代码写用量时找不到对应的主键会报错，所以不能只退镜像。回滚的顺序：

1. 停服务：`sudo systemctl stop shiftkey-pool`（容器部署就停容器）。
2. 用备份覆盖库：`sudo cp -p /var/lib/shiftkey-pool/pool.db.v1-backup /var/lib/shiftkey-pool/pool.db`。覆盖前先把现在的库另存一份，回滚后新版写进去的数据（租约区域、设备设置、服务器登记）只在那一份里。
3. 再退镜像或代码包到旧版本，启动并查健康（第 7 节）。

回滚后设备下次续租会重新借号；备份之后产生的用量记录丢失。

## 11. 已知限制和取舍

| 项 | 说明 |
|---|---|
| 批准服务器的人可以是它的负责人本人 | 现在只有一位管理员，若禁止「批准人 = 负责人」，他就批不了自己名下的服务器。管理员多于一位时再收紧 |
| 登记接口的限速键取自请求头 `X-Forwarded-For` | 客户端可以每次换一个值，「同来源每分钟 10 次」就不起作用。猜码仍不可行（码约 130 位，全局失败 30 次每分钟锁 5 分钟）。代价是匿名请求每分钟发 30 个错码就能让真正的服务器登记被锁；放在受信的反向代理后面时，由代理覆盖这个头 |
| 设备只拿短期令牌（central 模式） | 设备拿到的访问令牌约 60 分钟有效，长期令牌只在号池，号池每 5 分钟检查、剩不到 35 分钟就刷新。刷新被 AWS 明确拒绝时号标「需重新登录」并告警；吊销设备或人，号池不再续发，设备手里的令牌最晚 60 分钟失效，号不用重新登录。不认识短期模式的旧客户端也只会拿到短期令牌，不会拿到长期令牌。设备令牌模式的号不在此列：见第 13 节，吊销拿过完整包的设备时，响应会列出受影响的号 |
| 吊销后令牌失效的时间 | 库里记的访问令牌有效期封顶 1 小时，但设备手里令牌真正什么时候失效以 AWS 为准：AWS 以后若返回更长的有效期，「最晚 60 分钟」就不成立。号池只能保证不再续发，不能缩短 AWS 已发出的令牌 |
| 账号密码登录的 IP 限频取自 `X-Forwarded-For` 的最后一项 | 号池必须放在会追加 X-Forwarded-For 的反向代理后面，否则 IP 限频不可靠：直接对外时客户端能自己写这个头。同用户名 5 次的限制不受影响 |

## 12. 客户端接入：本机已经装了 ShiftKey 时

接入命令在页面「接入」「服务器」页生成。本机没有 ShiftKey、没有号时，脚本照常装，什么都不问。

本机已经有自己的号，或旧的 shiftkey-watch 在跑时，脚本不报错退出，改成原地升级这一份：从 shiftkey-watch 的 `ExecStart`（Mac 是 launchd plist）找到原来的程序目录，换成号池版，不另装一份。找不到、不是干净的 git 目录、或是 Kiro Crew 自带的 app（`~/.kiro/crew/apps/shiftkey`）时不替换，号池版装到 `~/.shiftkey-pool-client`，结尾写明。

动手前从 `/dev/tty` 问一次：

| 选择 | 做什么 |
|---|---|
| 1 放进号池（默认，直接回车） | 先备份，再用设备令牌把本机每个号放进号池（`sk pool contribute`），全部成功后才停旧服务、清本机的号、接入、借回一个号。任何一个号失败就整体停下，什么都不清 |
| 2 只备份 | 备份后清掉本机的号，接入号池 |
| 3 取消 | 什么都不改，退出码 4 |

无人值守：`--accounts=pool|backup|cancel` 加 `--yes`；`--yes` 不带 `--accounts` 按 pool；读不到终端又没给参数按取消处理。`--home <目录>` 是测试用，借来的号放在单独目录，不碰自己的号，不能和 `--accounts` 一起用。

备份放在 `~/.shiftkey-backup-<时间>`（权限 700）：整个 `~/.shiftkey`、kiro-cli 当前登录文件（Mac：`~/Library/Application Support/kiro-cli/data.sqlite3`；Linux：`$XDG_DATA_HOME/kiro-cli/data.sqlite3`，没设就是 `~/.local/share/kiro-cli/data.sqlite3`）、被停服务清单、原程序的版本。只停 `shiftkey-watch`，不碰别的服务。

撤回：`sh <程序目录>/poolsvc/install_client.sh --restore <备份目录>`。卸掉号池服务，把现在的 `~/.shiftkey` 和 kiro-cli 登录挪到带 `pool-after` 的名字下（不删），放回备份，原程序切回备份时的版本，旧服务开回来。已经放进号池的号不会自动删，要在页面上自己移除。

放进号池的服务端入口：`POST /api/v1/device/accounts/contribute`，只认设备令牌，任何有效设备都能调，但只新建（号池里已有的不覆盖，已移出的回 `removed_in_pool`），令牌包必须带长期令牌（号池要能自己刷新），不收标签和用量，每台设备累计最多 50 个。号的负责人记成接入的人（服务器取登记时选的负责人，个人电脑取设备所属的人），存在 config 的 `account_owner:<号>` 和审计里。

## 容器内自动备份、`POOL_JOBS` 开关与恢复演练（补充）

### 1. 容器内自动备份
容器里通常没有 cron，上面的 `backup.sh` 不会自动跑。内置任务 `pool_backup` 每小时检查一次：距上次成功备份超过 20 小时就用 SQLite 在线备份写一份本地文件。

- 位置：默认 `<POOL_DATA_DIR>/backup`（容器里是 `/data/backup`）。**建议设 `POOL_BACKUP_DIR` 指到独立挂载卷或备份机目录**，不要和库放在同一块云盘上。
- 保留与权限：只保留最近 7 份（只删 `pool-backup-*.db`），备份文件和 `backup_status.json` 权限 `0600`。
- 过期提醒：超过 36 小时没有新的成功备份时，通过现有飞书 Webhook 发文本提醒（每个 UTC 天最多一条）。
- 备份**只含数据库，不含 `pool.key`**。Docker 默认 `POOL_KEY_PATH` 为空时密钥在 `/data/pool.key`（与库同卷）：生产建议显式设 `POOL_KEY_PATH` 指向独立挂载的 0600 密钥文件（例如 `/run/secrets/pool.key`），并离线保管两份。
- 手动立即备份（不停服也可跑）：
  ```bash
  python3 -m poolsvc.main backup --data-dir /data --backup-dir /backup
  ```
  成功打印 `已备份：...` 和「此备份不含 pool.key」提醒；没有 `pool.db` 时返回 2，绝不静默建空库。

### 2. `POOL_JOBS` 备用实例 / 演练开关
设 `POOL_JOBS=off`（或 `0`、`false`、`no`）启动 `serve` 时，本实例只提供 HTTPS 接口与网页，**不启动定时任务线程**（不做令牌刷新、不跑租约过期/告警任务、不写自动备份）。默认不设时正常启动全部任务，行为不变。备用实例上线时务必设置。

### 3. 恢复演练步骤（不碰生产库）
1. 在池服务器上把最近一份备份和密钥复制到独立临时目录（**绝不覆盖生产 `pool.db`**；下面第二行里的 `/run/secrets/pool.key` 换成真实 `pool.key` 路径）：
   ```bash
   mkdir -p /tmp/pool-restore-drill
   cp -p <备份文件路径>.db /tmp/pool-restore-drill/pool.db
   cp -p /run/secrets/pool.key /tmp/pool-restore-drill/pool.key
   chmod 600 /tmp/pool-restore-drill/pool.key /tmp/pool-restore-drill/pool.db
   ```
2. 用独立端口与配置起一台演练实例（`POOL_JOBS=off` 防后台刷新真实账号）：
   ```bash
   POOL_DATA_DIR=/tmp/pool-restore-drill POOL_KEY_PATH=/tmp/pool-restore-drill/pool.key \
   POOL_JOBS=off POOL_PORT=18443 python3 -m poolsvc.main serve --config /etc/shiftkey-pool/pool.env
   ```
   （注意 `pool.env` 若指定了 `POOL_DATA_DIR` 或 `POOL_KEY_PATH` 会覆盖环境变量：请另写一份演练专用 env 文件，确保 `data_dir` 指向演练目录。）
3. 验证：HTTPS `/health` 返回 `status: ok`；用管理员登录演练网页确认账号列表可解密、有正常用量数据。演练**不做真实借号**（避免把生产账号借给演练）。
4. 演练结束后停掉演练进程并清理临时目录，确认生产实例与生产库未被改动。

### 4. Key 模式上线前 B00 实测
仓库新增 `scripts/keypool_b00.py`（只碰临时 HOME，绝不碰真 `kiro-cli` 登录库）。把测试 `ksk_` Key 写进 0600 文件后运行：
```bash
python3 scripts/keypool_b00.py --key-file /path/to/test-ksk-file \
  --profile-arn <测试账号 profile ARN> --region us-east-1 \
  --json-out /tmp/keypool-b00.json
```
输出脱敏 JSON（绝不包含明文 Key），只有 `required_passed=true`（T1、T2、T3、T4、T8、T9 全过）才能打开 Loopool 侧 Key 开关；T5 读不到控制面额度则保持 `keypool_quota_read=0` 走账本+小时限流保守模式。T7（网页手动撤销一把测试 Key 后重跑）需人工做一次。

## 13. 设备令牌模式

号池服务从本版起会加载 `backend/kiro_oidc.py`（设备码登录代码，号池和客户端共用一份），部署必须是完整代码目录
（systemd 的 `/opt/shiftkey`、Docker 镜像都满足）；缺这个文件服务起不来，启动日志里能看到。

- 开关：全局 `token_mode`（`central` 默认 / `device`），经 `PUT /api/v1/admin/config` 或管理页账号页「令牌模式设置」；
  按号覆盖在账号页。`device_fail_devices`（默认 2）、`device_fail_window_secs`（默认 3600）是多机失效阈值和窗口。
  不开 `device` 时，借号、续租、换号、集中刷新和入池流程与以前完全一样。
- 刷新发生在哪里：号池不刷新、不读额度、不验证设备令牌模式的号；目标机器上由 kiro-cli 在使用时刷新，
  ShiftKey 客户端续租前读额度时本机访问令牌已过期也会刷新一次并写回本机，刷新后的令牌包在同一周期回传号池。
- 客户端要自动升级到本版，并在 Linux 上运行 `sk watch`，才会出现在「在这台机器上登录」的可选列表里。
- 风险：完整长期令牌会落到每台用过这个号的机器上，切回 central 后号池收不回已经下发的令牌。
  完整包租约被收回、号被移出、设备被吊销时，客户端会删掉借来的备份，并把本机 kiro-cli 登录退回本机自己的号或未登录；
  离线或不再运行 `sk watch` 的机器收不到，令牌会留在本机。`sk pool leave`（卸载、`--restore`）在通知号池前同样清理；
  清理没能执行时 `--restore` 挪开的 `~/.shiftkey-pool-after-*` 和 `*.pool-after-*` 里可能还有长期令牌，脚本会提示删除。
- 老客户端：只有带 `X-Client-Caps: device-login` 头的请求（新版 `sk watch`）才借得到 device 号、拿得到完整包；
  老客户端只借 `central` 号，借着的号被切成 `device` 时下一次续租叫它换号。
- 吊销：被吊销的设备（吊销人时是他的所有设备）拿到过完整包时，响应多一个 `full_token_accounts` 列出这些号，`notice`
  说明长期令牌已在那台机器上、建议在别的机器上重新登录；号池作废不了 AWS 侧已发出的令牌。没拿过时响应和以前逐字相同。
- 模式切换：客户端续租时报本机装着的包种类（`credential_kind`），号池在一致之前每次续租都重发转换包。
  号重新登录换了 OIDC 注册后，号池拒收旧注册的回传（`registration_mismatch`），还拿旧包的设备下一次续租拿到新包。
- 前提不成立（刷新会作废旧长期令牌）时，本机被拒的机器先装上备份里的新包再读，新包也被拒才报失效；仍有多台机器可能把号标成「需重新登录」；拿着新包的机器回传后号池自动恢复。
  自动恢复在冷却期内只有一次：恢复后 24 小时（且不短于 `device_fail_window_secs`）内又凑满 N 台报失效时，号照样标「需重新登录」、
  照样发 `token_invalid` 告警，但不再自动恢复，日志有 `device_mode: marked relogin during recovery cooldown` 警告；
  管理员重新登录这个号（网页上在一台机器上登录、号池自己登录或重新入池）后解除，冷却期也随之作废。
- 目标机器时钟要准：回传的包和本机登录结果的访问令牌过期时刻比号池时钟超前 2 小时以上会被拒（`bad_expiry`），
  时钟偏差超过约 1 小时的机器回传和本机登录都会失败；偏快不到这个量的机器最多把库里版本钉住约 1 小时。
- 登新号需要先把全局默认改成 `device`，这会让所有跟随全局的号一起变成设备令牌模式；先在账号页把要保持集中模式的号
  单独设为 `central` 再改全局，登完可改回 `central`。
