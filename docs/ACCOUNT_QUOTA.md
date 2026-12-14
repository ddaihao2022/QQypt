# 账户级计费包（共享消息额度）

> 一句话：**同一个账户下的所有机器人共用一个消息额度池**，与「机器人专属额度包」并存，
> 但一次发送**只会扣一个池**，绝不重复扣费。

本轮改动由 `docs/ACCOUNT_QUOTA.md`（本文）定义契约，实现分三块：

| 范围 | 文件 |
|---|---|
| 后端核心 | `backend/app/models/billing.py`、`app/services/message_quota.py`、`app/api/v1/endpoints/billing.py`、`app/services/dispatcher.py`、`app/schemas/*` |
| 前端 | `frontend/src/views/billing/Store.vue`、`views/admin/Billing.vue`、`api/billing.js`（+ 一处额度展示） |
| 测试 | `backend/tests/account_quota_test.py` |

---

## 一、两个额度池

| 池 | 存放 | 归属 | 说明 |
|---|---|---|---|
| 机器人专属 | `bots.quota` / `bots.quota_used` | 单台机器人 | 已有能力。`quota=0` 表示**不限**（老口径，必须保留） |
| 账户共享 | 新表 `account_quotas` | 整个账户 | `balance` 剩余、`total_granted` 累计发放、`total_used` 累计消耗 |

账户池**不过期**（与 AI 额度包一致：预付额度过期是纯恶心人的设计）。`quota_packages.days`
继续只作展示字段，两种包都不按天回收（与现状一致）。

## 二、扣费顺序（本题的核心）

发送 N 条消息时，`services/message_quota.charge_send()` 一次性决策，**整笔只落在一个池上**：

1. `bots.quota == 0` → **不限**，两个池都不扣（保留老口径）；
2. 机器人池剩余 ≥ N → 扣机器人池（`quota_used += N`）；
3. 否则账户池 `balance` ≥ N → 扣账户池；
4. 否则拦截，事件写 `skipped`，原因同时给出两个池的余量：

```
机器人额度不足（已用 990/1000，余 10 条），账户共享额度也不足（剩 3 条）：
充值或购买额度包后自动恢复
```

为什么「专属优先」：专属包单价更低，先烧便宜的、把贵的灵活额度留作兜底，对用户最有利；
账户池只有在该机器人**自己的**池不够时才顶上，不存在跨机器人互相偷额度的问题。

为什么「整笔只扣一个池」：如果拆成「专属扣 3 条 + 账户扣 2 条」，用户对账时无法解释，
也违背「不要重复扣费」的诉求。额度不足时宁可整笔拒绝并写清两个余量。

**套餐月额度（`usage_months.sent` / `plan_service.consume_send`）保持原样**：它是订阅档位的计量，
与「购买的额度包」是两套东西。本轮不改它的口径，避免动到 `plan_test` 的既有语义。

## 三、数据模型

```python
# quota_packages 新增列（启动时 db/migrate.py 自动 ALTER TABLE 补上）
scope = Column(String(16), default="bot", nullable=False)   # "bot" | "account"

# 新表 account_quotas
class AccountQuota(Base):
    __tablename__ = "account_quotas"
    __table_args__ = (UniqueConstraint("user_id", name="uq_account_quota_user"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    balance = Column(BigInteger, default=0, nullable=False)        # 剩余条数
    total_granted = Column(BigInteger, default=0, nullable=False)
    total_used = Column(BigInteger, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
```

## 四、服务层 API（`app/services/message_quota.py`）

| 函数 | 语义 |
|---|---|
| `balance_of(session, user_id) -> int` | 账户池剩余；没账户就是 0，**不隐式建行** |
| `ensure_account(session, user_id)` | `ON CONFLICT DO NOTHING` 建账户行（并发安全） |
| `grant(session, user_id, messages, *, description="") -> int` | 入账，返回变动后余额；`messages<=0` 抛 `ValueError`（订单号写在 description 里，对账看 `orders`） |
| `try_consume_account(session, user_id, n) -> (bool, int)` | 原子扣账户池（`WHERE balance >= n`） |
| `charge_send(session, bot, n=1) -> (allowed, pool, reason)` | 上面的四级决策；`pool ∈ {"unlimited","bot","account"}`，被拦时 `pool=""` 且 `reason` 是人话 |
| `refund_send(session, bot, pool, n=1)` | 发送失败把额度还回原池（流式分支用） |
| `snapshot(session, user_id) -> dict` | `{balance, total_granted, total_used}` |

并发口径：两个池都用一条 `UPDATE ... WHERE 余量 >= n RETURNING ...` 完成，不做「先查后写」。
机器人池那条要走 ORM 的 `update(Bot)...`（默认 `synchronize_session` 会把内存里的 `bot.quota_used` 一起刷新），
否则分发链路后面的 `bot.quota_used` 读到的还是旧值。

## 五、HTTP 契约

| 方法 | 路径 | 变更 |
|---|---|---|
| GET | `/api/v1/billing/packages` | 每项新增 `scope`（`bot` / `account`） |
| POST | `/api/v1/admin/billing/packages` | 请求体新增可选 `scope`（默认 `bot`），校验 `^(bot|account)$` |
| PATCH | `/api/v1/admin/billing/packages/{id}` | 同上 |
| POST | `/api/v1/billing/orders` | `kind=quota_package` 且包 `scope=account` 时**不需要 `bot_id`**；`scope=bot` 仍必须给 |
| GET | `/api/v1/billing/quota` | **新增**：`{scope:"account", balance, total_granted, total_used}` |
| GET | `/api/v1/billing/wallet` | 新增 `account_quota: int`（账户池剩余，便于一次拿全） |
| GET | `/api/v1/bots/{id}/quota` | 新增 `account_quota`、`account_quota_remaining` |
| GET | `/api/v1/workbench` | `counts` 新增 `account_quota`、`account_quota_used` |
| POST | `/api/v1/admin/billing/adjust` | `scope` 允许 `account_quota`（单位=条）；`GET /adjust/target` 返回 `account_quota` |

管理员扣减超额时的语义：**整笔拒绝**（`400`，余额一分不动），不做「扣到 0 为止」的夹取。
理由有两个：同一个接口里 AI 额度分支就是拒绝（`try_consume` 不够就 400），共享额度是**花钱买的余额**，
与它同类；而 `bots.quota` 之所以要夹取，是因为那边 `0` 表示「不限」，夹到 0 会越扣越宽松——两回事。
管理员要清零就先看 `adjust/target` 的余量，填精确数字。

订单履约（`billing._fulfill` 的 `quota_package` 分支）：
快照里带 `scope`；`account` → `message_quota.grant()`，`bot` → 原有 `bot.quota += messages`。
订单 `note` 里写清「账户共享额度 +N（当前 M，有效期至 D）」，和现有交付文案一个风格。

## 五之二、额度周期与有效期：都跟着订阅走

用户口径一句话：**「额度充值日期以订阅日期为基准」**。两点落地：

### 1) 发送额度按订阅周期重置

`services/plans.current_period()` 定义周期：

| 用户状态 | 周期 | 用量键（`usage_months.month`，列宽 7） |
|---|---|---|
| 有有效订阅 | 以 `subscriptions.start_at` 为锚，月付 30 天 / 年付 365 天一段 | `S%y%m%d`，如 `S261213` |
| 没订阅（免费版） | 自然月（1 日 00:00 UTC） | `YYYY-MM` |

`usage_row / bump_received / consume_send / snapshot` 全部按当前周期键读写；
`PlanListOut` 新增 `period_kind`（`subscription` / `calendar`）、`period_start`、`period_end`、
`period_label`（`2026-12-13 ~ 2027-01-11`），`month` 变成周期键（**前端别当日期渲染**）。

### 2) 额度包有效期 = 订阅到期日

| 列 | 含义 |
|---|---|
| `bots.quota_expires_at` | 机器人专属额度的到期时间 |
| `account_quotas.expires_at` | 账户共享额度的到期时间 |

- 买包：`expires_at = 当前订阅 end_at`；没订阅才用 `now + 包天数`；已有更晚日期则保留更晚的；
- 开通/续费套餐：把账户池与**所有机器人**的到期日顺延到新 `end_at`（只往后延，`NULL`=不过期不动）；
- 扣费：过期池不参与扣费，**额度不删**；两池都不可用时 `error` 追加
  「…已于 YYYY-MM-DD 到期（N 条被冻结）…额度有效期跟随订阅，续费后自动顺延」；
- API：`GET /billing/quota` 增 `expires_at` / `expired`；`GET /bots/{id}/quota` 增
  `quota_expires_at` / `account_quota_expires_at`。

## 五之三、买了额度包就能继续发（越过套餐额度）

用户口径：「买了额度包就能继续发」。落地方式：

| 项 | 规则 |
|---|---|
| 判据 | 这单由**花钱买的额度**付 → 套餐闸只计量不拦；附赠额度不算 |
| 专属池 | 新列 `bots.quota_purchased` 记录「`quota` 里买来的部分」；附赠（`quota - quota_purchased`）先烧，烧完才算买来的 |
| 账户池 | 余额 > 0 即算付费额度（该池只会由购买/调账产生） |
| 放行时 | `plans.consume_send(..., enforce=False)`：`sent` 继续累加，可出现 `sent > allowance`；`PlanListOut.over = max(0, sent-allowance)` |
| 仍拦 | 两池都没有付费余量 + 套餐用尽 → `skipped`，原因“{套餐}本周期发送额度已用完（x/y）：购买额度包（商城）或升级套餐后自动恢复” |

`purchased_remaining(bot)` 是纯函数（不查库），分发链路用它判断「这单是不是付费额度在付」。

## 六、前端要求

1. `views/billing/Store.vue`
   - 「配额包」拆成 **账户共享额度包**（置顶，附「所有机器人通用 · 不重复扣费」标签，不需要选机器人）
     与 **机器人专属额度包**（沿用现有选机器人的交互）；
   - 顶部或两张分区标题旁边显示「当前账户共享额度剩余 N 条」（来自 `/billing/quota`）；
   - 买账户包时不发 `bot_id`；没选机器人也能下单，别弹「请先选择机器人」。
2. `views/admin/Billing.vue`
   - 配额包表格加「适用范围」列（`account` → 蓝色 `账户共享` 标签，`bot` → 默认 `机器人专属`）；
   - 新增/编辑弹窗加 `scope` 单选（默认机器人专属），并在旁边写明：
     **同一额度下，账户共享包建议比专属包贵 15%–20%**（灵活度溢价）。
3. 额度展示：工作台 `counts.account_quota` 或钱包页显示共享额度余额（两者都行，至少一处）。
4. 文案统一用「账户共享额度」；不要出现「全局额度」「公共额度」等别名。
5. 「额度日期以订阅为基准」的展示（2026-12-14 追加）：
   - `Plans.vue`：蓝色卡「本月发送」→「**本周期发送**」+ `period_label`；计费口径改成
     「额度按订阅周期重置（订阅日起每 30 天）；没订阅按自然月」；
   - `Store.vue`：账户额度条显示 `有效期至 X（跟随订阅）`，`expired` 时给「已到期 · 续费后自动恢复」；
     额度包卡片写「有效期跟随订阅到期日（无订阅时 N 天）」；
   - `BotDetail.vue`：配额区显示 `quota_expires_at` / 账户池到期日；
   - `period_kind` 缺省按 `calendar`，`period_label` 为空就不显示（过渡期不白屏）。

## 七、验收（`backend/tests/account_quota_test.py` + `quota_period_test.py`）

必须覆盖：

1. 管理员建两个包（同额度、`scope=account` 比 `scope=bot` 贵），`GET /billing/packages` 带回 `scope`；
2. `scope=account` 下单**不传 `bot_id`** 也能成功，`scope=bot` 不传则 400；
3. 管理员确认到账 → 账户池余额 +N（`GET /billing/quota`），**机器人 `quota` 不变**；
4. 账户池能被账户下**任意两台**机器人消费（各推一条命中回复的消息，`balance` 连减）；
5. **不重复扣费**：某台机器人同时有专属额度与账户额度时，一次发送只让一个池减少
   （专属池有余额 → 专属 -1、账户不动）；
6. 专属池耗尽后自动落到账户池（专属不动、账户 -1），事件不被额度拦截；
7. 两个池都不足 → 事件 `skipped`，`error` 同时含两个池的余量与「额度包」字样；
8. 重复确认同一订单不会二次加额度（幂等）；
9. 代理折扣对账户包生效（8 折 → 24 元那种断言形式）；
10. 管理员 `adjust` 的 `scope=account_quota`：正数加；负数超过余额 → **400 且余额不变**；越权 403、用户不存在 404。
11. （周期与有效期，见 §五之二）无订阅 `period_kind=calendar`；订阅后 `period_kind=subscription`、
    `month` 形如 `S%y%m%d`、`period_label` 含两端日期；
12. 买账户包 → `expires_at == 订阅 end_at`（无订阅 ≈ 今天 + 包天数），专属包 → `quota_expires_at` 同理；
13. 把池改成已过期 → `charge_send` 被拒且原因含「到期」「顺延」，`balance` 不变；
14. 再开通/续费 → 账户池与专属池 `expires_at` 顺延到新 `end_at`，扣费恢复；
15. 重复买包不会把有效期提前。

### 本机跑测试的两个真实约束（别当成实现 bug）

1. **端到端观测不到净扣费**：`dispatcher` 是「先扣额度 → 再发送」，发不出去的条数会
   `refund_send` 退回原池（老口径「只算真正发出去的」）。本机机器人凭据是假的，
   `deliver()` 必抛 `QQApiError` → 额度被退回。所以第 4/5/6 条要拆两层验：
   端到端只断言「没被额度拦」；扣哪个池用**进程内直调** `message_quota.charge_send`
   （dispatcher 调的是同一个函数）+ HTTP 交叉验证池子数值。
2. **拿不到 `processed`**：没有真 QQ 凭据时事件最终是 `failed`。第 6 条断言写成
   「`status ∈ {processed, failed}` 且 `error` 里不含「额度」」= 没被额度拦。

跑法（后端在 8000、PG 在 5432）：

```
cd backend && python tests/account_quota_test.py
```

回归：`billing_test.py` / `quota_test.py` / `plan_test.py` / `workbench_test.py` 必须全绿。
