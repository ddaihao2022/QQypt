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

说明：充值采用文档规定的用户确认后到账流程；当前接入在控制台提供充值入口与重试引导，不自动扣款或代替用户创建支付。
TokenDance 端点 `429` 的额度语义以响应头为准，不把普通限流误判为周期额度耗尽。

## 5. 接口一览

| 方法与路径 | 鉴权 | 说明 |
|---|---|---|
| `GET /api/v1/ai/tokendance/status` | 登录 | 连接状态、脱敏 Key hint、恢复动作/引导、App URL |
| `POST /api/v1/ai/tokendance/authorize` | 登录 | 生成 state+PKCE 并返回 TokenDance 授权 URL |
| `GET /api/v1/ai/tokendance/callback` | 否（一次性 state+PKCE） | 授权码换 Key，加密保存，重定向到前端状态页 |
| `DELETE /api/v1/ai/tokendance` | 登录 | 断开本地授权并删除密文 |
| `GET /api/v1/ai/tokendance/models?force_refresh=false` | 登录 | 公开模型目录中支持 `openai:chat-completions` 的模型；10 分钟进程缓存，失败用兜底列表 |
| `GET /api/v1/ai/tokendance/pricing` | 登录 | 用成员账号 Key（优先 `TOKENDANCE_MEMBER_API_KEY`，否则已连接用户 Key）查询实时分润价目 Markdown |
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
