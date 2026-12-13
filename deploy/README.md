# 部署说明

## 前置条件

QQ 官方机器人的回调有两条硬规定，绕不过去：

1. **必须 HTTPS**；
2. **端口只能是 80 / 443 / 8080 / 8443**。

所以平台对外只能走 nginx 的 443，`backend` 不要直接暴露到公网。

## 一、准备

```bash
# 1. 生成凭据加密主密钥（32 字节 base64），只生成一次，之后别换
python -c "import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))"

# 2. 写环境变量
cp deploy/.env.example .env
# 编辑 .env：
#   SECRET_KEY=<随机 32 位以上>
#   CREDENTIAL_ENCRYPTION_KEY=<上一步生成的>
#   PUBLIC_BASE_URL=https://你的域名

# 3. 放证书
mkdir -p deploy/certs
cp /path/to/fullchain.pem deploy/certs/
cp /path/to/privkey.pem  deploy/certs/
```

**没有域名时**可以先给一个自签证书把链路跑通（QQ 侧会拒绝自签，只能用于本地验证 nginx 配置）：

```bash
openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
  -keyout deploy/certs/privkey.pem \
  -out deploy/certs/fullchain.pem \
  -subj "/CN=localhost"
```

正式环境用 Let's Encrypt：

```bash
docker run --rm -v $(pwd)/deploy/certs:/etc/letsencrypt \
  -v $(pwd)/deploy/certbot:/var/www/certbot \
  certbot/certbot certonly --webroot -w /var/www/certbot \
  -d 你的域名 --email 你的邮箱 --agree-tos
# 然后把 live/你的域名/ 下的 fullchain.pem、privkey.pem 链到 deploy/certs/
```

## 二、启动

```bash
docker compose up -d --build
docker compose logs -f backend
```

国内机器上 `pypi.org` 可能连不通（`apt` 没事、`pip` 卡住，构建看起来毫无进展）。
直接指定镜像源：

```bash
docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple backend
docker compose up -d
```

启动日志里会打印回调地址模板：

```
回调地址模板：https://你的域名/api/v1/cb/{appid}
```

## 三、绑定机器人

1. 打开 `https://你的域名` 注册账号；
2. 「我的机器人 → 绑定机器人」填 AppID 与 AppSecret（在 <https://q.qq.com/qqbot> 拿），
   **同时选好接入通道**；
3. 选 **Webhook**：页面会边输入 AppID 边显示要填的回调地址，形如
   `https://你的域名/api/v1/cb/1020xxxx`，复制到开放平台后台 → 开发设置 → 回调地址并勾选事件；
4. 回来点「重新校验」，`callback_verified` 变绿即打通。
5. 选 **WebSocket**：绑定时平台就直接连网关并补齐默认能力位，不需要公网回调地址；
   开放平台后台要把「事件订阅」也设成 WebSocket（并清掉 Webhook 回调地址）。

选 **WebSocket** 通道则相反：开放平台后台**关掉** Webhook，然后在机器人详情里把通道切成 WebSocket，平台会主动连网关，不需要公网回调。

## 四、验证

```bash
# 健康检查
curl -sk https://你的域名/api/docs -o /dev/null -w "%{http_code}\n"

# 回调地址是否配对（应返回 ok:true 与端口检查结果）
curl -sk https://你的域名/api/v1/cb/你的APPID
```

端到端自测（在 backend 目录，后端需在本地或容器里跑着）：

```bash
python tests/smoke_test.py   # 注册→绑定→op13 验签→快捷回复→管线→幂等，36 项
python tests/api_test.py     # 在线函数 / 出站密钥 / 插件上传安装，34 项
```

## 五、常见问题

| 现象 | 原因 |
|---|---|
| QQ 后台提示回调地址不可用 | 端口不在 80/443/8080/8443；或证书不被信任；或 `/api` 链路改写了 body 导致签名不符 |
| 回调验证通过但收不到消息 | 开放平台后台没勾选对应事件；或该事件的 intents 未申请 |
| WebSocket 一直 connecting / 立刻断开 | 订阅了未获批的 intents（会直接断连，不报原因）；先只留基础位 |
| 发消息返回 304018 | 频道场景要求机器人有在线 WS 连接 |
| 发消息返回 40034105 | 用户或群管关闭了主动消息接收，不是代码问题 |
| 换机器后密钥解不开 | `CREDENTIAL_ENCRYPTION_KEY` 变了。用原密钥启动，或让用户重新填 AppSecret |
| 插件装上了但没反应 | 插件目录缺失（`manifest_ok=false`）；或 `triggers` 没配上任何命令/关键词 |

## 六、数据备份

```bash
# 数据库
docker compose exec backend python -c "import shutil;shutil.copy('/app/data/ypt.db','/app/data/backup.db')"
docker cp ypt-backend:/app/data/backup.db ./backup-$(date +%Y%m%d).db

# 插件目录（含用户上传的插件）
tar czf plugins-$(date +%Y%m%d).tgz plugins/
```
