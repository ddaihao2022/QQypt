# /srv/qqbot 运维速查

部署形态：宿主 nginx（80/443，与本机其它站点共存）+ Docker（postgres + backend）
后端只监听 127.0.0.1:8010，对外一律走 https://qqbot.sparkmaker.online
前端是 `vite build` 出的静态文件，放在 `/srv/qqbot/web`（nginx root，属主 www-data）

## 常用命令

```bash
cd /srv/qqbot

sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f backend
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml restart backend
sudo nginx -t && sudo systemctl reload nginx
```

## 更新后端代码

本机打包（仓库根目录）：

```powershell
$ts = Get-Date -Format 'yyyyMMddHHmmss'
tar -czf ".build/backend-app-$ts.tgz" -C backend app
scp .build/backend-app-$ts.tgz ubuntu@49.235.143.45:/tmp/
```

服务器上替换并重建：

```bash
TS=20261213013941                      # 换成刚上传的时间戳
sudo cp -a /srv/qqbot/backend/app /srv/qqbot/backend/app.bak-$TS
rm -rf /srv/qqbot/backend/app.new && mkdir -p /srv/qqbot/backend/app.new
tar -xzf /tmp/backend-app-$TS.tgz -C /srv/qqbot/backend/app.new --strip-components=1
rm -rf /srv/qqbot/backend/app && mv /srv/qqbot/backend/app.new /srv/qqbot/backend/app

cd /srv/qqbot
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml build \
  --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple backend
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d backend
```

> **必须带 `PIP_INDEX_URL`**：这台机器连不上 `pypi.org`（`apt` 正常、`pip` 直接卡死），
> 用默认源构建会长时间无输出，看起来像「构建挂了」。镜像层有缓存时几秒就能出镜像。

> 只改了 Python 代码、没动 `requirements.txt` 时，`pip` 层走缓存，整次重建 ~20 秒。

## 更新前端

```powershell
cd frontend
$env:NODE_OPTIONS='--max-old-space-size=3072'
npm run build                          # 内含 check:setup，防「先用后定义」白屏
tar -czf ../.build/web-dist-<ts>.tgz -C . dist
scp ../.build/web-dist-<ts>.tgz ubuntu@49.235.143.45:/tmp/
```

```bash
rm -rf /tmp/webx && mkdir -p /tmp/webx && tar -xzf /tmp/web-dist-<ts>.tgz -C /tmp/webx
sudo rm -rf /srv/qqbot/web.prev            # 旧目录属主是 www-data，删它要 sudo
[ -d /srv/qqbot/web ] && mv /srv/qqbot/web /srv/qqbot/web.prev
cp -a /tmp/webx/dist /srv/qqbot/web
sudo chown -R www-data:www-data /srv/qqbot/web
```

`index.html` 里带资源哈希，换完刷新页面即可；有问题把 `web` 换回 `web.prev` 立刻回滚。

## 备份数据库

```bash
# -Fc 是自定义格式，恢复用 pg_restore；比纯 SQL 快，也能只恢复单表
sudo docker exec ypt-postgres pg_dump -U ypt -Fc ypt \
  | gzip > /srv/qqbot/backup-$(date +%F).dump.gz
find /srv/qqbot -name 'backup-*.dump.gz' -mtime +7 -delete
```

建议加一条 cron：每天 03:30 备份，并把文件同步到另一台机器/对象存储
（数据库在这台机器上，dump 也在同一块盘 = 没有异地副本）。

## 数据库维护（PostgreSQL）

```bash
# 索引整理：删重复/低基数索引、补 BRIN、ANALYZE（幂等，可重复跑）
sudo docker exec ypt-backend python tools/db_optimize.py --dry-run    # 先看
sudo docker exec ypt-backend python tools/db_optimize.py

# 保留策略自检 / 手动跑（平时由后端每天 04:00 自动执行）
sudo docker exec ypt-backend python -m app.services.retention --dry-run
sudo docker exec ypt-backend python -m app.services.retention

# 看表大小与死元组（膨胀排查）
sudo docker exec ypt-postgres psql -U ypt -d ypt -c "
  SELECT relname, n_live_tup, n_dead_tup,
         pg_size_pretty(pg_total_relation_size(oid)) AS total
    FROM pg_stat_user_tables ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;"

# 参数是否生效
sudo docker exec ypt-postgres psql -U ypt -d ypt -c "SHOW shared_buffers; SHOW commit_delay; SHOW autovacuum_naptime;"
```

改了 `docker-compose.yml` 里的 PG 参数后，`up -d postgres` 会**重建容器**（数据卷不变），
库会短暂停机几秒，挑低峰做。改完记得跑一次 `pg_dump` 留底。

完整方案（容量估算、索引取舍、什么时候该分区）见仓库 `docs/DB.md`。

## 登录安全（极验 / 邮箱 / 管理员）

`.env` 里这几组键会被 `docker-compose.yml` 透传给后端容器：

```
AUTH_STRICT=true                  # 严格模式（生产必须开；DEBUG=true 时自动关）
REQUIRE_EMAIL_VERIFICATION=true
GEE_CAPTCHA_ENABLED=true
GEE_CAPTCHA_ID=<极验 ID>
GEE_CAPTCHA_KEY=<极验 Key>
SMTP_HOST=smtp.163.com
SMTP_PORT=465
SMTP_SSL=true
SMTP_USER=daiyubot@163.com
SMTP_PASSWORD=<163 授权码，不是登录密码>
SMTP_FROM=daiyubot@163.com
SMTP_FROM_NAME=QBot 机器人平台
```

改完 `sudo docker compose ... up -d backend` 生效（容器会重建）。
自检：

```bash
curl -s https://qqbot.sparkmaker.online/api/v1/auth/security-config
# 期望：strict=true、captcha_enabled=true、captcha_id 与后台一致

# 管理员维护（删 admin、建 daiyu）
sudo docker exec ypt-backend python tools/create_admin.py --dry-run
sudo docker exec ypt-backend python tools/create_admin.py
```

> 极验后台要把 `qqbot.sparkmaker.online` 加进应用的**授权域名**，否则前端会直接报错；
> 163 邮箱要在网页版里开启 IMAP/SMTP 并使用「授权码」而不是登录密码。

## 证书

```bash
sudo certbot certificates
sudo certbot renew --dry-run        # 续期演练（有 deploy hook 自动 reload nginx）
```

## 机器人接入提醒

| 事项 | 说明 |
|---|---|
| 回调地址 | `https://qqbot.sparkmaker.online/api/v1/cb/{appid}`，绑定页面会直接给出来，一条机器人一条 |
| 端口 | QQ 只接受 80 / 443 / 8080 / 8443，所以对外必须走 nginx 443 |
| WebSocket | 同一 AppID 只允许一条连接：本地调试连着的机器人，线上别同时连，否则五分钟一次 `1006` 互踢 |
| 改 `PUBLIC_BASE_URL` | 改了要 `restart backend`，否则回调/支付回跳仍用旧域名 |

## 目录

```
/srv/qqbot/backend      后端源码（docker build 上下文）
/srv/qqbot/backend/app.bak-<ts>   每次更新前的代码备份（可删）
/srv/qqbot/web          前端静态（nginx root）
/srv/qqbot/web.prev     上一版前端（回滚用）
/srv/qqbot/.env         密钥与 PUBLIC_BASE_URL（chmod 600）
/srv/qqbot/plugins      插件目录（容器挂载）
/srv/qqbot/uploads      上传目录（容器挂载）
```
