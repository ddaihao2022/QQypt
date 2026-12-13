# QQ 开放平台接入笔记（2026-12 版）

> 来源：<https://bot.q.qq.com/wiki/develop/api-v2/> 逐章研读 + 实测。
> 这份文档只记录**会影响实现正确性的硬规则**，以及本平台对应落地的位置。

---

## 1. 域名与鉴权

| 项目 | 值 | 备注 |
|---|---|---|
| 统一业务域名 | `https://api.bot.qq.com` | 2026-08-10 官方把全部接口域名统一到这里 |
| 旧域名 | `https://api.sgroup.qq.com` | 老接口兼容，**新接口只在新区** |
| 取 token | `POST https://api.bot.qq.com/app/getAppAccessToken` | 与业务接口同域，不是 `bots.qq.com` |
| 鉴权头 | `Authorization: QQBot {ACCESS_TOKEN}` | 注意是 `QQBot ` 前缀 |
| TraceID | 响应头 `X-Tps-trace-ID` 或 body `trace_id` | 找平台排查时提供 |

**token 规则**

- 有效期 7200 秒；有效期内重复获取返回同一个值。
- 临过期 **60 秒内**刷新才会拿到新 token，旧 token 这 60 秒仍可用。
- 该接口**失败时 HTTP 仍可能是 200**，必须看 body 里的 `code`。
- 业务接口同理：成功返回业务数据，失败返回 `err_code` + `message`，**不要用 message 判类型**。

平台实现：`app/core/errors.py`（错误码翻译 + token 错误判定）、`app/services/qq_api.py`（60 秒提前刷新、业务错误码识别）。

---

## 2. 两种接入方式

| | Webhook | WebSocket |
|---|---|---|
| 谁发起 | QQ 推送到你 | 平台连 `wss://api.bot.qq.com/websocket` |
| 硬要求 | 公网 **HTTPS**，端口只能是 **80/443/8080/8443** | 无公网要求，NAT 后也能跑 |
| 校验 | `op=13` 回 Ed25519 签名；推送验 `X-Signature-Ed25519` | Identify 带 token + intents |
| 开关位置 | 开放平台后台「回调地址」 | 后台关掉 Webhook 即可 |

**同一机器人同一时间只能选一种**，两边必须一致，否则消息不来。平台在 `bots.transport` 记录当前选择。

### 2.1 Ed25519 签名（最容易写错的一处）

seed **不是**直接用 secret，也不是要求 secret 恰好 32 字节，而是「重复填充到 32 字节后截断」：

```
secret = "naOC0ocQE3shWLAfffVLB1rhYPG7"        # 28 字节
seed   = "naOC0ocQE3shWLAfffVLB1rhYPG7naOC"    # 重复后取前 32
```

- 回调校验（op=13）：签名对象 `event_ts + plain_token`，返回 `{plain_token, signature}`。
- 推送验签：签名对象 `timestamp + raw_body`，且 signature 必须是 64 字节、`sig[63] & 224 == 0`。

平台实现：`qq_api.Ed25519Signer`、`endpoints/callback.py`。

### 2.2 WebSocket 连接维护

```
connect → op10 Hello(heartbeat_interval) → op2 Identify → op0 READY(session_id)
        → 每周期 op1 Heartbeat(d=最新 s) → op0 Dispatch 事件
断线 → op6 Resume(token+session_id+seq) 补发遗漏 → op0 RESUMED
op7 = 服务端要求重连（保留会话）  op9 = 会话失效（必须重新 Identify）
```

- Identify 的 `shard: [0, 1]`；`/gateway/bot` 会返回建议分片数和剩余连接数。
- **订阅了没权限的 intents，网关会直接断连**（见下节）。

平台实现：`app/services/qq_gateway.py`（常驻循环 + 心跳 + resume + 指数退避 + 事件并发上限）。

---

## 3. 事件与 Intents 全量

### 3.1 Intents 位

| 能力 | 位 | 事件 | 是否需申请 |
|---|---|---|---|
| GUILDS | 1<<0 | 频道增删改、子频道增删改 | 基础 |
| GUILD_MEMBERS | 1<<1 | 频道成员增删改 | 基础 |
| GUILD_MESSAGES | 1<<9 | `MESSAGE_CREATE`、`MESSAGE_DELETE` | 需申请（私域） |
| GUILD_MESSAGE_REACTIONS | 1<<10 | 表情表态增删 | 需申请 |
| DIRECT_MESSAGE | 1<<12 | 频道私信 | 需申请 |
| **GROUP_MEMBER_EVENT** | **1<<24** | 群成员增减、**入群申请** | 需申请（2026-08 新增） |
| **GROUP_AND_C2C** | **1<<25** | 群 @、**群全量消息**、单聊、群/好友生命周期 | 需申请（QQ 群机器人核心） |
| INTERACTION | 1<<26 | 按钮/快捷菜单/消息反馈/授权 | 需申请 |
| MESSAGE_AUDIT | 1<<27 | 审核通过/拒绝 | 需申请 |
| FORUMS | 1<<28 | 论坛主题/帖子/评论 | 需申请（私域） |
| AUDIO_ACTION | 1<<29 | 上麦/下麦/音频开始结束 | 需申请 |
| PUBLIC_GUILD_MESSAGES | 1<<30 | `AT_MESSAGE_CREATE`、消息删除 | 基础 |

**基础权限只有 GUILDS / GUILD_MEMBERS / PUBLIC_GUILD_MESSAGES。** 其余勾了没权限 → 断连。
平台默认 intents = 三个基础位，其他由用户在「事件订阅」里按已申请能力勾。

### 3.2 事件清单（42 个）

| 分类 | 事件 |
|---|---|
| 系统 | `READY`、`RESUMED` |
| 频道 | `GUILD_CREATE`、`GUILD_UPDATE`、`GUILD_DELETE` |
| 子频道 | `CHANNEL_CREATE`、`CHANNEL_UPDATE`、`CHANNEL_DELETE` |
| 频道成员 | `GUILD_MEMBER_ADD`、`GUILD_MEMBER_UPDATE`、`GUILD_MEMBER_REMOVE` |
| 频道消息 | `MESSAGE_CREATE`、`MESSAGE_DELETE`、`AT_MESSAGE_CREATE`、`PUBLIC_MESSAGE_DELETE` |
| 频道私信 | `DIRECT_MESSAGE_CREATE`、`DIRECT_MESSAGE_DELETE` |
| 表情表态 | `MESSAGE_REACTION_ADD`、`MESSAGE_REACTION_REMOVE` |
| QQ 群消息 | `GROUP_AT_MESSAGE_CREATE`、**`GROUP_MESSAGE_CREATE`**（群全量） |
| QQ 单聊 | `C2C_MESSAGE_CREATE` |
| 群生命周期 | `GROUP_ADD_ROBOT`、`GROUP_DEL_ROBOT`、`GROUP_MSG_RECEIVE`、`GROUP_MSG_REJECT` |
| 群成员 | `GROUP_MEMBER_ADD`、`GROUP_MEMBER_REMOVE`、**`GROUP_JOIN_REQUEST`** |
| 好友 | `FRIEND_ADD`、`FRIEND_DEL`、`C2C_MSG_RECEIVE`、`C2C_MSG_REJECT` |
| 互动 | `INTERACTION_CREATE` |
| 审核 | `MESSAGE_AUDIT_PASS`、`MESSAGE_AUDIT_REJECT` |
| 论坛 | `FORUM_THREAD_CREATE/UPDATE/DELETE`、`FORUM_POST_CREATE/DELETE`、`FORUM_REPLY_CREATE/DELETE`、`FORUM_PUBLISH_AUDIT_RESULT` |
| 语音 | `AUDIO_START`、`AUDIO_FINISH`、`AUDIO_ON_MIC`、`AUDIO_OFF_MIC` |

平台实现：`app/core/events.py`（登记表；场景判定、能否回复、intent 归属都从这里取）。
两条通道的事件统一进 `bot_events` 再分发，所以非消息事件也能被转发/插件/在线函数消费。

### 3.3 互动事件 `INTERACTION_CREATE` 明细

| type | 含义 | 是否必须回应 |
|---|---|---|
| 11 | 消息按钮点击 | **是**，3 秒内 `PUT /interactions/{id}` |
| 12 | 单聊快捷菜单点击 | **是**，同上 |
| 13 | 消息反馈（点赞/点踩） | 否 |
| 14 | 清空会话 | 否 |
| 15 | 故事集进入/退出 | 否 |
| 16 | 切换模型 | 否 |
| 18 / 19 | 用户/群**主动消息授权** | 否 |

`data.resolved` 里有 `button_data`、`button_id`、`message_id`、`feedback_opt`、`authorize_data{opt_scene, scope(c2c_push/group_push)}`。

---

## 4. 消息能力

### 4.1 发送侧 msg_type

| msg_type | 类型 | 字段 | 说明 |
|---|---|---|---|
| 0 | 纯文本 | `content` | |
| 2 | Markdown | `markdown` | 传了它就不能再带 `content`/`ark` |
| 3 | ARK | `ark` | 群/单聊基本用不上，频道侧需模板权限 |
| 7 | 富媒体 | `media.file_info` | 先上传 |
| 8 | 图文卡片 | `card` | 2026-10-28 新增，`type: "tuwen"` |

附加字段：`keyboard`（按钮）、`message_reference.message_id`（引用回复）、`msg_id`+`msg_seq`（被动回复）、`event_id`（响应事件）、`is_wakeup`（单聊互动召回）。

**`event_id` 被动回复只支持** `INTERACTION_CREATE`、`GROUP_ADD_ROBOT`、`GROUP_MSG_RECEIVE`。

### 4.2 接收侧 message_type

| message_type | 含义 |
|---|---|
| 0 | 普通文本（`content`） |
| 3 | 结构化卡片（`ark_data`） |
| 103 | 引用消息（`msg_elements`） |

图片/视频/语音/文件走 `attachments`（用 `content_type` 区分），不是独立 message_type。

### 4.3 被动消息规则（2026-11 调整后）

| 场景 | 有效期 | 每条消息可回复次数 |
|---|---|---|
| 单聊 | 60 分钟 | 4 次 |
| 群聊 | 60 分钟 | 5 次（机器人为群主/管理员时 **50 次**） |
| 频道 | 5 分钟 | — |

- 群消息的 `msg_id` **也能用来发单聊**（`POST /v2/users/{openid}/messages`），私聊回复群里那个人，要求好友关系，次数与群内回复共用同一上限。
- 相同 `msg_id + msg_seq` 重复发送会失败（40054005），靠递增 `msg_seq` 实现多次回复。
- 超过 2 分钟不能撤回自己发的消息。

### 4.4 主动消息频控

| 场景 | Bot 维度 | 单关系维度 | 每日上限 |
|---|---|---|---|
| 单聊 | 企业/个人 10 qps；未认证 5 qps & 30 qpm | 20 qpm | 1000 条/用户 |
| 群聊 | 企业/个人 60 qpm；未认证 30 qpm | 20 qpm | 1000 条/群 |

用户/群管可主动关闭接收，关掉后主动消息一律失败（`40034105`）。

### 4.5 富媒体

| file_type | 类型 | 格式 | 软限 | 硬限 |
|---|---|---|---|---|
| 1 | 图片 | png/jpg | 20MB | 200MB |
| 2 | 视频 | mp4 | 30MB | 200MB |
| 3 | 语音 | silk | 20MB | 200MB |
| 4 | 文件 | 任意 | 200MB | 200MB |

- 超软限**降级为文件**，超硬限报错。
- 两条路：URL 直传（`{file_type, url}`）或分片（`upload_prepare` → PUT 预签名 → `part_finish` → 合并）。
- **单聊与群聊上传通道互相隔离**，文件不能跨场景用；`file_info` 有过期时间。

### 4.6 Markdown

2026-04-23 起**单聊/群聊自定义 Markdown 无需申请模板权限**（频道仍需内邀）。

支持：标题、加粗/斜体/删除线/下划线、链接、图片（可带 `#宽px #高px`）、有序/无序/嵌套列表、块引用、分割线、`\u200B` 换行。

### 4.7 素材管理（Markdown 图片）

`POST /v2/media-images/prepare` → `PUT presigned_url` → `POST /v2/media-images/complete` → 拿到 `qqbot-media://image/v1/<token>`。

- 10MB 上限，png/jpeg/gif/webp，单机器人 100 张。
- **滑动过期 90 天**：每次被消息引用就顺延。
- Content-Type 必须与 prepare 声明一致，否则 COS 403。
- 查询 `GET /v2/media-images`、删除 `DELETE /v2/media-images/{id}/delete`。

---

## 5. 按钮（keyboard）结构

```
keyboard: { id }                       # 平台预设模板
        | { content: { rows: [{ buttons: [Button] }] } }

Button:
  id            同键盘内唯一
  render_data   { label ≤10字符, visited_label, style(0灰框/1蓝框/3白底红字/4蓝底白字) }
  action        { type(0跳转/1回调/2指令), permission{type(0指定用户/1管理员/2所有人)},
                  data, enter, reply, anchor, modal{content≤40字, confirm_text, cancel_text} }
  group_id      同组按钮点一个后其余变灰（仅 action.type=1）
```

按钮点击 → `INTERACTION_CREATE`(type=11) → 3 秒内 `PUT /interactions/{id}` 回应。

---

## 6. 群管理接口（2026-08 起陆续开放）

| 能力 | 接口 |
|---|---|
| 群信息 | `GET /v2/groups/{group_openid}/info` |
| 群成员列表 | `GET /v2/groups/{group_openid}/members` |
| 群成员详情 | `GET /v2/groups/{group_openid}/members/{member_openid}` |
| 批量移除 | `DELETE /v2/groups/{group_openid}/members` |
| 黑名单 | `GET/POST/DELETE /v2/groups/{group_openid}/blacklist` |
| 禁言 | `POST /v2/groups/{group_openid}/restrict_chat_setting` |
| 入群申请列表 | `GET /v2/groups/{group_openid}/join_requests` |
| 审批入群 | `POST .../join_requests/{join_request_id}/approve` |
| 用户信息 | `GET /v2/users/{user_openid}/info`（2026-11 新增） |
| 撤回消息 | `DELETE /v2/groups/{group_openid}/messages/{id}`、`/v2/users/{openid}/messages/{id}` |

另有：自定义菜单（查询/修改全局）、指令面板（增删改查）。
平台实现：`qq_api.py` 的群管理段，路径集中在那一层，官方调整只改一处。

---

## 7. 身份标识

- `user_openid`、`group_openid`、`channel_id` 都是**按 bot 隔离**的，不同 AppID 拿到的 openid 不同。
- 群内成员另有 `member_openid`。
- 2026-11-16 起事件新增 `union_group_openid`（绑定了三方应用时可用于跨应用关联）。

---

## 8. 本平台落地映射

| 能力 | 实现位置 | 状态 |
|---|---|---|
| 凭据代持 + AES-GCM 加密 | `core/crypto.py`、`models/bot.py` | 完成 |
| Webhook 回调（op13 验签 + 推送验签 + 幂等） | `endpoints/callback.py`、`services/ingest.py` | 完成 |
| WebSocket 网关（心跳/重连/resume） | `services/qq_gateway.py` | 完成 |
| 42 个事件统一入库与分发 | `core/events.py`、`services/dispatcher.py` | 完成 |
| 快捷回复（6 种匹配 + 4 种消息类型） | `endpoints/keywords.py` | 完成 |
| 敏感词过滤 | 同上 | 完成 |
| 插件运行时（子进程 / HTTP） | `services/plugin_runtime.py` | 完成 |
| 在线函数沙箱 | `services/code_sandbox.py` | 完成 |
| 消息发送全类型（文本/MD/卡片/富媒体/按钮） | `qq_api.py` | 完成 |
| 错误码翻译与排查提示 | `core/errors.py` | 完成 |
| 群管理 API 封装 | `qq_api.py` | 完成（待接前端） |
| 素材管理 | `qq_api.py` | 完成（待接前端） |
| 按钮/互动回应 | `qq_api.py` `respond_interaction` | 完成（待接前端） |
| 前端页面（事件订阅/通道切换/群管理） | `frontend/` | 待做 |

---

## 9. 踩坑清单

1. Token 接口失败也是 HTTP 200，只看状态码会把失败当成功。
2. Ed25519 的 seed 是 secret 循环填充到 32 字节，不是直接用 secret。
3. 回调端口只能是 80/443/8080/8443，本地 8000 必须套反代才能被 QQ 回调。
4. 订阅未获批的 intents 会导致网关**直接断连**，且不告诉你为什么。
5. `msg_id + msg_seq` 重复会失败，多次回复必须递增序号。
6. 群消息的 msg_id 可用于单聊回复，但与群内回复**共用次数上限**。
7. 富媒体的单聊/群聊上传通道不通，混用会失败。
8. 素材图片 90 天滑动过期，长期不引用的图会失效。
9. 频道侧 `send_message` 要求机器人有 WebSocket 连接在线（`304018`）。
10. 主动消息用户可单方面关闭，失败码 `40034105`，不代表代码有问题。
11. **`intents` 里少了 `GROUP_AND_C2C`（1<<25），网关照样 `READY`、状态照样 `online`，
    但一条群消息/单聊都不会推过来。** 这是最像「代码写错了」的假象：
    连接、心跳、session_id、seq 全都正常，日志里一个错误都没有。
    平台这边把默认值定成
    `group_and_c2c | interaction | guilds | public_guild_messages | guild_members`（=1174405123），
    并且 `PATCH /bots/{id}/transport` 在用户没勾过能力位时会补上默认值
    （`backend/app/core/events.py` 的 `DEFAULT_INTENTS`）。
12. 凭据失效（AppID 被删、Secret 换过）时 `/gateway/bot` 与 token 端点都会返回
    `100007` / `100016`，**重试永远不会好**。平台会把它写进 `ws_last_error`
    并停止重连，别写成「无限重试」——一个失效机器人足以把日志刷满。
13. op7（服务端要求重连）不是故障：保留 `session_id` 和 `seq`，
    用 op6 Resume 补发遗漏事件即可；连着下发 op7 时必须留一个极短间隔，
    否则 `continue` 会空转（实测能把进程内存吃光）。
14. **同一个 AppID 同时只允许一条 WebSocket（`session_start_limit.max_concurrency = 1`）。**
    第二条连上会把前一条踢掉，表现为每 1–3 分钟一次
    `1006 no close frame received or sent`，看起来像心跳没发、像网络抖动，
    实际是自己在踢自己——最典型的原因是**重启后端时旧进程没死透**
    （`Stop-Process` 之后要确认 8000 端口真的没人监听，再起新的）。
    排查时用 `backend/tools/ws_probe.py` 单独连一次：探针能稳定连、平台却反复断，
    基本就是这个原因。
15. **沙箱与正式是两个独立环境，可以同时各连一条**，事件也不会串：
    正式群的 @ 只会推到 `api.bot.qq.com`，沙箱群/频道只推到
    `sandbox.api.sgroup.qq.com`。排查「一条事件都收不到」时先确认群是哪边的：
    平台 `QQBotApi(appid, secret, sandbox=True)` 走沙箱 REST base，
    `ws_probe.py --sandbox --base https://sandbox.api.sgroup.qq.com` 可直接验证。
16. `49xx` 段是连接级错误码（如 `4914 机器人已下架，只允许连接沙箱环境`），
    `websockets` 抛的异常 `str()` 有时是空串，日志里要打 `repr(exc)` 才能看到码，
    否则只剩一句「网关断开」什么信息都没有。


