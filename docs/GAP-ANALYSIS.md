# 与 zk.daqg.top 的功能差距分析

> 依据：2026-12 抓取的 zk.daqg.top 前端 bundle（Vue3 + Vite + Ant Design Vue 4，246 个 chunk、约 190 条路由）
> 与其 chunk 内出现的真实接口名。标注「推测」的部分未能登录验证。

## 零、定位差异先说清

| | zk.daqg.top | 本项目 |
|---|---|---|
| 定位 | 托管 + 插件市场 + **代理分销** + 开发者生态，重商业化 | 托管 + 插件 + API，重技术底座 |
| 页面量 | 约 190 条路由 | 17 个页面 |
| 商业化 | 代理等级/卡密/支付/分成/赞助，20+ 页面 | 仅保留数据模型 |

结论：**不是同一量级的产品**。它像「已经运营两三年、带分销体系的成熟 SaaS」，我们像「技术做得很扎实的早期版本」。
下面按模块列差距，并标出哪些是真缺口、哪些是我们有意不做。

---

## 一、机器人接入

| 能力 | zk | 本项目 | 判定 |
|---|---|---|---|
| 密钥绑定 | ✅ | ✅ AES-GCM 加密 + 脱敏回显 | **我们更强** |
| 扫码快速添加 | ✅ `/bots/quick-add/*`（qrcode/check-qr/bot-info/set-webhook/check-webhook/webhook-url/reset-secret/ip-whitelist/auto-sync 共 9 个端点） | 已删除 | 我们删掉了假实现（QQ 官方无此 OAuth），改成「填凭据 + 生成回调地址 + 引导」。**功能对等，路径更短** |
| 双通道接入 | 未见（推测仅 Webhook） | ✅ Webhook + WebSocket 可切 | **我们更强** |
| 批量添加机器人 | ✅ `/bots/batch-add` | ❌ | **真缺口** |
| 批量重置密钥 | ✅ `/bots/batch-reset-secret` | ❌ | 真缺口 |
| 批量 IP 白名单 | ✅ `/bots/batch-ip-whitelist` | ⚠️ 有字段无逻辑 | 真缺口 |
| 试用机器人（试用→转正） | ✅ `/bots/trial/{create,status,convert}` | ❌ | 缺（属商业化） |
| 机器人配额 / 配额包 | ✅ `/bots/quotas`、`/bot-packages` | ⚠️ 只按天统计收发 | 缺售卖能力 |
| 机器人资料历史 | ✅ `/admin/bots/profile-history` | ❌ | 缺 |
| 收发排行榜 | ✅ `/send-ranking`、`/receive-ranking`、`/bot-count-ranking` | ❌ | 缺（运营看板用） |

---

## 二、消息与应答能力

| 能力 | zk | 本项目 | 判定 |
|---|---|---|---|
| 消息类型 | 文本/Markdown/ARK/键盘/富媒体/原生 MD | 文本/Markdown/ARK/富媒体/**图文卡片**/按钮 | **我们覆盖更新**（卡片是 2026-10 新增） |
| 撤回消息 | ✅ | ✅ | 对等 |
| 群管（成员/禁言/入群审批/黑名单） | ✅ | ✅ 接口已封装，**UI 未做** | 差一层界面 |
| 关键词回复 | ✅ | ✅ 6 种匹配 + 场景过滤 + **在线规则测试（带判定 trace）** | **我们更强** |
| 关键词过滤 | ✅ `/keyword-filter` | ✅ | 对等 |
| **全局敏感词**（平台级，对所有用户生效） | ✅ `/global-filter` | ❌ | **真缺口** |
| **欢迎语** | ✅ `/welcome-message` | ❌ | **真缺口（运营刚需）** |
| **定时消息** | ✅ `/scheduled-message` | ❌ | **真缺口（群运营常用）** |
| **消息尾巴**（每条回复自动追加） | ✅ `/message-tail` | ❌ | 真缺口，实现成本很低 |
| 键盘/按钮预设 | ✅ `/keyboard-preset` + `KeyboardEditor` | ⚠️ 协议支持，但用户得手写 JSON | **体验差一截** |
| Markdown 模板预设 | ✅ `/md-template-preset`、`/md2-template-global` | ❌ | 缺 |
| 群消息 / 私聊消息管理台 | ✅ `/messages`、`/chat`、`/messenger`、`/group-chat`、`ChatWorkspace` | ⚠️ 只有只读记录列表 | 差一个交互式会话界面 |
| 发送日志 | ✅ `/send-logs` | ❌ | 真缺口（排查"为什么没回"必需） |
| 事件全量订阅可视化 | 未见 | ✅ 48 事件可勾选 + intents 权限提示 | **我们更强** |

---

## 三、插件生态

| 能力 | zk | 本项目 | 判定 |
|---|---|---|---|
| 市场 + 上传 + 审核 + 安装 + 配置 | ✅ | ✅（含 zip 安全解压、config_schema 自动渲染表单） | 对等，安全更严 |
| 三种运行时 | 未明确（推测进程隔离） | ✅ 子进程 / HTTP / 容器预留 | **我们更清晰** |
| 插件评分 + 反馈 | ✅ `/my-plugin-ratings`、`/my-plugin-feedback` | ❌ | **真缺口**（市场没有反馈闭环） |
| 插件排行榜 | ✅ `/plugin-leaderboard` | ❌ | 缺 |
| 插件代理分成 | ✅ `/plugin-proxy`、`/admin/plugin-finance` | ❌ | 缺（商业化） |
| 开发者钱包 | ✅ `/developer/wallet` | ❌ | 缺（商业化） |
| 自动更新 | ✅ `/plugin-auto-update` | ⚠️ 有 `auto_update` 字段，无调度 | 缺逻辑 |
| 命令替换 | ✅ `/plugin-command-replace` | ❌ | 缺 |
| 可视化配置设计器 | ✅ `/plugin-settings-designer` | ❌ 只支持手写 JSON Schema | **体验差一截** |
| 插件控制台（实时日志） | ✅ `/plugin-console/:pluginId` | ❌ | 缺（开发调试很需要） |
| 私有插件 / 插件审核 API Key | ✅ `/my-private-plugins`、`/plugin-review` | ⚠️ 支持私有（未上架只有作者可装） | 基本对等 |

---

## 四、自定义 API

| zk | 本项目 | 判定 |
|---|---|---|
| `/custom-api` + `/open-api-docs` + `/openapi-logs`（单通道：签发密钥） | 三通道：**出站密钥** + **入站 HTTP 转发** + **在线函数沙箱** | **我们更强**（多两路） |
| `/admin/review-api-keys`（密钥需审核） | ❌ | 缺（合规向） |
| `/admin/api-debug`（在线调试） | ❌ | 缺 |
| `/api-tools`、`ApiPluginManager` | ❌ | 缺 |

---

## 五、账号、权限与运营

| 能力 | zk | 本项目 | 判定 |
|---|---|---|---|
| 登录 / 注册 | ✅ | ✅ | 对等 |
| 找回密码 | ✅ `/forgot-password` | ❌ | **真缺口** |
| 扫码登录 / SSO / Passkey | ✅ `/quick-auth`、`/sso/callback`、`/passkey` | ❌ | 缺 |
| 团队成员 / 协作者 | ✅ `/team-members`、`/collaborators` | ❌ | 缺（多用户是单人模型） |
| 细粒度管理员权限 | ✅ `/advanced-permission`、`/moderators/my-permissions` | ⚠️ 只有 admin 单角色 | **真缺口（RBAC）** |
| 登录日志 / 审计日志 | ✅ `/admin/login-logs`、`/admin/audit-logs` | ❌ | 缺（合规向） |
| 用户封禁/风控 | ✅ `/admin/moderator-risk`、`/admin/security-assist` | ⚠️ 仅启用/禁用 | 缺 |
| 公告 / 更新日志 | ✅ | ✅ 公告（无更新日志） | 基本对等 |
| 短链 / 图床 / 站点广告 / 赞助 | ✅ 一批 | ❌ | 不做 |
| 节点管理 / 监控 / 错误中心 | ✅ `/admin/nodes`、`/admin/monitor`、`/admin/errors` | ❌ | 进阶运维，缺 |
| 安装向导 | ✅ `/install` | ⚠️ 有 `deploy/README.md` | 够用 |

---

## 六、我们比 zk 强的地方（别只盯着差距）

1. **凭据加密**：AppSecret AES-GCM 落库，接口只回显 `a1b2****9z8y`。同类平台多是明文存库。
2. **双通道可切**：WebSocket 模式让内网/无域名也能跑通真机联调，Webhook 模式适合有公网域名的部署。
3. **48 事件全量订阅**：`GROUP_JOIN_REQUEST`、`GROUP_MEMBER_ADD/REMOVE`、`GROUP_MESSAGE_CREATE`、`INTERACTION_CREATE` 这些 2026 新事件都可勾选，且标注了哪些需要申请权限、订阅错会断连。
4. **规则在线测试**：输入一句话就能看到「过滤前/过滤后 + 逐条规则判定 trace」，不用猜为什么没命中。
5. **在线函数沙箱**：用户在网页里写 `handle(ctx)` 直接跑，`-I` 隔离 + 硬超时 + 输出截断。
6. **官方错误码翻译**：30+ 个 QQ 错误码翻成人话（如 `40034105 → 用户或群管关闭了主动消息接收，不是代码问题`），排查成本低很多。
7. **事件幂等**：`(bot_id, event_id)` 唯一约束，QQ 重试推送不会重复回复。
8. **官方文档研读笔记**：`docs/QQ_OPENAPI_NOTES.md` 记了 6 处会导致线上失败的硬规则（域名、token 端点、Ed25519 seed 填充、回调端口限制等）。

---

## 七、实施进度

### P0 —— 全部完成 ✅

| # | 功能 | 状态 | 落地位置 |
|---|---|---|---|
| 1 | 欢迎语 | ✅ | `ops_welcome` + `dispatcher.match_welcome`，支持 text/markdown/card、多触发事件、场景与群白名单、延迟 |
| 2 | 消息尾巴 | ✅ | `message_tails` + `dispatcher.apply_tail`，append/prepend、只影响 text/markdown |
| 3 | 发送日志 | ✅ | `send_logs` 表 + `/ops/send-logs`，记录类型/内容/被动或主动/msg_seq/成功失败/错误码/耗时/QQ 消息 ID |
| 4 | 全局敏感词 | ✅ | `global_filters` + `admin/global-filters`，在机器人自有规则**之前**执行，block/replace |
| 5 | 找回密码 | ✅ | `password_resets`（只存 sha256，30 分钟 TTL）+ 可选 SMTP + 管理员兜底重置 |
| 6 | 插件评分 + 反馈 | ✅ | 评分一人一条、装机才能评；反馈 open→resolved，作者可回复 |

### P1 —— 全部完成 ✅

| # | 功能 | 状态 | 说明 |
|---|---|---|---|
| 7 | 键盘 / Markdown / 卡片**预设库** | ✅ | `message_presets`，6 套内置模板 + 自定义，payload 结构校验，前端可预览按钮/卡片 |
| 8 | 群管理 UI | ✅ | 10 个群管接口 + BotDetail「群管理」tab（成员/禁言/黑名单/入群审批/群信息） |
| 9 | 批量机器人操作 | ✅ | 批量导入（逐条校验、失败不中断）、批量校验、批量换密钥、批量/单机 IP 白名单 |
| 10 | 定时消息 | ✅ | `scheduled_messages` + 30 秒扫描调度器 + 标准库实现的 5 段 cron + interval/daily/cron 三种模式 |
| 11 | RBAC 细粒度管理员权限 | ✅ | `admin_permissions`；admin 角色 + 无记录 = 超级管理员，配记录后降为受限运营；9 个 scope，写操作逐个校验 |
| 12 | 插件控制台（实时日志） | ✅ | 按 install 的环形缓冲（500 条）+ SSE 实时推送 + 手动触发/重启/清空；stdout 走协议、stderr 当日志 |
| 13 | 交互式会话界面 | ✅ | `/chat` 三栏：会话列表 / 线程（收 send_logs + bot_events 合并）/ 发送面板（被动或主动） |

### P2 —— 全部完成 ✅

| # | 功能 | 状态 | 落地位置 |
|---|---|---|---|
| 14 | 机器人资料历史 | ✅ | `bot_profile_history`，绑定/校验时快照，**资料真变了才写**（改备注不产生噪音） |
| 15 | 收发排行榜 | ✅ | `/admin/rankings?metric=send\|receive\|bots`，前端带条形对比 |
| 16 | 登录日志 | ✅ | `login_logs`，成功与失败都记，失败带原因（用户不存在 / 密码错误 / 账号已封禁） |
| 17 | 审计日志 | ✅ | 复用 `global_logs`，记权限变更、插件审核、密钥审核、封禁、订单确认、调账 |
| 18 | 更新日志 | ✅ | 管理端增删 + 公开接口 `/insights/updates` 供用户查看 |
| 19 | API Key 审核 | ✅ | `openapi_review_required` 开关，开启后新密钥 pending，批准前调用 403 |
| 20 | API 调试 | ✅ | `/admin/api-debug` 代任意机器人发一条，直接拿 QQ 错误码；前端附常见错误码对照 |
| 21 | 用户风控 / 封禁 | ✅ | `ban_reason/banned_at/banned_by/ban_until`；**登录时校验**（原先只查密码，封禁形同虚设） |
| 22 | 代理等级与卡密 | ✅ | `agent_levels` + `agent_cards`；升级走订单，等级折扣自动作用于后续下单 |
| 23 | 插件付费 / 分成 / 开发者钱包 | ✅ | 付费插件走订单；交付时按 `plugin_author_share`（默认 70%）给作者入账 `commission` 流水 |
| 24 | 试用机器人 / 配额包 | ✅ | `quota_packages`；配额包交付给机器人加额度，试用给 `is_trial` + 到期时间 |
| 25 | 在线支付（可插拔） | ✅ | `PaymentProvider` 抽象 + `ManualProvider`（人工确认）；接微信/支付宝只需新增一个 Provider 类 |

### 资金体系一句话说明

```
下单（Order, pending）
  → 发起支付（Provider.pay 返回指引）
  → 确认到账（管理员点确认 / 渠道回调）
  → 先扣买家余额 → 再交付权益 → Order 变 fulfilled
```

**余额唯一真相是 `users.balance`**，`ledger` 只记不可变流水（含 `balance_after` 用于对账）。
所有加减钱都走 `core/wallet.py`，保证「改余额」与「写流水」原子成对。

### 明确不做

- 短链、本地图床、站点广告、赞助列表、节点管理、监控大屏

---

## 八、一句话总结

zk 赢在**广度**（190 页 vs 17 页，尤其商业化与运营模块成体系）；
我们赢在**接入层的正确性与纵深**（双通道、全事件、规则可测、错误码可读、凭据加密）。

真正该追的是 P0 那 6 项——都是「用户第一次上手就会撞上」的功能。
P2 的商业化不建议现在动，它需要先定支付渠道与分成模型，比写代码更花时间。
