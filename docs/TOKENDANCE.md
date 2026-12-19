# TokenDance 产品接入（替代 QBot AI 额度购买）

本文件记录 QBOT 对 TokenDance 产品接入的落地方式。依据 TokenDance 官方文档：
[AI 接入](https://tokendance.space/docs/ai-integration.md)、
[应用归因](https://tokendance.space/docs/app-attribution.md)、
[OAuth 式 API Key 授权](https://tokendance.space/docs/api-key-oauth.md)、
[会话粘滞](https://tokendance.space/docs/session-affinity.md)、
[Agent 支付](https://tokendance.space/docs/agent-payment.md)。

## 1. 产品变化：TokenDance 替代 AI 额度购买

- 用户不再购买 QBot AI 额度包。用户在「AI 对话」页连接自己的 TokenDance 账号，内置 AI 使用该用户授权 Key
  调用 TokenDance 模型，费用从用户自己的 TokenDance 账户按量扣除，**不扣 QBot AI 额度**。
- 前端已移除「AI 额度」菜单和额度购买页；旧地址 `/billing/ai` 重定向到 `/ai`。
- 后端旧接口 `GET /api/v1/ai/packs` 返回 `[]`，`POST /api/v1/ai/packs/{id}/buy` 返回 410 并引导使用 TokenDance；
  `AI_CREDIT_PURCHASE_ENABLED=false` 为默认值，仅历史对账需要时才可显式打开。
- `bot_ai_configs.ai_source` 新增并默认 `tokendance`；迁移把已有机器人配置也切到 `tokendance`。
  `platform` 字段值仅作为内部/历史兼容路径保留，控制台不再提供选择或购买入口。
- 旧 `ai_credit_*` 表、历史余额与流水保留只读用于对账；新 TokenDance 调用不扣旧额度、不写旧额度流水，
  `ai_usage_logs` 仍记录真实输入/输出 token，`cost_tokens=0`。
- 本轮替代的是对话额度购买与对话模型调用；知识库 embedding / rerank 仍沿用站点已有后台模型配置，
  它们不消耗旧 AI 额度。

## 2. 应用与归因

| 项目 | 值 |
|---|---|
| 应用名称 | `QBOT`（OAuth `key_name=QBOT`） |
| App URL | `https://qqbot.sparkmaker.online/`（保留末尾斜杠，三处完全一致） |
| 应用 ID | `01MA6XV8AX8Z2AAK4AVARVVCFR` |
| OAuth 参数 | `app_url=https%3A%2F%2Fqqbot.sparkmaker.online%2F&key_name=QBOT` |
| 请求归因 | 所有 TokenDance 模型请求带 `X-App-URL: https://qqbot.sparkmaker.online/`，覆盖 Key 上的归因 |
| 定价请求头 | 应用定价白名单尚未开通，**不发送**应用定价请求头；按平台标准价格计费 |

相关配置在 `backend/app/core/config.py` 与 `backend/.env.example`：

```env
TOKENDANCE_GATEWAY_BASE_URL=https://tokendance.space/gateway/v1
TOKENDANCE_AUTH_URL=https://tokendance.space/auth
TOKENDANCE_EXCHANGE_URL=https://tokendance.space/portal/api/v1/auth/keys
TOKENDANCE_APP_URL=https://qqbot.sparkmaker.online/
TOKENDANCE_APP_NAME=QBOT
TOKENDANCE_APPLICATION_ID=01MA6XV8AX8Z2AAK4AVARVVCFR
# 留空则用 PUBLIC_BASE_URL + /api/v1/ai/tokendance/callback（线上必须 HTTPS）
TOKENDANCE_CALLBACK_URL=
TOKENDANCE_DEFAULT_MODEL=deepseek-v4.1-flash
TOKENDANCE_TIMEOUT_SECONDS=60
TOKENDANCE_OAUTH_STATE_TTL_SECONDS=600
# 可选：应用成员账号 Key，仅用于查询分润价目；留空用当前已连接用户的 Key
TOKENDANCE_MEMBER_API_KEY=
AI_CREDIT_PURCHASE_ENABLED=false
```

生产上线前确认 `PUBLIC_BASE_URL=https://qqbot.sparkmaker.online`（或显式设置 `TOKENDANCE_CALLBACK_URL`），
并与 TokenDance 应用后台登记的 App URL 保持一致；修改 App URL 前需评估 Key 归因和历史收益不会自动迁移。

## 3. OAuth PKCE 流程

1. 用户登录 QBot，在 `/ai` 点击「连接 TokenDance」。前端调用 `POST /api/v1/ai/tokendance/authorize`（需登录）。
2. 后端生成：
   - `code_verifier`：`secrets.token_urlsafe(64)`（86 字符，合法 PKCE 字符集），仅服务端加密保存；
   - `code_challenge = base64url(SHA256(verifier))`，`code_challenge_method=S256`；
   - 一次性随机 `state`，数据库只存 `SHA-256(state)`，10 分钟有效；TokenDance 官方回调只保证带回 `code`、不保证透传额外顶层 `state`，因此 `state` 放进 `callback_url` 自身的查询串（`callback_url?...&state=...`，平台追加 `code` 后会原样回到回调），同时写入短期 `HttpOnly + SameSite=Lax + Secure` Cookie `td_oauth_tx` 兜底；不落日志；
   - `callback_url`、`app_url`、`key_name=QBOT`，拼出 TokenDance 授权地址返回给前端整页跳转。
3. TokenDance 回调 `GET /api/v1/ai/tokendance/callback?code=...`（无需登录态，靠高熵一次性 state + PKCE 防伪；优先读取回调查询串里的 `state`，没有则读短期 `td_oauth_tx` Cookie）：
   - 查 state 哈希、校验未过期，**取到即删除**（重放返回 `invalid_state`），回调响应立即清除 `td_oauth_tx` Cookie；用户拒绝授权则返回 `access_denied`；
   - 服务端用 `code + code_verifier + code_challenge_method=S256` 调
     `POST https://tokendance.space/portal/api/v1/auth/keys` 换取 `{key}`；
   - Key 用平台主密钥 `encrypt_secret`（AES-GCM）加密落库，只保存首尾脱敏 `key_masked`；
   - 重定向回 `{FRONTEND_BASE_URL|PUBLIC_BASE_URL}/ai?tokendance=connected` 或 `?tokendance_error=固定错误码`；
     重定向 URL 不包含 Key、授权码或 verifier。
4. 前端 `/ai` 展示连接状态；OAuth 回调结果用固定错误码映射为中文提示。

安全边界：API Key 永不下发前端、不写入 URL/日志/聊天记录；授权码只能用一次；`state` 与 verifier 一次性；
断开连接删除本地密文，彻底作废仍需到 TokenDance 控制台删除对应 API Key。

## 4. 模型调用与恢复动作

- 后端路由在 `app/services/tokendance.py`（授权、模型目录、价目）与 `app/services/ai_gateway.py`（回答/试跑/流式）。
- `BotAIConfig.ai_source` 默认 `tokendance`：按机器人所属用户的加密授权 Key 解密后作为
  `Authorization: Bearer <user-key>`；`base_url=https://tokendance.space/gateway/v1`，`model` 为 TokenDance 模型 ID。
- 请求同时带：
  - `X-App-URL`：请求级应用归因；
  - `X-Session-ID`：当前会话稳定标识，用于 TokenDance 会话粘滞/上游提示词缓存；
  - 不发送 `X-Site-URL`、不发送应用定价请求头。
- 未连接 TokenDance 时保存启用的配置会被 400 拒绝；实际回答/试跑会返回连接引导并写失败日志。
- OAuth 创建 Key 时带 `app_url`，以后每个模型请求仍显式带 `X-App-URL`，请求归因覆盖 Key 归因。

失败响应头 `TokenDance-Recovery-Action` 会被 `_complete` / `stream_complete` 读取并记录到
`tokendance_authorizations.recovery_action`、写失败日志 `error="TokenDance[action]: ..."`，返回给机器人主人：

| 响应头 | 持久化/界面 | 引导动作 | 后续恢复 |
|---|---|---|---|
| `top_up_balance` | `action_required` / 橙色「TokenDance 余额不足」 | 提示去 TokenDance 控制台充值，不扣 QBot 额度 | 原 Key 仍有效；充值后重试成功自动清除 |
| `reauthorize_api_key` | `authorization_lost` / 「需要重新授权」 | 阻断旧 Key 的后续上游请求，提示在 `/ai` 重新连接 | OAuth 成功后新密文覆盖旧密文并清除状态，用新 Key 恢复 |
| `api_key_quota` | `action_required` / 「周期额度已用完」 | 提示等待额度重置（每日/每周/每月）或重新授权 | 周期重置后成功调用自动清除 |
| 无恢复头但 HTTP 401/403 | 按 `reauthorize_api_key` 处理 | 引导重新授权 | 同上 |
| 成功调用 | `last_used_at` 更新，清除恢复动作与详情 | — | — |

说明：充值采用文档规定的用户确认后到账流程；系统不自动扣款，用户确认金额并完成支付后轮询到账并重试。
TokenDance 端点 `429` 的额度语义以响应头为准，不把普通限流误判为周期额度耗尽。

### 4.1 余额不足唤起充值并重试（TokenPay 必做第 3 项）

对照 TokenPay 三项必做：① OAuth 授权获取 Key（第 3 节）；② 请求携带唯一 APP URL（第 2/4 节，`X-App-URL` 固定为 `https://qqbot.sparkmaker.online/`，与 OAuth `app_url` 一致）；③ 余额不足唤起充值并重试（本节）。

当模型调用返回 `TokenDance-Recovery-Action: top_up_balance`：

1. 后端记录恢复状态（`recovery_action=top_up_balance`、`status=action_required`），试跑结果/连接状态带出恢复动作；用户仍会收到清楚的余额不足提示，普通回答不扣 QBot 旧额度。
2. 控制台「AI 对话」页橙色恢复横幅或连接卡片的「充值余额」，以及 BotAI 试跑失败提示里的「充值并重试」，会打开 `TokenDanceTopUp.vue` 充值弹窗；按用户选择金额（整数元，1–100000）调用后端创建充值会话：
   - `POST https://tokendance.space/portal/api/v1/payment/sessions`，`Authorization: Bearer <当前用户的 TokenDance Key>`，body `{"amount": 10}`；
   - 后端只回白名单字段：`id / amount / status / payment_url / alipay_url / expired_at / created_at / paid_at`，不返回 Key；前端不直接把 `payment_url` 当网页打开。
3. **支付方式按 TokenDance Agent 支付文档：**
   - PC 端用 `qrcode` 把 `payment_url`（聚合码内容，微信/支付宝可扫）渲染为二维码；
   - 移动端只显示「打开支付宝支付」按钮（`alipay_url` 深链），不展示/打开 `payment_url`；缺失 `alipay_url` 时提示改用 PC 端扫码或稍后重试。
4. 前端创建成功后每 **3 秒**轮询 `GET /api/v1/ai/tokendance/topup/sessions/{session_id}`（后端再调 TokenDance `GET /portal/api/v1/payment/sessions/{id}`，仍使用当前用户的 Key）；`pending` 只提示等待，`failed / closed / refunded` 明确说明未完成；以 `expired_at` 停止过期订单。
5. **只有 `status == "paid"` 才视为到账**：后端清除 `top_up_balance` 恢复动作并把账号状态恢复 `connected`；弹窗显示充值成功。
6. **重试原请求**：
   - 在 BotAI「试跑」因余额不足失败时，弹窗到账后**自动重新执行同一句试跑问题**（`runTest` 或 `runStreamTest`，保留原输入）——这就是完整的「唤起充值 → 到账 → 重试原请求」演示闭环；
   - 在「AI 对话」页充值到账后自动刷新连接状态，清除余额不足横幅；之后重新发起原 QQ 消息/新的调用即可成功。真实 QQ 会话的失败消息不会在无人工触发的情况下自动重发，避免重复回复群消息。

接口（均需登录，用当前用户的授权 Key）：

- `POST /api/v1/ai/tokendance/topup/sessions` body `{amount:int}`（1–100000）：创建充值会话；未连接/需重新授权/上游错误分别返回清晰 400/409/502。401/403 会标记 `reauthorize_api_key`。
- `GET /api/v1/ai/tokendance/topup/sessions/{session_id}`：查询状态，`paid` 时清除 `top_up_balance`；订单号格式校验，不接受任意 URL（防 SSRF）。
- 配置：`TOKENDANCE_PAYMENT_BASE_URL=https://tokendance.space/portal/api/v1`（测试可覆盖）。

专项测试 `backend/tests/ai_tokendance_topup_test.py`（24 项）：金额校验、会话创建请求/鉴权/白名单响应、pending 不误清、paid 清除恢复、失败/退款/关闭不到账、401/403 标记重授权、未连接拦截、5xx/网络异常映射、非法订单号防 SSRF、重复查询幂等。

## 5. 接口一览

| 方法与路径 | 鉴权 | 说明 |
|---|---|---|
| `GET /api/v1/ai/tokendance/status` | 登录 | 连接状态、脱敏 Key hint、恢复动作/引导、App URL |
| `POST /api/v1/ai/tokendance/authorize` | 登录 | 生成 state+PKCE 并返回 TokenDance 授权 URL |
| `GET /api/v1/ai/tokendance/callback` | 否（一次性 state+PKCE） | 授权码换 Key，加密保存，重定向到前端状态页 |
| `DELETE /api/v1/ai/tokendance` | 登录 | 断开本地授权并删除密文 |
| `GET /api/v1/ai/tokendance/models?force_refresh=false` | 登录 | 公开模型目录中支持 `openai:chat-completions` 的模型；10 分钟进程缓存，失败用兜底列表 |
| `GET /api/v1/ai/tokendance/pricing` | 登录 | 用成员账号 Key（优先 `TOKENDANCE_MEMBER_API_KEY`，否则已连接用户 Key）查询实时分润价目 Markdown |
| `POST /api/v1/ai/tokendance/topup/sessions` | 登录 | 用当前用户 TokenDance Key 创建充值会话（`amount` 为 1–100000 整数元），返回收款码内容/支付宝深链 |
| `GET /api/v1/ai/tokendance/topup/sessions/{session_id}` | 登录 | 查询充值订单；`paid` 时清除 `top_up_balance` 恢复动作；前端约每 3 秒轮询 |
| `GET /api/v1/ai/overview` | 登录 | 机器人列表，新增每台 `ai_source` 字段供界面展示 |
| `GET /api/v1/ai/packs` / `POST .../buy` | 登录 | 旧额度购买已停用：分别返回 `[]` / 410 |

数据模型与迁移：
- `tokendance_authorizations`：每用户一行，`api_key_encrypted`、`key_masked`、`status`、`recovery_action`、
  `recovery_detail`、`app_url`、`authorized_at`、`last_used_at`。
- `tokendance_oauth_states`：`state_hash`、`state` 对应用户、加密 `code_verifier`、`callback_url`、`expires_at`。
- 迁移 `0005_ai_source_default` 加 `bot_ai_configs.ai_source` 默认 `tokendance` 并迁移旧值；
  `0006_tokendance_integration` 建两张 OAuth 表（均使用 IF NOT EXISTS）。

## 6. 界面变化

- `views/ai/AIChatIndex.vue`：改为 TokenDance 连接卡片（连接/重新授权/断开/状态恢复提示/脱敏 Key/最近使用/App URL
  归因说明/实时分润价目弹窗）与机器人列表（来源标签、模型、本月调用）。不再展示或购买 QBot AI 额度。
- `views/bots/BotAI.vue`：移除额度余额与购买按钮；模型下拉改用 TokenDance 实时模型目录（默认 `deepseek-v4.1-flash`）；
  保存固定 `ai_source=tokendance`；试跑/流式试跑提示会计入 TokenDance 账户用量；结果表显示「由你的 TokenDance 账户按量计费，不扣 QBot AI 额度」。
- `src/router/index.js`：`/billing/ai` 重定向 `/ai`；删除旧 `AIQuota.vue` 购买页。
- `src/components/NavMenu.vue`：AI 子菜单为「TokenDance 与对话」；移除「AI 额度」菜单项。

## 7. 测试与上线

- 新测试 `backend/tests/tokendance_integration_test.py`（65 项）：PKCE、授权 URL、callback_url 自带 state / Cookie 兜底、state/verifier 加密与一次性、
  回调换 Key、密文存储/脱敏、拒绝与重放、网关请求头/模型/SSE、恢复动作闭环、默认 TokenDance 且无 QBot 额度仍可回答、
  preview/stream_preview/stream_answer、旧额度购买下线、模型目录过滤缓存、成员 Key/用户 Key 分润价目、断开连接。
- 既有 AI 回归脚本使用显式 `ai_source="platform"` 验证核心对话/知识库/引用/缓存/风险逻辑仍通过。
- 前端 `npm run build` 与 `npm run check:render`（52 个页面文件）通过。
- 生产验证需用户本人登录 QBot 后点击「连接 TokenDance」完成官方授权；在此之前我们不会代替用户授予账户权限，
  无法产生真实 TokenDance 账户调用。部署后可先验证 `/api/v1/ai/tokendance/status`、模型目录、授权 URL 参数与旧购买接口已停用。
