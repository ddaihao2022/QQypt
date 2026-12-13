# QQ 官方机器人分发平台

多用户托管 QQ 官方机器人：**凭据代持 + 双通道接入（Webhook / WebSocket）+ 插件体系 + 快捷回复 + 自定义 API**。
对标 zk.daqg.top，五大核心 + 运营增强 + 商业化（代理/卡密/钱包/订单/配额包）均已实现。

## 移动端

手机上不是「缩小版桌面」，而是换了布局：

| 区域 | 桌面 | 手机（≤768px） |
|---|---|---|
| 导航 | 常驻 236px 侧栏，可折叠到 72px | 顶栏汉堡 → 左侧抽屉（宽 272px，切路由自动关） |
| 列表 | Ant Table 多列 + 横向滚动 | 我的机器人改成**卡片列表**（名称/通道/在线/今日收发/配额/操作一屏看完） |
| 会话 | 三栏（会话列表 / 线程 / 发送） | 单栏切换：列表 ↔ 线程，返回箭头回列表，「发消息」按需展开 |
| 弹窗 | 居中固定宽度 | 贴边（左右各 4px），正文可滚动，按钮不会被裁 |
| 表单 | 12.5–14px | 输入框统一 16px（iOS 上小于 16px 会自动放大页面） |
| 描述列表 | 两列 | 单列，标签列固定 92px 且不换行 |

实现方式不是到处写 `window.innerWidth`，而是：

- `composables/useBreakpoint.js`：`matchMedia` 只监听跨断点，全站唯一来源；
- `components/NavMenu.vue`：侧栏与抽屉共用同一份菜单，避免两套写漂；
- `styles/brand.css` 末尾的移动端段落只处理 Ant Design 组件的通用毛病（表格、弹窗、Tabs、分页、描述列表）；
- 各页面需要换形态的地方（机器人列表、会话）用 `isMobile` 判断，其余靠 CSS。

> 断点：`≤768px` 手机；`≤1024px` 隐藏次要列；桌面 1320px 内容上限不变。

## 工作台（大屏）

登录后默认落在 `/workbench`（`views/workbench/Workbench.vue`），一次 `GET /v1/workbench` 拿全部数字：

| 区块 | 内容 |
|---|---|
| 顶部概览 | 欢迎语 + 一句后端算好的状态结论（`hint`：没机器人 / 都不在线 / 在线但今天没消息 / 今天收发多少）+ 三个状态胶囊 |
| 四张主卡 | 我的机器人、快捷回复、自定义 API 规则、已安装插件（点击直达对应页） |
| 细指标 | 今日消息、今日接收、今日发送、7 日消息、在线机器人、配额使用 |
| 近 7 天趋势 | ECharts 双折线（接收 / 发送），没数据时给空态提示而不是画一条平线压在 0 上 |
| 机器人状态 | 每台的在线点、通道（WS / Webhook）、今日收发、配额；点一行进详情 |
| 快捷操作 | 添加机器人、管理机器人、快捷回复、插件市场、数据记录、钱包充值、会话 |

**「今日」口径**：一律用 `message_quota_usage` 的按天行（`day` 是 UTC 的 `YYYY-MM-DD`），
和落库时的口径完全一致；`bots.message_received / message_sent` 是**累计值**，只作详情参考。
列表页那列「今日收发」现在读的就是这两个按天数字，累计值放在 tooltip 里，不再混着显示。

> 早先 `message_received` 只在「可回复消息」时才 +1，而群消息没 @ 机器人属于不可回复事件，
> 于是出现「配额记了 1 条、界面收 0」。现在**收到就 +1**（`quota_used` 也一起 +1，之前这列从没人加过）。

## 五大核心功能

| 功能 | 用户怎么用 | 实现位置 |
|---|---|---|
| **多用户系统** | 注册登录，每人独立管理自己的机器人 | `api/v1/endpoints/auth.py`、`api/deps.py` |
| **机器人绑定与登录态** | 填 AppID + AppSecret，平台校验后代持并加密存储 | `endpoints/bots.py`、`core/crypto.py` |
| **插件接入** | 上传 zip（含 manifest.json）→ 装到机器人 → 填配置 | `endpoints/plugins.py`、`services/plugin_runtime.py` |
| **自定义快捷回复** | 配关键词 → 回复，支持正则/优先级/场景/markdown/卡片/按钮 | `endpoints/keywords.py` |
| **自定义 API** | 三通道：出站密钥、入站转发、在线函数 | `endpoints/openapi.py`、`webhook.py`、`functions.py` |
| **自定义 API 规则** | 填「指令 → 接口 → 回复模板」，不写代码也不部署服务 | `endpoints/api_rules.py`、`services/custom_api.py` |

## 双通道接入

```
Webhook  : POST /api/v1/cb/{appid}     ← QQ 推给你（需 HTTPS + 80/443/8080/8443）
WebSocket: 平台主动连 wss://api.bot.qq.com/websocket   ← 内网/NAT 后也能跑
```

同一机器人同一时间只能用一种，平台里切通道、QQ 后台也要跟着切。
两条通道收敛到同一个 `ingest_event()`，下游分发/日志/统计完全一致。

### 绑定时就选通道（不要等绑完再切）

绑定页面（`/bots/add`）第一步就要选 WebSocket 还是 Webhook，选完的行为不一样：

| 选择 | 平台立刻做什么 | 页面给你什么 |
|---|---|---|
| WebSocket | 建库后直接 `gateway.start_bot()` 连网关，并补默认能力位（含 `1<<25` 群消息） | 连接状态，不需要任何回调地址 |
| Webhook | 只建库，等你到 QQ 后台填回调 | **保存成功后才给出**这条机器人专属的回调地址 `https://你的域名/api/v1/cb/{appid}`，带一键复制 |

> 回调地址刻意不在输入过程中预览：AppID 还没确认就拼一条出来，用户很容易拿错地址去开放平台填，
> 保存时被 QQ 判「签名校验不通」。绑定成功后如果地址本身不可用（http / 非 443 / 127.0.0.1），
> 结果里会直接用红字说明原因（`callback_ok=false` + `callback_hint`），不会让人白填一次。

批量导入同样能定通道：整批给一个默认值，条目里写 `transport` 可覆盖单条；
WebSocket 的条目导入后逐条拉起连接（失败只记在 `ws_started`，不影响其它条）。

想事后改也行：「机器人详情 → 接入通道」有通道卡片，切换时 `auto_start` 会顺手启停网关。

> 同一 AppID 只允许一条 WS 连接（`session_start_limit.max_concurrency=1`）。
> 本地调试和生产环境同时连同一个机器人会互踢，表现为每 1–3 分钟一次 `1006`。

**48 个事件全量支持**（`core/events.py`），包括 2026 新增的 `GROUP_JOIN_REQUEST`、`GROUP_MEMBER_ADD/REMOVE`、
`GROUP_MESSAGE_CREATE`、`INTERACTION_CREATE`，非消息事件同样能被转发 / 插件 / 在线函数消费。

接入细节（Ed25519 签名、intents 权限、被动回复时效、错误码）见 **[docs/QQ_OPENAPI_NOTES.md](docs/QQ_OPENAPI_NOTES.md)**。
与对标产品（zk.daqg.top）的功能对照与补齐建议见 **[docs/GAP-ANALYSIS.md](docs/GAP-ANALYSIS.md)**。

## 快捷添加机器人（对照 QQ 开放平台的六步向导）

`/bots/quick`：扫码登录 → 选择机器人 → 重置密钥 → 添加到平台 → 配置接入 → 完成。
实现细节与「为什么不能一键改开放平台配置」见 [docs/QQ-QUICKADD.md](docs/QQ-QUICKADD.md)。

| 接口 | 作用 |
|---|---|
| `GET /quickstart/overview` | 六步定义、回调模板、平台出口 IP、扫码能力、开放平台操作清单 |
| `POST /quickstart/verify` | 用 QQ OpenAPI 校验 AppID + AppSecret，带回昵称头像与原始错误码 |
| `GET /quickstart/check?bot_id=` | 回调连通性：是否验签通过、是否真的收到过推送 |

口径说明：能自动的是「校验 + 生成 + 检查」，不能自动的是「在腾讯后台点保存」——
开放平台没有对外开放「代管应用配置」的接口，任何声称一键写入的实现都是在托管用户会话。
页面在未配置 QQ 互联时明确显示「扫码暂未开通」，并给出「手动填写」出口，而不是做假按钮。

## 开发者中心（插件开发入口）

侧栏「插件 → 开发者中心」（`/developers`），面向社区开发者，一次讲清四件事：

| 区块 | 内容 |
|---|---|
| 三步上手 | 目录结构 → manifest.json → 打包上传，附可复制的模板 |
| SDK 能力 | `Plugin` / `text` / `markdown` / `keyboard` / `button` / `card` / `ark` / `Message` / `Context`，含匹配优先级 |
| manifest 规范 | 字段表（必填/可选、类型、示例）+ 可下载的 JSON Schema（IDE 校验） |
| 运行时与限制 | `process` / `http` / `container` 三种运行方式；超时 30s、内存 256MB、闲置 10 分钟回收、zip ≤20MB（数字取自配置，后台改了页面跟着变） |
| 发布与分成 | 打包 → 上传 → 审核 → 自测 → 按 70% 分成结算 |

配套接口（都要求登录）：

| 接口 | 作用 |
|---|---|
| `GET /developers/overview` | SDK 版本、限制、manifest 字段、市场统计、分成比例 |
| `GET /developers/sdk.zip` | **现场打包**当前 SDK + 示例插件 `examples/weather-bot` + manifest schema |
| `GET /developers/manifest.schema.json` | 给 IDE / CI 用的 JSON Schema |

示例插件 `backend/sdk/python/examples/weather-bot/` 是能直接上传的完整插件（命令 + 关键词 + 配置 + 按钮 + 异常兜底），
`tests/sdk_example_test.py` 用平台相同的 stdio 协议把它跑一遍，保证「照抄就能用」。

## 消息分发顺序

```
敏感词过滤 → 快捷回复 → 入站 HTTP 转发 → 插件链 → 在线函数 → 发送
```

命中哪一层、回了什么、耗时多少，全部写进 `bot_events`，用户在「消息记录」里能自己看清。

## 自定义 API 规则

不写代码、不部署服务，只填三样：**怎么触发 → 请求哪个接口 → 按什么模板回话**。
适合「查积分 / 查授权 / 查课表」这类「有个现成 HTTP 接口」的场景。

```
群消息「查询#42」
   │
   ├─ 指令匹配（精准 / 模糊 / 按钮数据），按分隔符切参数
   ├─ 变量替换进 URL / 请求头 / body：{用户输入} {数字参数} {参数1} {参数2} {用户ID} {群ID} {机器人QQ} {当前时间}
   ├─ 发 GET/POST（超时 1–60s，请求头 JSON）
   └─ 渲染回复模板：{json#data.qq} 深路径取值、{全部文本} 原文、数组按元素逐条发、【序号】给编号
```

| 能力 | 说明 |
|---|---|
| 触发方式 | 指令触发 / 事件触发（如 `GROUP_ADD_ROBOT`）/ 定时触发（5 段 cron）**可多选** |
| 多条指令 | 一个规则挂多个关键词，每条独立选匹配方式；`按钮数据` 走键盘按钮回传值 |
| 前后消息 | 接口慢时先发一句「正在查…」，拿到结果后再补一条 |
| 引用回复 | 打开后按 `message_reference` 引用触发它的那条消息 |
| 主回复撤回 | 0–120 秒后自动撤回，适合「敏感信息只闪现一下」 |
| 错误判断 | 状态码 ≥ 400 或响应无法解析成 JSON 时，发「失败回复」而不是正常模板 |
| 优先级 / 场景 | 数值越大越先命中；可限定全部 / 群聊 / 单聊 |

**试跑**（`POST /api/v1/api-rules/{id}/test`）会真发一次 HTTP 请求，把它返回什么、
模板会变成哪几条消息全展示出来，但**不会往 QQ 发消息**——配规则时先试跑，别拿群友当小白鼠。

与相邻三块的区别，避免选错：

| 你想要的 | 用哪个 |
|---|---|
| 固定话术、正则匹配 | 快捷回复 |
| 把整条事件推给自己的服务器、回什么由自己决定 | 入站转发（`WebhookForward`） |
| 要写逻辑、要访问数据库 | 在线函数（Python 沙箱） |
| 只想调一个接口 + 填模板 | **自定义 API 规则**（本页） |

> `仅主人可用` / `私聊仅主人可用`：QQ 侧没有「主人」这个可查身份，平台目前把它们落成
> **只在私聊场景触发**（群里不响应）。真要做主人白名单得再加字段，不能靠猜。


## 会话与命名

**会话页默认把群聊和单聊混在同一个列表里**，按最近消息排序，每条都带「群聊 / 私聊」标签；
顶部另有「全部 / 群聊 / 单聊」筛选。`GET /api/v1/chat/conversations` 的 `scene` 参数
接受 `all`（默认）、`group`、`c2c`、`channel`。

标题取真实名称，不是「第一个说话的人」：

| 场景 | 标题来源 | 取不到时 |
|---|---|---|
| 群聊 | 向 QQ 要 `group_name`（`/v2/groups/{group_openid}/info`，进程内缓存 10 分钟） | `群聊 <openid 前 8 位>…` |
| 单聊 | 对方的 `username`（事件里的 author） | `单聊 <openid 前 8 位>…` |
| 频道 | 暂用 openid 前缀（频道会话只读，发送请走机器人详情页） | — |

返回里的 `label_source` 会告诉你是 `group_name`、`nickname` 还是回退的 `openid`。

**昵称与备注是两件事**：

- `bot_name` = 机器人在 QQ 上的真实昵称，只在向官方校验成功时更新，**不会被备注覆盖**；
- `remark` = 你给的叫法，绑定/批量导入/重新校验时**留空就自动填成真实昵称**，
  所以列表里不会再出现一片「未命名」；界面上显示的是 `remark`，两者不同时会把真实昵称作为标签带出来。

### 实时刷新：SSE 推送 + 轮询兜底

会话页以 **SSE 为主**：`GET /api/v1/chat/stream?bot_id=&scene=&token=` 长连接，
新入站消息、机器人发出的消息都会即时推过来（不再等下一次轮询）。

```
QQ 推送/网关 ──▶ ingest 入库 ──▶ chat_bus 扇出 ──▶ SSE 帧 ──▶ 会话页
                                   ▲
               会话页发送 ─────────┘（发出去的那条也会回推，前端按 key 去重）
```

- 推的是「有新消息了」+ 摘要，**不推完整线程**：前端照常调 `/chat/messages` 取最新一页，
  分页/历史/状态机只维护一份；
- 服务端每 15 秒发一个注释行 `: ping` 保活，同时用来发现对端已经断开；
- 断线自动降级：SSE 一挂就回到 **3 秒快轮询**，并按 2s→30s 指数退避重连，页头小圆点显示
  「实时 / 轮询」，不会出现「看着是实时的其实是死的」；
- SSE 连着时轮询降频成 15s / 30s 的兜底对账，只是防止漏帧；
- 刷新**按消息 key 合并**，不会冲掉你翻出来的历史；只有本来就贴着底部才自动滚到最新。

浏览器 `EventSource` 不能带 header，所以 JWT 走查询参数（与插件控制台的 `/stream` 一致），
后端用同一个 `user_from_token()` 校验；排查日志时注意 token 会出现在 URL 里，生产建议只在内网访问日志中保留。

> 进程内扇出（`services/chat_bus.py`）。多副本部署时要换成 Redis pub/sub 或 PG `LISTEN/NOTIFY`，
> 否则连在副本 A 上的浏览器收不到副本 B 处理的消息。

### 发送：智能模式

发送面板只有「内容 + 类型」，**不需要你填 msg_id**。后端按下面顺序发：

```
主动推送  ──失败（无权限 / 频控 / 用户关了主动消息）──▶  引用该会话最近一条用户消息（被动回复）
```

- 每次尝试都记在返回值 `attempts` 里，界面上会提示是「主动」还是「引用最近一条」发出的；
- 引用的 `msg_id` 由后端自己从 `bot_events` 里取该会话最近一条带 msg_id 的入站消息，
  并按 QQ 要求维护递增的 `msg_seq`（同一条消息回第二次是 `msg_seq=2`，否则会被判重复）；
- 想强制某一种，接口层面可以传 `mode: active | passive`（`passive` 在没收到过用户消息时直接 400）；
- 发送日志里 `passive` 字段就是最终的真相，排查时看它。

## 收款：第三方易支付（站内扫码）

资金走**第三方易支付**，但用户**不跳对方收银台**：钱包页选金额 + 支付宝/微信 →
后端直接调 V2 `POST /api/pay/create` 拿到二维码/跳转 → 站内展示二维码 → 付完对方回调我们 →
验签通过自动到账。没配易支付时，订单退回「人工确认」这条老路，功能不缺失。

### 配置在哪

管理后台 → **系统配置 → 收款 · 易支付**：网关地址（如 `https://bbs.sg65.cn`，**别带** `/api/...`）、
商户 PID、V1 商户密钥（MD5 回调兜底用）、默认通道。

**V2 签名要商户私钥**（商户后台 → 个人资料 → API信息 → 生成商户RSA密钥对），
它不放在数据库里，只走 `.env`：

```bash
YIPAY_MERCHANT_PRIVATE_KEY=<裸 base64 私钥>
```

有私钥走 V2 `/api/pay/create`（能拿二维码）；没私钥自动退回 V1 `mapi.php`（MD5，也能拿二维码/跳转）。

异步通知地址仍是 `{PUBLIC_BASE_URL}/api/v1/pay/yipay/notify`，回调验签支持 **V1 MD5 或 V2 RSA**（任一通过）。

### 一次充值到底发生了什么

```
钱包页选「金额 + 支付宝/微信」点支付
  → POST /billing/recharge {amount, channel}
  → 后端建单 + 调 V2 /api/pay/create（RSA 签名，method=web, device=pc）
  → 网关返回 {pay_type:"qrcode", pay_info:"https://qr.alipay.com/…"}
  → 前端把 pay_info 画成二维码，弹出支付窗口，每 2 秒轮询 /billing/orders/{id}
  → 用户扫码付款 → 易支付回调 /pay/yipay/notify
  → 平台验签 → 核对金额/状态 → 履约入账 → 回 "success"
  → 轮询看到 fulfilled → 提示「支付成功，余额已到账」并刷新
```

三条硬规则（`tests/pay_test.py` 各有用例）：

| 规则 | 不满足时 |
|---|---|
| 签名必须对（V1 `sorted + key` MD5 / V2 PKCS#1 SHA256） | 400，订单不动 |
| 回调金额必须等于订单 `final_amount`（±0.01） | 400，订单不动 |
| 只有 `trade_status=TRADE_SUCCESS` 才算成功 | 400，订单不动 |

**幂等**：订单已经不是 `pending` 就照样回 `success`——否则易支付会一直重推，用户余额会被加多次。

**密钥不裸奔**：管理后台回显的是 `abc****xyz`；私钥只显示「已配置（N 字符）」，从不回明文。

**没配置就不装能用**：`GET /billing/wallet` 里易支付会带 `available:false`，前端会自动退回人工确认。

### 相关接口

| 接口 | 作用 |
|---|---|
| `POST /billing/recharge` | 一步充值：建单 + 返回 `mode/qr_text/pay_url/order` |
| `POST /billing/orders/{id}/pay-intent` | 待支付订单续付（刷新页面、换通道后重新拿码） |
| `GET /billing/orders/{id}` | 轮询用：前端确认是否到账 |
| `POST /billing/orders/{id}/pay` | 旧接口（跳 `submit.php` 收银台），仅为兼容保留 |

`tests/pay_insite_test.py` 用**本地假网关**覆盖 31 项：下单参数（sign/RSA/pid/money/notify_url/timestamp）、
二维码与跳转两种模式、通道落库、续付换通道、金额与通道校验、越权、配置还原。

### 上线前必须过掉的关口

1. **业务域名白名单**：易付通会校验 `notify_url` / `return_url` 的域名，没授权时网关直接返回
   「该域名不可提交订单，原因：域名没过白，请前往服务平台授权业务域名」。
   去商户后台把**平台公网域名**（`qqbot.sparkmaker.online`）加进业务域名。
2. **PUBLIC_BASE_URL 必须是公网地址**：`notify_url` / `return_url` 都由它拼，
   留 `127.0.0.1` 回调打不进来、下单也会被域名校验拒。




插件是「目录 + manifest.json + 代码」，压成 zip 上传即可。平台自带 Python SDK，
**不用安装**就能 `from ypt_plugin import Plugin`：

```python
from ypt_plugin import Plugin, text, markdown, keyboard, button

app = Plugin(name="我的插件")

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

@app.on_keyword("天气")
def weather(msg, ctx):
    return markdown(f"### {msg.author} 想知道天气\n这里接你自己的 API")

app.run()
```

| 能力 | 说明 |
|---|---|
| 处理器 | `on_command` / `on_keyword` / `on_event` / `on_test` / `on_message` / `on_error`，同步或 async |
| 回复 | `text` / `markdown` / `card` / `ark` / `media`，带 `keyboard` + `button` 构造器 |
| 配置 | `ctx.config.get("k", default, type=int)`，自动类型转换 |
| 日志 | `ctx.log("...")` 直接进「插件控制台」 |
| 调试 | 控制台实时看 stdout/stderr、手动触发、重启、清空 |

完整文档 **[docs/PLUGIN_SDK.md](docs/PLUGIN_SDK.md)**，可复制的示例插件
**[backend/plugins/demo-sdk](backend/plugins/demo-sdk)**，SDK 源码
**[backend/sdk/python](backend/sdk/python)**。

### 仓库自带的三个插件

| 目录 | 用途 |
|---|---|
| `backend/plugins/echo-bot` | 最小可用示例，看协议长什么样 |
| `backend/plugins/demo-sdk` | SDK 能力全用一遍（命令 / 卡片 / 按钮 / 异步 / 异常兜底） |
| `backend/plugins/yifayun-ai-chat` | **易发云 AI 助手**：真能聊天的 AI 客服，默认接 `ai.38yun.cn`，**只填一个 Key 就能用**；也能换成任意 OpenAI 兼容中转站，并支持备用渠道自动兜底。带多轮上下文、限流保护、`/模型 /价格 /接入` 速查与推广位 |

发布到平台（上传 → 自动过审上架 → 可选装到机器人并从控制台触发一次）：

```bash
cd backend
python tools/publish_plugin.py --dir plugins/yifayun-ai-chat
python tools/publish_plugin.py --dir plugins/yifayun-ai-chat --install-bot 3 --test
```

`yifayun-ai-chat` 的细节（13 个配置项、10 个命令、填完 Key 自动拉模型下拉、推广开关、换站点步骤、154 项自测）见
**[backend/plugins/yifayun-ai-chat/README.md](backend/plugins/yifayun-ai-chat/README.md)**。

## 套餐（包月 / 包年）

完整定价单与测算依据见 [docs/PRICING.md](docs/PRICING.md)。

付费口径：**只把「机器人发出的消息」计入额度**，收到多少条都不算钱。

| 套餐 | 月付 | 年付 | 每月发送额度 | 机器人 |
|---|---|---|---|---|
| 免费版 | ¥0 | ¥0 | 500 | 1 |
| 基础版 | ¥29 | ¥290 | 10,000 | 3 |
| 专业版（推荐） | ¥89 | ¥890 | 50,000 | 10 |
| 旗舰版 | ¥299 | ¥2,990 | 300,000 | 不限 |

- 年付 = 10 个月价格，一次买 12 个月；**提前续费从当前到期日往后接**，剩余天数不丢。
- **购买即付款**：`POST /billing/plans/{id}/subscribe` 当场建单并返回二维码/跳转，
  不需要先充值余额（套餐订单不走余额抵扣，`_mark_paid_and_fulfill` 里对 `plan` 与 `recharge` 一样跳过扣款）。
- 免费版价格为 0，直接生效并写一条已履约订单，方便对账。
- 额度按月（UTC）重置，计数在 `usage_months(user_id, month, sent, received)`；`sent` 才是计费口径。
- 用尽后事件照常入库、不发送，原因写「本月发送额度已用完（x/y）：在「账户 → 套餐」里升级或续费后自动恢复」。
- 机器人数量限制由 `PLAN_ENFORCE_LIMITS` 控制（默认关，先只卡发送额度）。

接口：

| 接口 | 作用 |
|---|---|
| `GET /billing/plans` | 套餐目录 + 当前套餐 + 本月已发/额度 |
| `GET /billing/subscription` | 只要当前档位与用量 |
| `POST /billing/plans/{id}/subscribe` | 立即购买（`period=month|year`），返回 `mode=free/qrcode/jump` |

## 消息配额与提醒

`bots.quota` 是这台机器人的消息总量（0 = 不限，绑定默认 10 万）。口径与行为：

| 项 | 行为 |
|---|---|
| 计数 | 收到一条 +1（无论是否回复、是否被拦），发送一条再 +1；`quota_used` 与按天用量同步 |
| 软拦截 | `QUOTA_ENFORCE=true`（默认）且 `quota > 0` 时，用尽后事件照常入库但**不处理**，事件里写「消息配额已用尽（x/y）：充值或购买配额包后自动恢复处理」 |
| 并发安全 | 扣减是一条 `UPDATE bots SET quota_used = quota_used + 1 WHERE quota_used < quota RETURNING quota_used`，不靠「先查后写」，多事件并发也不会超发 |
| 预警邮件 | 用到 `QUOTA_WARN_PERCENT`（默认 90%）那一瞬间发一封，正好用尽再发一封。整数每次 +1，同一阈值只可能命中一次，天然去重，不用额外去重表 |
| 不打扰 | 没配 SMTP / 机主没邮箱就安静跳过；不想收就把配额调大，或把 `QUOTA_ENFORCE` 关掉 |

邮件走 `services/quota_mail.py` + `mail_templates.render_quota_email`，
和交易通知同一套品牌模板（大字「已用 / 总量」+「去充值 / 买配额包」按钮）。

## 事件为什么没回复

`bot_events.error` 会写成人话，机器人详情页「原因」列直接显示
（失败红色 / 拦截橙色 / 正常跳过灰色，悬停看全文）：

| 场景 | 事件里写的原因 |
|---|---|
| 群消息没 @ 机器人 | `群消息未 @ 机器人（官方规则下不回复），仅做记录` |
| 被 @ 但没配规则 | `没有命中快捷回复 / API 规则 / 插件，事件只记录不回复` |
| 命中敏感词 | `命中敏感词过滤，已拦截，未回复` |
| 配额用尽 | `消息配额已用尽（x/y）：充值或购买配额包后自动恢复处理` |
| 未订阅该事件 | `该事件类型未订阅` |

## 技术栈

- 后端：Python 3.12+ / FastAPI / SQLAlchemy 2.0 async / JWT / AES-GCM 凭据加密
- 前端：Vue 3 / Vite / Ant Design Vue 4 / Pinia
- 数据库：**PostgreSQL 16 + asyncpg**（见下节）
- 部署：Docker Compose + Nginx（443 + TLS）

## 数据库

**只支持 PostgreSQL 16 + asyncpg，SQLite 已被彻底移除**——`DATABASE_URL` 不是
`postgresql+asyncpg://` 时服务直接启动失败（不会带着错误假设跑）。

SQLite 是单写者模型：同一时刻只允许一个连接写，写请求排队。而本平台的消息事件、
发送日志、资金流水都是高频写，几百条/秒就会明显卡顿；它还缺真正的连接池、
在线备份和并发 DDL。

完整的「经济方案」见 **[docs/DB.md](docs/DB.md)**（容量估算、索引取舍、保留策略、
参数表、什么时候该分区、备份）。这里只列要点：

### 为什么是「同机自托管 PG」

| 方案 | 成本 | 适用 |
|---|---|---|
| **同机 docker compose 起 PG（默认）** | **零额外成本** | 单机 20 万条事件/天以内，能用很久 |
| 云 RDS 最小规格（2C4G） | 约 100–300 元/月 | 要自动备份、主备切换、不停机 |
| Serverless PG（按量计费） | 低流量几元/月 | 流量波动大、能接受冷启动 |

默认第一种：`docker compose up -d` 就起一个参数调好的 PG，不花额外的钱；
将来要上云 RDS，只改 `DATABASE_URL` 一行。

### 针对大读写的具体设置

- **连接池**（`app/db/base.py`）：`pool_size=10 / max_overflow=20 / pool_pre_ping /
  pool_use_lifo / recycle=1800`，并关闭 JIT、限制单会话 `work_mem=8MB`。
- **PG 参数**（`docker-compose.yml` 已配）：`shared_buffers=512MB`、`max_wal_size=2GB`、
  `wal_compression=on`、`commit_delay=2000` + `commit_siblings=5`（并发提交合并 fsync）、
  autovacuum 调勤（`naptime=30s`、`scale_factor=0.05`）、`random_page_cost=1.1`（SSD）、
  `log_min_duration_statement=500`（自动抓慢查询）。
- **写放大治理**（`services/ingest.py`）：事件原始 payload 默认只存排障字段
  （`EVENT_RAW_MODE=compact`），正文截断 `EVENT_CONTENT_MAX_CHARS`；主键不再重复建索引。
- **索引**：时间序列用 **BRIN**（`bot_events / send_logs / openapi_logs / login_logs` 的
  `created_at`），业务查询走 `(bot_id, created_at)`、`(username, created_at)` 这类复合索引；
  低基数字段（事件类型、接口路径、用户名）的索引已删——它们只增加写入成本。
  整理命令：`python tools/db_optimize.py --dry-run` / `python tools/db_optimize.py`。
- **保留策略**：`app/services/retention.py` 每天 04:00 按表清理
  （事件/发送日志 30 天、开放接口 14 天、审计 90 天，均可配），
  小批量删除并让 autovacuum 回收；**财务表（`ledger` / `orders`）永不自动删除**。

```bash
python -m app.services.retention --dry-run   # 只统计会删多少
python -m app.services.retention             # 真删（也可等每天定时跑）
```

### 建表与迁移

```bash
cd backend
alembic upgrade head              # 全新环境：按模型建好全部表
alembic revision -m "加一个字段"   # 之后的结构变更
```

服务启动时还会跑一次「补列」检查（`app/db/migrate.py`，只加列、不改类型、不删），
方便开发期；**生产的结构变更请以 alembic 为准**。

### 从旧 SQLite 搬数据（历史遗留，一次性）

数据库已经不允许 SQLite，这个脚本只用于「把某个旧机器的 `bot_saas.db` 搬到 PG」：

```bash
python tools/migrate_sqlite_to_pg.py --sqlite ./bot_saas.db \
    --pg "postgresql+asyncpg://ypt:密码@127.0.0.1:5432/ypt"
```

按外键顺序逐表搬迁、保留原始 id、搬完自动重置序列；单表失败不中断其他表。
搬完就可以把 `.db` 文件归档删掉——代码里已经没有任何 SQLite 分支。

### 清掉测试残留

`tests/` 下的脚本都往真库写数据（注册用户、绑定假 AppID、上传插件、写事件）。跑几轮
回归后本地库会攒下几十个测试账号和假机器人，「机器人总览」变垃圾场，后端起一次还要
为每个假 AppID 打一条网关错误。清理工具**默认只打印计划**：

```bash
python tools/clean_test_data.py --keep-appid 你的真实AppID          # 看计划
python tools/clean_test_data.py --keep-appid 你的真实AppID --apply  # 真删
```

默认保留超级管理员 `daiyu` 与插件 `echo-bot`；删用户会按外键级联删掉他的机器人、
事件、安装记录与流水。想连测试提权出来的管理员账号也保留，加 `--keep-role`。


## 登录与账号安全

生产（`DEBUG=false`，即「严格模式」）的登录链路：

```
极验 v4 二次校验 ─▶ 失败次数风控 ─▶ bcrypt 校验密码 ─▶ 封禁判断 ─▶ 邮箱已验证 ─▶ 发 JWT
```

| 能力 | 做法 |
|---|---|
| **极验**（行为验证） | 登录 / 注册 / 找回密码都要求；服务端用 `HMAC-SHA256(lot_number, key)` 调极验二次校验，**极验不可用时一律拒绝** |
| **邮箱验证码** | 注册必须验证邮箱才能建号；6 位码只存 `sha256(code+email+用途)`，10 分钟过期、一次性、错 5 次作废、同邮箱每小时最多 10 封 |
| **邮箱绑定** | `/auth/bind-email` 必须验证码；身份可用 token，也可用「用户名 + 密码」（老账号补绑） |
| **邮箱不可直接改** | `PUT /auth/me` 直接改邮箱会被拒（否则拿到 token 就能改邮箱→找回密码接管账号） |
| **登录风控** | 同一账号/IP 在 10 分钟内失败 5 次 → 429 锁定 |
| **Swagger 登录** | 严格模式下 `/auth/token` 直接关闭（不过极验、不计风控，留着就是后门） |
| **找回密码** | 中性提示（不泄露账号是否存在）；令牌只存 sha256、30 分钟、单次 |
| **发信** | 163 SMTP（`smtp.163.com:465`），授权码走 `.env`，实测能进收件箱 |

### 邮件长什么样

三类通知都是 **HTML + 纯文本双版本**（`multipart/alternative`），模板在 `app/services/mail_templates.py`：

| 模板 | 触发 | 内容 |
|---|---|---|
| `render_code_email` | 注册 / 绑定邮箱 / 重置密码 | 验证码（等宽大字距，逐字空格） |
| `render_reset_email` | 找回密码 | 胶囊按钮 + 可复制的原始链接 |
| `render_paid_email` | **充值到账 / 支付成功** | 大字金额、订单号、支付方式、到账后余额、交付结果、「查看钱包」按钮 |

交易通知由 `services/order_mail.py` 负责：账务 commit 之后才排一个独立协程发信
（回调要快速回 `success`，SMTP 最慢 15 秒；且事务回滚时不能误发「成功」通知）。

- 只用 **table + 行内样式**（邮件客户端不支持 flex/grid，外链 CSS 会被拦）；
- 品牌化：顶部荧光绿描边、卡通字标行、警示条用荧光绿左边线、按钮是胶囊；
- 所有用户输入（邮箱/用户名/链接/商品名）都过 `html.escape`，不会把 `<script>` 带进邮件；
- 纯文本版兜底老客户端；`Auto-Submitted: auto-generated` 标记为系统通知；
- 没有邮箱 / 金额为 0 / SMTP 未配置时安静跳过，不影响订单。

想先看效果，不用发信：

```bash
cd backend
python tests/mail_template_test.py     # 27 项断言 + 预览 .build/mail-preview-{code,reset}.html
python tests/order_mail_test.py        # 21 项断言 + 预览 .build/mail-preview-paid.html
```

管理员用工具维护：

```bash
cd backend
python tools/create_admin.py --dry-run    # 看计划：删 admin、建 daiyu
python tools/create_admin.py              # 执行
```

当前超级管理员：`daiyu`（角色 admin，邮箱 `daiyubot@163.com` 已验证）。**上线后请尽快改密码**（走「找回密码」即可）。
本地调试默认宽松（不弹极验、注册不强制邮箱）；要复现生产行为，在 `.env.local` 加 `AUTH_STRICT=true`。

细节与「还没做的边界」（MFA、JWT 吊销、IP 白名单等）见 **[docs/SECURITY.md](docs/SECURITY.md)**。


## 界面设计

视觉来自 brand kit（品牌标志 + 色彩 + 字体 + 组件规范），同样走 Ant Design 的 **design token**
而不是逐组件覆盖 CSS：

| 文件 | 作用 |
|---|---|
| `src/styles/brand-theme.js` | ConfigProvider 的 token 与组件级配置：主色 `#146BFF`、荧光绿 `#C9FF3D`、底色 `#F4F7FB`、正文 `#111827`、圆角 12/20/999、Noto Sans SC 字体栈 |
| `src/styles/brand.css` | token 表达不了的细节（深色区块网格、焦点环、表格去竖线、菜单选中绿点、滚动条、进入动效） |
| `src/components/BrandMark.vue` | 品牌标志组件（64 画布 SVG，`tone=brand/ink/plain`，最小 24px 仍可识别） |
| `src/components/PageHeader.vue` | 统一页头：可选 eyebrow + 900 字重标题 + 一行说明 + 右侧操作 |

因为走 token，新加页面不写一行样式就能跟上视觉；改主题只动 `brand-theme.js`。

**兼容层**：老页面里有 269 处 `var(--apple-*)`，`brand.css` 把同名变量指到 `--brand-*`，
所以一次换色全站生效。新代码请直接用 `--brand-*`，别再加 `--apple-*`。

标志出现的位置：登录/找回密码页、用户端与管理端侧栏、空态首屏、`public/favicon.svg` 与
`<title>QBot · QQ 机器人分发平台</title>`。

完整的品牌规范（标志结构、色板、字阶、组件形状、改视觉的正确姿势）见 **[docs/BRAND.md](docs/BRAND.md)**。

### 页面白屏的两个守护脚本

`<script setup>` 是同步执行的普通函数，**「先用后定义」会在 setup 阶段抛 TDZ 错误**
（`Cannot access 'x' before initialization`）——Vite 编译完全通过，浏览器里却是整页空白，
控制台只有一行错。本仓库踩过三次（`Welcome` / `Presets` / `GlobalFilters`），所以做成脚本：

```bash
cd frontend
npm run check:setup     # 静态扫：顶层 const 引用了后面才声明的名字（毫秒级）
npm run check:render    # 渲染冒烟：jsdom + SSR 把 41 个页面各 render 一次
```

`build` 已内置 `check:setup`（零成本），`check:render` 需要 jsdom（devDependency），
建议改完页面手动跑一次——它会真的执行 setup 和模板，比「编译通过」可信得多。

## 本地启动

```bash
# 后端
cd backend
cp .env.example .env          # 按需改；CREDENTIAL_ENCRYPTION_KEY 生产必填
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000

# 前端（另开一个终端）
cd frontend
npm install
npm run dev                   # http://localhost:3000，已配好 /api → 8000 代理
```

`npm run dev` 固定带 `--host 127.0.0.1`：Windows 上 Vite 默认只监听 `::1`，
而 `tests/ui_smoke.py` 和一部分工具走 `127.0.0.1`，只绑 IPv6 会连不上（表现为
`ConnectError 10061`）。

首次访问注册账号即可。管理后台需要把用户 `role` 改成 `admin`：

```sql
UPDATE users SET role='ADMIN' WHERE username='你的账号';
```

## 测试

三十二个脚本一共 **1099 项断言**，都是真实调用（不打 mock）：

```bash
cd backend
python tests/gateway_test.py         # 22 项：WS 重连策略（凭据错误停止、op7、running 判定）
python tests/auth_security_test.py   # 30 项：极验、邮箱验证码（限频/单次/错码）、绑定邮箱、登录风控
python tests/smoke_test.py           # 40 项：注册→绑定（含绑定时选通道）→op13 验签→快捷回复→管线→幂等
python tests/api_test.py             # 34 项：在线函数 / 出站密钥 / 插件上传安装
python tests/admin_test.py           # 46 项：管理后台全接口 + 插件审核上架全流程
python tests/ops_test.py             # 30 项：欢迎语 / 消息尾巴 / 发送日志 / 平台敏感词
python tests/password_test.py        # 27 项：找回密码（令牌、过期、复用、管理员兜底）
python tests/rating_test.py          # 37 项：插件评分与反馈闭环
python tests/presets_test.py         # 18 项：消息预设（内置只读、payload 校验、越权）
python tests/batch_test.py           # 50 项：批量机器人操作（含导入时指定通道）+ 群管理接口
python tests/schedule_test.py        # 59 项：定时消息（cron 解析、排期、实际触发）
python tests/chat_test.py            # 38 项：会话聚合（群聊/单聊分组、真实群名、筛选）、智能发送
python tests/sse_test.py             # 22 项：会话实时推送（总线、ready 帧、inbound 推送、场景过滤、断连清理）
python tests/customapi_test.py       # 43 项：自定义 API 规则（校验、试跑真打 HTTP、变量/JSON 模板、多结果、判错、超时、POST、越权、管线命中）
python tests/rbac_test.py            # 26 项：细粒度管理员权限（限制、越权、恢复）
python tests/plugin_console_test.py  # 29 项：插件日志、SSE、触发、重启、清空、删机器人后重装不带残留
python tests/insights_test.py        # 40 项：登录/审计日志、排行榜、更新日志、资料历史
python tests/risk_test.py            # 30 项：封禁解封、密钥审核、API 调试
python tests/billing_test.py         # 43 项：钱包、订单、卡密、配额包、代理、插件分成
python tests/pay_test.py             # 42 项：易支付 V1（验签、金额与状态校验、履约、幂等、同步跳转、未配置保护、跑完还原配置）
python tests/mail_template_test.py   # 27 项：HTML 邮件模板（品牌文案/验证码/转义/multipart/text+html 双版本）
python tests/order_mail_test.py      # 21 项：到账/支付成功通知（金额、余额、订单号、跳过规则、假 sender 截获）
python tests/workbench_test.py       # 21 项：工作台汇总（空账号引导、绑定后计数、快捷回复/API 规则计数、账号隔离）
python tests/quota_test.py           # 32 项：只算发送、收到不扣额度、跳过原因、预警邮件模板与跳过规则
python tests/quickstart_test.py      # 20 项：六步向导数据、凭据校验、回调连通性、越权与鉴权
python tests/developer_test.py       # 28 项：开发者中心概览、SDK 包内容、manifest schema、鉴权
python tests/sdk_example_test.py     # 15 项：示例插件走真实 stdio 协议（命令/关键词/按钮/null）
python tests/plan_test.py            # 46 项：套餐目录、免费开通、付费下单+回调开通、只按发送计费与超限拦截、额度提醒模板
python tests/pay_insite_test.py      # 31 项：站内扫码支付（V2 下单参数、二维码/跳转、续付换通道、越权，用本地假网关）
python tests/sdk_test.py             # 45 项：插件 SDK（单元 + 真实子进程端到端）
python tests/e2e_full_test.py        # 35 项：一条命令跑完整业务流（可传 --appid/--secret 用真机）
python tests/ui_smoke.py             # 72 项：走 Vite 代理，验证每个页面依赖的接口契约
```

三十一个后端脚本共 **1027 项**，加 `ui_smoke.py` 的 72 项，合计 **1099 项断言**。

`ui_smoke.py` 需要后端在 8000、前端 dev server 在 3000。

需要直连数据库的脚本（提权、改配置、备份商户密钥）统一用 `app.db.base.run_db(coro)`，
不要用裸 `asyncio.run()`：asyncpg 的连接绑定事件循环，第二次 `asyncio.run` 复用上一轮的连接会直接报错。
细节见 [docs/DB.md](docs/DB.md)「脚本与测试里的事件循环」。

`e2e_full_test.py` 传真实凭据时会真的连 QQ 网关（不传则用假 AppID 只验平台内部链路）：

```bash
python tests/e2e_full_test.py --appid 你的AppID --secret 你的Secret --keep
```

构建报 `memory allocation of N bytes failed` 是 Node 默认堆不够（本机 index chunk
1.6 MB），加一句环境变量再跑：

```powershell
$env:NODE_OPTIONS='--max-old-space-size=3072'; npx vite build
```


## 部署

见 **[deploy/README.md](deploy/README.md)**。要点：QQ 回调只认 **HTTPS + 80/443/8080/8443**，
所以必须经 nginx 443 对外，backend 不要直接暴露。

```bash
cp deploy/.env.example .env    # 填 SECRET_KEY / CREDENTIAL_ENCRYPTION_KEY / PUBLIC_BASE_URL
docker compose up -d --build
```

**国内机器构建**：`pypi.org` 常常连不通（`apt` 正常，`pip` 卡住 → 构建看起来「没动静」），
固定加镜像参数：

```bash
docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple backend
```

线上实例与运维速查：`/srv/qqbot/DEPLOY.md`（宿主 nginx 与其它站点共存、certbot 续期、
备份命令）。前端是 `vite build` 后拷到 `/srv/qqbot/web`，注意该目录属主是 `www-data`，
整目录替换要先 `sudo rm -rf` 掉旧目录，否则删不动。

## 目录结构

```
ypt/
├── backend/
│   ├── app/
│   │   ├── core/          # 配置、安全、凭据加密(crypto)、事件目录(events)、错误码(errors)
│   │   ├── api/v1/endpoints/   # auth bots callback events keywords webhook plugins functions openapi admin agent
│   │   ├── services/      # qq_api(网关客户端) qq_gateway(WS) ingest(入库) dispatcher(分发)
│   │   │                  # plugin_runtime(插件) code_sandbox(在线函数)
│   │   ├── models/        # 数据模型
│   │   └── main.py
│   ├── plugins/echo-bot/  # 示例插件（子进程运行时，可直接上传试用）
│   ├── tests/             # smoke_test / api_test / ui_smoke
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── api/           # 与后端契约一一对应的 API 层
│       └── views/         # Login bots/ keywords/ plugins/ customapi/ admin/
├── deploy/                # nginx.conf、部署说明、环境变量模板
├── docs/QQ_OPENAPI_NOTES.md   # 官方文档研读结论（必读）
└── docker-compose.yml
```

## 关键设计取舍

**凭据加密**：`AppSecret` 用 AES-GCM 落库，接口只回显 `a1b2****9z8y`。
主密钥来自 `CREDENTIAL_ENCRYPTION_KEY`，没配就从 `SECRET_KEY` 派生（仅限本地）。
换主密钥会让已存密文全部解不开，务必先备份。

**插件隔离**：插件跑在独立子进程，stdio 行分隔 JSON 通信，超时杀进程、崩了下次重启、闲置 10 分钟回收。
插件代码永远不碰主进程与数据库。在线函数更进一步：一次性子进程 + `-I` 隔离模式 + 最小环境变量 + 硬超时。

**密钥安全**：自定义 API 的密钥只在创建时返回一次，库里存 sha256 摘要 + 展示前缀，停用后立即 401。

**事件幂等**：`bot_events` 上有 `(bot_id, event_id)` 唯一约束，QQ 重试推送不会重复回复。

## 已知边界

- 商业化模块（代理分销 / 卡密 / 在线支付）只保留了数据模型，接口未做，属三阶段。
- 管理后台没有「新建用户」「余额调整」的专用 UI（接口支持 `balance` 字段，但未做交互）。
- 插件 `container` 运行时只留了 manifest 入口，未实现容器编排。
- 在线函数的隔离依赖进程级限制，生产建议迁进一次性容器。
- 前端 `Dashboard` 打包后 516 kB（含 echarts），还没做按需拆分。


