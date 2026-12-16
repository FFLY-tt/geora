# geora 运行手册（给创始人看）

每一步一条命令。命令在哪里跑，写在每一节开头：「服务器」是 SSH 登录以后的服务器，「你的 Mac」是你自己的终端。

## 1. 这套东西是什么

一台 Hetzner 服务器，用 docker compose 跑 7 个容器：

| 容器 | 做什么 |
| --- | --- |
| caddy | 唯一对外的入口（80 和 443），按域名分流，自动办 HTTPS 证书 |
| api | 接请求、回答状态问题 |
| worker | 真正做诊断和别的工作（api 和 worker 两个都要在） |
| postgres | geora 的数据库 |
| wordpress、mariadb | geora 自己的官网 |
| backup | 每天夜里备份，加密后传到 Cloudflare R2 |

- 主域名和 www 是官网。`app.` 开头的子域名是 geora 本身。
- `/admin` 不对公网开放，只能走 SSH 隧道（见第 8 节）。
- 钥匙文件只在恢复的那几分钟放在服务器上，用完立刻删。R2 的访问密钥有删除权限：偷到服务器的人可以删掉备份，所以 R2 存储桶要再设一条「14 天后自动删除」的规则，并且不要把密钥给别处用。
- 服务器的防火墙（ufw）只开 22、80、443。Docker 只在 IPv4 上开 80 和 443，这是故意的。
- 每月固定成本：服务器大约 5 到 10 欧元。R2 备份在免费额度内。

文件都在 `deploy/`。在服务器上用 `deploy/dc.sh` 代替长长的 docker compose 命令，它会带上设置文件和正确的镜像版本。文件有：`Dockerfile`、`Caddyfile`、`docker-compose.prod.yml`、`.env.production.example`、`deploy.sh`、`backup/`。

## 2. 在你的 Mac 上先试一遍（不花钱，不碰真服务器）

需要 OrbStack 开着。用假域名 `geora.localhost` 和 `app.geora.localhost`，证书是 caddy 自己做的。

```
cp deploy/.env.production.example deploy/.env.production
```

打开 `deploy/.env.production`，按里面的说明填。试一遍时这样填：`SITE_DOMAIN=geora.localhost`，`APP_DOMAIN=app.geora.localhost`，`CADDY_GLOBAL=local_certs`，`BACKUP_REMOTE=/backups`，`ANSWER_ENGINE=vertex_gemini`，`VERTEX_PROJECT_ID` 随便填，`VERTEX_SA_FILE` 填一个随便什么内容的假文件路径（例如 `echo '{}' > /tmp/fake-sa.json`，试一遍不会真的去问 Gemini），其余的随便填一个长随机值（`openssl rand -hex 24`）。`SECRETS_KEY` 要用下面这条做：

```
backend/venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

备份的加密钥匙对在你的 Mac 上做：

```
docker run --rm alpine:3.21 sh -c "apk add -q age && age-keygen"
```

屏幕上有两行：`# public key: age1...` 填进 `BACKUP_AGE_PUBLIC_KEY`；`AGE-SECRET-KEY-...` 那一行存进密码管理器，再存成文件 `geora-backup.key`。**这一行丢了，备份就再也打不开。**

```
docker compose --env-file deploy/.env.production -f deploy/docker-compose.prod.yml -f deploy/docker-compose.local.yml build
docker compose --env-file deploy/.env.production -f deploy/docker-compose.prod.yml -f deploy/docker-compose.local.yml up -d --wait postgres mariadb
docker compose --env-file deploy/.env.production -f deploy/docker-compose.prod.yml -f deploy/docker-compose.local.yml run --rm migrate
docker compose --env-file deploy/.env.production -f deploy/docker-compose.prod.yml -f deploy/docker-compose.local.yml up -d
```

然后打开 https://app.geora.localhost （浏览器会说证书不可信，试一遍时点继续）。试完关掉：把上面最后一条的 `up -d` 换成 `down`。

## 3. 第一次上服务器

这一步我们两个人一起做，由下一个任务（PR BB）带你一步一步点。它会加一个 `deploy/bootstrap.sh`，做完下面这些：服务器安全设置、装 docker、拉代码、启动。你要准备好：Hetzner 账号、域名在 Cloudflare、Turnstile、R2 存储桶、Google 登录的正式回调地址。

## 4. 更新版本

「服务器」：

```
cd /opt/geora && git pull --ff-only
```

```
deploy/deploy.sh
```

脚本会：构建新镜像，先备份，再迁移数据库，再重启，最后问健康检查。哪一步坏了就停在哪一步，并说清楚是哪一步。可以重复跑，重复跑是安全的。

## 5. 回滚

只回滚代码（数据库没变）：「服务器」：

```
cd /opt/geora && git log --oneline -5
```

选出上一个好的版本的编号：

```
git checkout <编号>
```

```
deploy/deploy.sh --no-migrate
```

回滚以后，服务器停在那个旧版本。要回到最新：`git checkout main && git pull --ff-only`，再 `deploy/deploy.sh`。

如果新版本的迁移已经改了数据库，旧代码可能读不了。不要自己降级数据库。先停下来，用第 7 节把更新前的备份恢复成一个新数据库，看一眼，再决定。更新前的备份就是 `deploy.sh` 第 3 步做的那一份。

## 6. 看日志和状态

「服务器」：

```
deploy/dc.sh ps
```

```
deploy/dc.sh logs --tail 100 api
```

把 `api` 换成 `worker`、`caddy`、`backup`、`postgres`、`wordpress` 看别的。每条日志带诊断编号，可以顺着一个诊断查。

健康检查：https://app.你的域名/api/health

- 公网上看到的只有两种：`{"status":"ok"}` 一切正常，或者 503 `{"status":"fail"}` 有东西坏了。不会告诉外人是哪一项。
- 具体哪一项坏了，要走隧道（第 8 节）打开同一个地址，或者在服务器上看日志里的 `Health check failed` 那一行。
  - `database cannot be reached`：数据库连不上。看 postgres 的日志。
  - `migrations are not the newest`：代码比数据库新。跑 `deploy/deploy.sh`。
  - `plugin zip is empty`：镜像没带上插件。重新构建。
  - `backup is too old` 或 `no backup yet`：超过 36 小时没有成功的备份。看 backup 的日志，再手动备份一次（第 7 节）。

外部监控：用 UptimeRobot 免费版，每 5 分钟看一次这个地址，不是 200 就发邮件给你。这一步在 PR BB 的上线检查表里，由你自己注册。

## 7. 备份和恢复

每天 03:10 UTC 自动备份三样东西：geora 数据库、官网数据库、官网文件。都加密了，传到 R2，只留最近 14 天。每次的结果写在数据库表 `backup_runs` 里，健康检查看它。

手动备份一次：「服务器」：

```
deploy/dc.sh exec backup /usr/local/bin/backup.sh
```

**恢复（永远恢复到一个新数据库，不会碰正在用的）。** 钥匙文件在你的 Mac 上，先传到服务器的临时位置，用完就删：

「你的 Mac」：

```
scp geora-backup.key 你的用户@服务器:/tmp/age.key
```

「服务器」，看有哪些备份：

```
deploy/dc.sh run --rm --no-deps --user root -v /tmp/age.key:/restore/age.key:ro backup /usr/local/bin/restore.sh list
```

恢复 geora 数据库（文件名从上面的列表里复制，新库名自己起，例如 `geora_restored`）：

```
deploy/dc.sh run --rm --no-deps --user root -v /tmp/age.key:/restore/age.key:ro backup /usr/local/bin/restore.sh geora <文件名> geora_restored
```

恢复官网数据库同理，把 `geora` 换成 `wordpress`，新库名例如 `wp_restored`。

看恢复出来的东西对不对：

```
deploy/dc.sh exec postgres psql -U geora_app -d geora_restored -c "SELECT count(*) FROM workspaces"
```

用完删掉钥匙：

```
rm /tmp/age.key
```

真的要把恢复出来的数据换成正在用的数据库，是一个大动作：先停 api 和 worker，再改库名。第一次遇到时，先停下来，让规划助手带你做。

官网的文件备份是 `wordpress-files-*.tar.gz.age`。解开：`age -d -i geora-backup.key 文件 | tar xz`，里面有 `wp-content` 和 `wp-config.php`。

**恢复演练记录**

| 日期 | 在哪做 | 做了什么 | 结果 |
| --- | --- | --- | --- |
| 2026-12-09 | 本机 OrbStack，用同一套文件 | 在 geora 数据库里放一条已知的记录（公司名 Drill Company），备份，恢复到全新的库，再读出来；官网数据库同样做了一遍，读出站点名 | 已知记录回来了，迁移版本是 0032，官网站点名回来了；已存在的库名被拒绝，错的钥匙被拒绝，正在用的库没有被碰 |

上线以后的第一次演练要在真服务器上再做一次，日期写在这张表里。

## 8. 打开 /admin（只能走 SSH 隧道）

`/admin` 和 `/api/admin` 在公网上打开是「Not found」。它们只对一个地址开门：`172.30.0.1`。这是 docker 里 `edge` 网络的网关，从服务器自己出发的连接（SSH 隧道就是）进 caddy 时就是这个地址。公网来的请求带的是它自己的公网地址；官网和别的容器在别的网络里，来的地址也不是这个。登录还是用 Google，用的是 `OWNER_EMAILS` 里的邮箱。

1. 先在普通浏览器里登录一次：打开 https://app.你的域名/api/auth/login 。登录完会跳到一个「Not found」页面，这是对的，登录已经成功。
2. 「你的 Mac」开隧道，不要关这个终端：

```
ssh -N -L 8443:127.0.0.1:443 你的用户@服务器
```

3. 「你的 Mac」用一个单独的 Chrome 窗口打开后台，这个窗口把 `app.你的域名:8443` 指向隧道：

```
open -na "Google Chrome" --args --user-data-dir="$HOME/.geora-admin-chrome" --host-resolver-rules="MAP app.你的域名:8443 127.0.0.1:8443" https://app.你的域名:8443/admin/
```

4. 这个 Chrome 窗口是一个全新的窗口，还没登录过。在里面也做一次第 1 步，再回到 `:8443/admin/`。登录状态在 `SESSION_DAYS` 天内有效。

用完关掉隧道的终端（Ctrl+C）就行。

不要改 `deploy/docker-compose.prod.yml` 里 `edge` 网络的地址，也不要让别的容器加入 `edge` 网络。`backend/tests/test_deploy_files.py` 里有测试盯着这两件事。

## 9. 更新 Cloudflare 的地址列表

caddy 只相信来自 Cloudflare 的访客地址。列表在 `deploy/cloudflare_ips.caddy`。Cloudflare 很少改，每半年看一次：

「你的 Mac」：

```
deploy/update-cloudflare-ips.sh
```

```
git diff deploy/cloudflare_ips.caddy
```

有变化就提交，再在服务器上 `deploy/deploy.sh`。

## 10. 设置项

所有设置项的名字和说明在 `deploy/.env.production.example`。真文件 `deploy/.env.production` 只放在服务器上，权限 `chmod 600`，不提交、不发给任何人、不贴进聊天。缺了必需的设置，api 和 worker 不会启动，日志里写着缺哪一个。

## 11. Gemini 的服务账号（你自己在 Google Cloud 控制台做，我不看密钥）

生产和你的 Mac 用同一个回答引擎：Vertex AI 上的 Gemini。你的 Mac 用你自己的登录，服务器上不能用人的登录，要用一个「服务账号」，它只有一把密钥文件，只能调用 Vertex AI。

1. 打开 Google Cloud 控制台，选和你 Mac 上 `VERTEX_PROJECT_ID` 同一个项目。
2. 左边菜单：IAM 和管理，服务账号，创建服务账号。名字写 `geora-prod-gemini`。
3. 授权这一步，只选一个角色：`Vertex AI User`（Vertex AI 用户）。别的角色都不要加。
4. 创建完，点进这个服务账号，选「密钥」，添加密钥，创建新密钥，类型选 JSON。浏览器会下载一个 `.json` 文件。
5. 把文件传到服务器，放在仓库外面的目录，只给 root 和 docker 能读：

「你的 Mac」：

```
scp ~/Downloads/<下载的文件>.json 你的用户@服务器:/tmp/vertex-sa.json
```

「服务器」：

```
sudo install -d -m 700 /opt/geora-secrets
```

```
sudo install -m 600 -o 10001 -g 10001 /tmp/vertex-sa.json /opt/geora-secrets/vertex-sa.json && rm /tmp/vertex-sa.json
```

注意 `-o 10001 -g 10001`：容器里的程序不是 root，用户编号是 10001。文件如果属于 root，api 和 worker 读不到，每一次诊断都会在第一次调用 Gemini 时失败（Permission denied）。已经放好的文件，修法是：

```
sudo chown 10001:10001 /opt/geora-secrets/vertex-sa.json && sudo chmod 600 /opt/geora-secrets/vertex-sa.json
```

`deploy/deploy.sh` 开始时会检查文件属于 10001，不对就停下并告诉你这条命令。`deploy/bootstrap.sh --check` 也会显示它。服务启动后，健康检查会再看一次：隧道地址上的 /api/health 如果出现 `service_account`，就是这个文件读不到、不存在或是空的。

6. 回到你的 Mac，删掉下载的文件（回收站也清掉）。密钥只在服务器上这一份。
7. 在服务器的 `deploy/.env.production` 里写：`VERTEX_SA_FILE=/opt/geora-secrets/vertex-sa.json`，`VERTEX_PROJECT_ID=<项目编号>`。这个文件只读挂进 api 和 worker 两个容器，别的容器看不到。
8. 不要把文件内容贴进任何聊天、任何文件、任何 git。

**每 90 天换一次密钥。** 在日历里加一个提醒。换法：在同一个服务账号上创建一把新的 JSON 密钥，按第 5 步放到服务器上（同一个路径，换掉旧文件），再确认文件属于 10001（上面的 chown 命令），再 `deploy/dc.sh up -d api worker`；确认免费诊断还能跑以后，回控制台把旧密钥删掉。

`GEMINI_MAX_DIAGNOSES_PER_DAY` 默认是 10，这是给你的 Mac 用的。服务器上要自己选一个数，写进 `.env.production`，这个数是每天能开始的免费诊断的上限，也是 Gemini 花费的上限之一。

