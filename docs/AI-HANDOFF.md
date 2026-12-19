# AI 人工接管与飞书/邮件通知

目标：对于 AI 觉得需要人工处理、或用户明确要求人工的聊天，不硬答/不编造，立即回复人工接管话术，并通过**飞书自定义机器人**和/或**邮件**通知人工；通知里带用户原问题、AI 草稿、原因与会话直达链接，人工可在 QBot「会话」页用现有发送面板以机器人身份回复。

## 1. 触发方式

机器人 AI 配置页新增「人工接管通知」区（独立开关，默认关闭；不改变普通 AI 行为）：

1. **显式关键词（直接接管，不调用 AI）**
   - 默认关键词：`转人工、转接人工、人工客服、人工服务、人工处理、人工坐席、找人工、要人工、真人客服、联系真人、投诉、退款、我要退款、申请退款、退钱、赔偿、起诉、律师、报警、被骗、账号被盗、盗号、封号、解封、申诉`。
   - 可在配置中填写自己的关键词（逗号/分号/换行分隔），填写后覆盖默认列表。
   - 命中时**跳过 TokenDance/模型调用**，直接回复接管话术并通知人工，不消耗 AI token；即使 TokenDance 未授权/额度不足也能转人工。
2. **AI 判断需要人工**
   - 开启「让 AI 判断是否需要人工」后，仅对启用接管的机器人，在系统提示末尾追加判断规则，要求模型在无法可靠回答、投诉/纠纷/退款/赔偿/法律风险、账号申诉等场景输出 `[[NEED_HUMAN]]` 标记。
   - 模型输出中的 `[[NEED_HUMAN]]` 会被服务端剥离；**AI 草稿只进人工通知，不会发给用户，也不会写入回答缓存**；用户只收到接管话术。
   - 兜底：若模型没有输出标记但回答明显在推给人工（如「建议您联系人工客服」「转接人工」等固定短语），同样转接管。
3. **冷却**：同一机器人 + 会话（群/单聊/频道 target）5 分钟内只调度一次通知，避免用户连续追问刷爆飞书/邮箱；接管话术仍正常回复。

开启 AI 判断后，为保证整段回答判断准确，单聊的流式回复会改为**缓冲完整回答后再一次性发出**（普通回答仍按一条消息返回，不拆片）；群聊本来就是一次性发送。关闭人工接管或关闭 AI 判断则恢复原流式行为。

## 2. 通知渠道与配置

配置存在 `ai_handoff_configs` 表（每机器人一行，迁移 `0007_ai_handoff`）：

| 字段 | 说明 |
|---|---|
| `enabled` | 是否启用人工接管；启用前必须至少配置一个渠道 |
| `feishu_webhook_encrypted` | 飞书自定义机器人 webhook 完整地址，AES-GCM 加密保存；只接受 `https://open.feishu.cn/open-apis/bot/v2/hook/...` 或 `https://open.larksuite.com/open-apis/bot/v2/hook/...` |
| `feishu_secret_encrypted` | 可选「签名校验」密钥，AES-GCM 加密保存；发送时按飞书规则计算 `timestamp` + `sign`（HMAC-SHA256/base64） |
| `emails` | 通知邮箱，最多 20 个，逗号/分号分隔，保存前校验格式 |
| `keywords` | 自定义转人工关键词；留空用内置默认 |
| `ai_detect_enabled` | 是否启用 AI 自我判断标记（默认开） |
| `reply_text` | 接管时回复用户的话术（默认「这个问题需要人工同事进一步处理，我已经帮您转给人工，请稍等。」） |

飞书配置步骤：飞书群 → 设置 → 群机器人 → 添加自定义机器人 → 复制 Webhook 地址；如启用了签名校验，同时把密钥填到 QBot。邮件走现有平台 SMTP（`SMTP_HOST` 等，见 `backend/.env.example`）；未配置 SMTP 时页面会提示邮件渠道暂不可用，飞书仍可单独使用。

接口（均需登录且只能操作自己的机器人）：

- `GET /api/v1/bots/{bot_id}/ai/handoff`：返回启用状态、`feishu_configured`、脱敏 `feishu_webhook_hint`、`feishu_secret_configured`、邮箱、关键词、默认关键词、AI 判断开关、接管话术、`smtp_configured`；**绝不回显 webhook 完整地址/签名密钥明文**。
- `PUT /api/v1/bots/{bot_id}/ai/handoff`：保存配置。`feishu_webhook`/`feishu_secret` 传 `null` 或省略表示保留已存密文，传新值替换，`clear_feishu_webhook`/`clear_feishu_secret=true` 清除；校验失败返回 400 且不留下半成品数据。
- `POST /api/v1/bots/{bot_id}/ai/handoff/test`：向已保存的渠道发测试通知，返回每个渠道的 `{channel, ok, message}`；不写会话、不回复用户，也不受 5 分钟冷却影响。

BotAI 页面提供完整配置表单与「保存人工接管配置」「发送测试通知」按钮；试跑结果显示 `handoff_required` / `handoff_reason` / `handoff_draft` 提示，但**试跑只展示判断，不会真的发人工通知**。

## 3. 通知内容与会话直达

纯文本通知示例（飞书文本消息 / 邮件正文同源）：

```text
【QBot 人工接管通知】
机器人：小鱼的小助手
会话：群聊 · GROUP_OPENID
用户：昵称/openid
原因：AI 判断需要人工进一步处理（或 命中关键词「退款」 / 用户明确要求人工）
时间：2026-12-19 19:20:00

用户消息：
我上周下的单怎么还没到

AI 草稿（仅供人工参考，未发给用户）：
这个需要人工核对订单。

请打开 QBot 会话页手动回复：
https://qqbot.sparkmaker.online/chat?bot_id=6&scene=group&target=GROUP_OPENID
```

- 链接由公网 `FRONTEND_BASE_URL|PUBLIC_BASE_URL` + `/chat?bot_id=&scene=&target=` 生成，target 已在链接中按 query 参数安全编码。
- 会话页 `Chat.vue` 支持该深链：打开后自动切到对应机器人、场景并选中 `target` 会话线程；若列表尚未刷新到该新会话，也能按 target 直接打开线程。
- 人工在页面右侧「以机器人身份发送」输入回复后，会走现有 QQ 主动/引用回复发送链路并写发送日志；不需要人工直接操作 QQ。
- 通知发送在后台 `asyncio` 任务里执行（飞书 8 秒超时、邮件沿用 mailer 15 秒超时），**不阻塞用户收到接管话术**；发送失败只记服务端 warning，不在日志打印 webhook token/签名密钥。

## 4. 代码位置

- `backend/app/services/ai_handoff.py`：关键词/AI 标记判定、提示词规则、飞书签名发送、邮件投递、通知文案、会话链接、冷却、后台调度。
- `backend/app/api/v1/endpoints/handoff.py`、`backend/app/schemas/ai_chat.py`：配置/测试接口与校验、加密保存。
- `backend/app/models/ai_chat.py`：`AIHandoffConfig`；`backend/alembic/versions/0007_ai_handoff.py`。
- `backend/app/services/ai_gateway.py`：`answer` / `stream_answer` / `preview` / `stream_preview` 接入接管：显式关键词提前短路、AI 标记剥离与接管、流式缓冲、`AIAnswerCache` 缓存键包含接管配置且接管回答不缓存；接管日志仍写 `AIUsageLog`（`ok=True`、`cost_tokens=0`、`answer=接管话术`、真实 usage 在 AI 标记时保留）。
- `frontend/src/views/bots/BotAI.vue`、`frontend/src/api/aiChat.js`：人工接管配置区+测试通知+试跑接管提示。
- `frontend/src/views/chat/Chat.vue`：会话深链。

## 5. 测试

`backend/tests/ai_handoff_test.py`（47 项）：关键词/AI 标记/提示词、飞书签名与业务错误、邮件投递、配置校验/加密/不回显/清除/测试通知、正式非流式与流式的关键词/AI 标记/普通回答、试跑不真通知、冷却只调度一次、会话链接与草稿不下发用户。

回归：`ai_handoff_test` + 既有 TokenDance/AI 共 16 个后端测试脚本 **839 项全部通过**（含真实流式 7 项）。前端 `npm run build` 与 `npm run check:render`（52 个页面文件）通过。

## 6. 上线后如何开启

1. 登录 QBot → 机器人 → AI 对话配置 → 「人工接管通知」。
2. 飞书：把群机器人 webhook（如有签名校验一并填密钥）粘贴到 Webhook / 签名密钥；邮箱：填接收通知的邮箱；按需调整关键词、AI 判断开关、用户接管话术。
3. 先点「保存人工接管配置」，再点「发送测试通知」确认飞书/邮箱能收到。
4. 打开「启用人工接管通知」并保存；在「试跑」输入「转人工」或一句需要人工的问题，确认显示接管提示且不会发真实通知；正式聊天即可触发。
5. 收到飞书/邮件后点会话直达链接，在 QBot「会话」页右侧发送人工回复。
