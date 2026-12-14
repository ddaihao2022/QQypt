# 商城直付 + 代理分发体系（契约）

> 本轮三件事：**额度包一律不过期**、**商城支持微信/支付宝/余额直接支付**、**代理等级 + 分发体系**。
> 本文是前后端与测试的共同口径，字段名以此为准。

---

## 一、额度包没有有效期

上一轮给额度包挂过「有效期 = 订阅到期日」，用户明确否掉：**额度包就是不过期**。

- `bots.quota_expires_at`、`account_quotas.expires_at` 两列**保留但不再写入、不再判定**（不删列，避免破坏性迁移）；
- 购买/调账都不再写有效期；`charge_send` 不再看有效期；续费也不再「顺延」；
- `GET /billing/quota` 继续返回 `expires_at: null` 与 `expired: false`（前端老代码不用改也安全）；
- 页面上额度包统一写「**长期有效 / 不过期**」，不要再出现「有效期至 X（跟随订阅）」。

月度发送额度按订阅周期重置（上一轮的口径）**不变**——那是订阅额度，不是额度包。

---

## 二、商城直接支付

用户原话：「商城界面可以直接支付（微信/支付宝/余额）」。

### 新端点

```
POST /api/v1/billing/checkout
{
  "kind": "quota_package" | "agent_upgrade",
  "target_id": 12,
  "bot_id": 3,            // 仅 scope=bot 的配额包需要
  "channel": "alipay" | "wxpay" | "qqpay" | "balance",
  "quantity": 1           // 预留，本轮固定 1
}
```

返回（`mode` 决定前端怎么呈现）：

```jsonc
// 余额支付：当场完成
{"ok": true, "mode": "balance", "status": "fulfilled", "order_id": 9,
 "order_no": "...", "amount": 36.0, "message": "已用余额支付 36.00 元，额度已到账"}

// 扫码支付
{"ok": true, "mode": "qrcode", "order_id": 9, "order_no": "...", "amount": 36.0,
 "channel": "alipay", "qr_text": "https://...或 weixin://...", "pay_url": null,
 "message": "请用支付宝扫码，付款后自动到账"}

// 网关只给了跳转
{"ok": true, "mode": "jump", "pay_url": "https://...", ...}

// 通道不可用：订单已建，等人工确认
{"ok": true, "mode": "manual", "message": "支付通道暂时不可用，订单已创建，请联系客服确认到账"}
```

规则：

- 价格一律后端算（代理折扣自动生效），前端传的金额无效；
- `balance` 余额不足 → `402`（沿用现有 `http_402`，`detail` 里带差额），**不创建半成品订单**；
- 扫码/跳转的订单和以前一样是 `pending`，网关回调后自动 `fulfilled`；
- 前端扫码后轮询 `GET /billing/orders/{id}`（2 秒一次、最多 60 秒），见到 `fulfilled` 就提示成功并刷新额度。

### 前端（Store.vue）

- 「购买」按钮 → 弹窗三选一：**支付宝 / 微信支付 / 余额支付**（余额旁显示当前余额与差额，不足则禁用并提示「先去充值」）；
- 余额支付成功 → 直接 toast + 关闭弹窗 + 刷新账户共享额度；
- 扫码 → 显示二维码（复用 `qrcode` 包，Wallet.vue 已有写法）+ 「付款后自动到账」+ 轮询；
- `manual` 模式 → 显示「订单已创建，等待客服确认」并给「去钱包看订单」；
- 代理等级卡片同样走这个弹窗（`kind=agent_upgrade`）。

---

## 三、代理等级与分发体系

### 数据

| 对象 | 说明 |
|---|---|
| `agent_levels` | 已有：`name / discount / price / commission_rate / priority / enabled` |
| `users.agent_id` | 已有：上级代理（注册时用邀请码绑定） |
| `users.agent_level_id` | 已有：代理自己的等级 |
| `users.invite_code` | **新增**：注册邀请码（唯一、8 位大写字母数字）；`GET /agent/me` **不会**自动生成（可能返回 `null`），代理中心页首次进入时前端调 `POST /agent/invite-code` 生成 |
| `agent_commissions` | **新增**：`order_id / agent_id / buyer_id / level_id / rate / amount / created_at` |

### 分成规则

- 触发点：订单**交付成功**时（`_fulfill_paid` 之后，只在首次履约执行）；
- 参与分成的商品：`plan`（套餐）、`quota_package`（额度包）、`ai_pack`（AI 额度包）——**平台自营商品**；
  充值 / 插件（作者已有分成）/ 试用 / 代理升级自身 不参与；
- 比例：下单用户 `agent_id` 指向的代理，其 `agent_level_id` 对应等级的 `commission_rate`；
- 金额：`round(final_amount * rate, 2)`，进代理**钱包余额**（`ledger.kind="commission"`，可直接提现/消费），
  同时写一条 `agent_commissions`，`orders.note` 追加「代理分成 X 元」以免客服对不上账。

### **折扣只给代理本人（拿货价），不传导给下级**（2026-12-14 定稿）

| 谁下单 | 实付 | 代理收益 |
|---|---|---|
| 代理本人 | `原价 × 自己等级折扣`（9.5 / 9 / 8.5 折） | 差价（自己就是买家） |
| 下级用户 | **原价**（`discount = 1.0`） | `final_amount × 等级 commission_rate` |

两条腿合计才是代理收入。如果下级也打折、代理还拿分成，等于双重让利，毛利撑不住。
要改成「下级享折扣」只需在 `_discount_of()` 里查不到自己等级时回落到 `user.agent_id` 的等级——
那属于定价策略变更，不是缺陷。**前端只需展示后端返回的 `final_amount`，不需要为这条改代码。**

### 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/agent/me` | 代理中心：等级、折扣、分成比例、邀请码、邀请链接、邀请人数、成交额、累计佣金、最近 10 条分成 |
| GET | `/api/v1/agent/commissions?skip&limit` | 分成流水（分页） |
| POST | `/api/v1/agent/invite-code` | 懒生成/重置自己的邀请码（返回 `invite_code`） |
| GET | `/api/v1/admin/agents` | 管理端：代理列表 + 每人邀请数/成交额/佣金 |
| POST | `/api/v1/auth/register` | 请求体新增可选 `invite_code`；命中则绑定 `agent_id`（无效码忽略，不报错） |
| GET | `/api/v1/auth/me` | 新增 `invite_code`、`agent_id`、`agent_level_id`、`is_agent` |

### `/agent/me` 返回

```jsonc
{
  "is_agent": true,
  "level": {"id": 2, "name": "银牌代理", "discount": 0.9, "commission_rate": 0.2},
  "invite_code": "AB12CD34",
  "invite_url": "https://qqbot.sparkmaker.online/register?invite=AB12CD34",
  "invitees": 12,
  "orders": 30,                 // 被邀请用户的付费订单数
  "sales_total": 880.0,         // 被邀请用户实付合计
  "commission_total": 176.0,    // 我的累计佣金
  "balance": 176.0,             // 钱包余额（可提现/消费）
  "recent": [{"order_no": "...", "amount": 1.2, "rate": 0.2, "buyer": "abc", "created_at": "..."}]
}
```

非代理返回 `is_agent=false`，其余字段给 0/null，前端显示「升级成为代理」入口（复用商城 `agent_upgrade`）。

### 等级种子（`tools/seed_agent_levels.py`，幂等）

| 等级 | 折扣 | 升级价 | 分成 |
|---|---|---|---|
| 铜牌代理 | 9.5 折 | ¥99 | 12% |
| 银牌代理 | 9 折 | ¥299 | 20% |
| 金牌代理 | 8.5 折 | ¥699 | 30% |

### 前端

1. **代理中心**（新页 `views/agent/Agent.vue`，路由 `/agent`，侧栏「账户 → 代理中心」）：
   等级卡（折扣/分成/升级按钮）、邀请码 + 一键复制 + 邀请链接、四个数字（邀请人数/成交订单/成交额/累计佣金）、
   分成流水表、空态引导去商城升级。
2. **注册页**（`views/Login.vue` 注册表单）：读 `?invite=CODE` 自动填入并提交给后端；顶部小字「邀请码（选填）」。
3. **管理端**（`views/admin/Agents.vue`）：在现有等级管理之外加「代理列表」表格（用户名/等级/邀请数/成交额/佣金）。

---

## 四、验收

- 后端：`tests/agent_test.py`（新）覆盖 种子幂等 / 邀请绑定 / 分成比例与金额 / 幂等（重复确认不重复分）/ 非平台商品不分 / 代理中心字段 / 管理端列表；
- `tests/checkout_test.py`（新）覆盖 余额支付当场履约 / 余额不足 402 且不建单 / 扫码模式返回 qr_text（通道不可用时 manual）/ 代理折扣生效 / 额度包不过期（`expires_at` 恒为 null）/ 重复回调幂等；
- 回归：`account_quota / quota_period / pack_bypass / billing / plan / quota / workbench / smoke`。
