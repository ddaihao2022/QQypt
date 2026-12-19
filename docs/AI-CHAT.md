# 内置 AI 对话

平台自带的对话能力：**不装插件、不需要用户自己有 API Key、按 token 卖额度**。

替代 `plugins/yifayun-ai-chat` —— 那个插件要求用户自己去申请 Key，平台收不到一分钱；
这套是平台自己出模型、自己定价，用户在站内买额度直接用。

## 一、上线三步

```bash
# 1. 在 backend/.env 里配上游（当前用易发云，1:1 充值，$1 额度 = ¥1）
AI_UPSTREAM_BASE_URL=https://ai.38yun.cn/v1
AI_UPSTREAM_API_KEY=sk-你的key
AI_UPSTREAM_MODEL=deepseek-v4-pro
AI_TIMEOUT_SECONDS=60

# 2. 建表 + 写默认模型和额度包
cd backend
python tools/seed_ai.py                          # 先看计划
python tools/seed_ai.py --apply                  # 建表 + 写种子
python tools/seed_ai.py --apply --update         # 已有记录也覆盖（改 Key / 改价用）

# 3. 看一眼当前状态
python tools/inspect_ai.py

# 4. 重启后端，前端 build 一次
```

> `deepseek-flash` 是**推理模型**，`reasoning_tokens` 也算在输出预算里。
> `max_tokens` 给到 64 这种小值时，推理会把预算吃光、正文返回空字符串。
> 种子脚本默认写 1500；网关在检测到 `finish_reason=length` 时会明确提示调大，而不是只说「上游返回空内容」。

然后：机器人详情 → **AI 对话** → 打开开关 → 试跑 → 保存。

没额度时机器人会回「额度已用完」，不会扣钱也不会静默失败。

## 二、数据模型

| 表 | 作用 | 关键点 |
|---|---|---|
| `ai_models` | 平台预置的模型 | `api_key` 是密文，接口从不回显 |
| `ai_credit_packs` | 可售额度包 | 不设过期，买断制 |
| `ai_credit_accounts` | 账号额度余额 | **余额是唯一真相** |
| `ai_credit_logs` | 额度流水 | 只追加，`delta` 正入负出 |
| `ai_usage_logs` | 每次调用明细 | 30 天保留，和 `bot_events` 同口径 |
| `bot_ai_configs` | 机器人级配置 | 一机器人一行，默认 `enabled=false` |

`ai_credit_accounts.balance` 和 `ai_usage_logs` 是两个视角：前者是钱包，后者是账单。
对账时 `sum(ai_credit_logs.delta) == balance`，对不上就是有地方绕过了 `ai_credits`。

## 三、计费口径

**折合 token**，不是原始 token：

```
消耗 = tokens_in + tokens_out × output_weight     # 默认 weight = 3
```

输出按 3 倍算，是因为上游的 completion 本身就比 prompt 贵 2–4 倍。
这个系数在 `ai_models.output_weight` 里，调价不用改代码。

三条硬规则：

1. **只扣成功调用**。上游超时、报错、被限流都不扣；拿了回复才扣。
2. **先出结果后扣费**。余额预检只是省一次白跑，真正的守卫是
   `UPDATE ... WHERE balance >= n RETURNING` 这一条原子语句。
3. **和消息套餐完全分开**。AI 额度用完只影响 AI 回复，快捷回复、插件、自定义 API 照常工作。

### 实测：模型选择

易发云站上只有 4 个模型，**全部是推理模型**。`enable_thinking=false` 和
`reasoning_effort=none` 实测都被忽略（reasoning 仍在 50–150），「关掉思考」这条路走不通。
能做的是选生成最快的那个：

| 模型 | 实测延迟 | reasoning / 输出 | 判断 |
|---|---|---|---|
| **`deepseek-v4.1-flash`** | 9.4 s | 121 / 180 | **当前在用** |
| `deepseek-flash` | 8.4 s | 104 / 104 | 快 1 秒，可作备选 |
| `deepseek-v4.1-flash` + 关思考 | 6.5 s → 17.4 s | 95–152 | 不稳定，别用 |
| `deepseek-v4-pro` | 2.8 s（两次 2820 / 2778） | 74–94 / 103 | 最快，但单价更高 |

选 `deepseek-v4.1-flash` 的理由：10 月 17 日更新的版本，推理、编程、工具调用都比 `flash` 稳，
9.4 秒在群聊场景是「@ 完等一下」的体感，不是卡死。

`deepseek-v4-pro` 生成最快且不抖，但单价高于 flash 系，50% 毛利下要卖更贵，划不来。
真要提速，切 `deepseek-flash` 省 1 秒即可：

```bash
# 改 .env 的 AI_UPSTREAM_MODEL，然后
python tools/seed_ai.py --apply --update
python tools/inspect_ai.py --keep deepseek-flash
```

### 实测：成本与定价

```
输入 93 token  × $1/1M  = $0.000093
输出 87 token  × $4/1M  = $0.000348      ← 含 reasoning_tokens
合计                     $0.000441 ≈ ¥0.000441   （1:1 充值）
折合 token = 93 + 87×3 = 354
成本 = ¥0.000441 / 354 × 1,000,000 ≈ ¥1.25 / 百万折合 token（off_peak）
```

易发云是**动态计费**：工作日 09:00–12:00、14:00–18:00（Asia/Shanghai）为 peak，
输入 $2 / 输出 $8，成本翻倍。按一周约 21% 处于 peak，加权成本 ≈ **¥1.5 / 百万**。
定价时再留约 30% 的波动与重试冗余，**按 ¥2.0 / 百万当成本线**。

按 50% 毛利倒推售价 = ¥4 / 百万：

| 包 | token | 价格 | 折合每百万 | 毛利 | 够聊¹ |
|---|---|---|---|---|---|
| 体验包 | 50 万 | ¥1.9 | ¥3.80 | 47% | 约 320 次 |
| 标准包 ★ | 300 万 | ¥11.9 | ¥3.97 | 50% | 约 1900 次 |
| 进阶包 | 1000 万 | ¥39 | ¥3.90 | 49% | 约 6300 次 |
| 大户包 | 3000 万 | ¥109 | ¥3.63 | 45% | 约 19000 次 |

¹ 按一次客服问答约 1580 折合 token 估（400 字知识库 + 6 轮历史）。

> v4-pro 的单价本站未公开，上表按 `deepseek-flash` 的 $1/$4 计算。
> 去易发云后台核对一下 v4-pro 的实际单价：如果比 $1/$4 贵，按同比例上调这四档价格，
> 保持 50% 毛利；如果便宜，就别急着降价，先把这 30% 冗余留住应对 peak 时段。

## 四、分发位置

```
敏感词过滤 → 快捷回复 → 自定义 API → 入站转发 → 【内置 AI】 → 插件 → 在线函数 → 发送
```

**放在插件之前**是刻意的：内置能力是用户在机器人详情里显式打开的，
开了就应该优先；插件是被动安装的，排后面当补充。

副作用：用户既开了内置 AI 又装了聊天插件，会重复消耗额度（插件也调一次）。前端保存时已提示卸载。

## 五、API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/bots/{id}/ai` | 读配置（带当前余额） |
| PUT | `/api/v1/bots/{id}/ai` | 保存配置 |
| POST | `/api/v1/bots/{id}/ai/test` | 试跑，**不扣额度**，每分钟 5 次 |
| GET | `/api/v1/ai/account` | 余额 + 本月用量 |
| GET | `/api/v1/ai/models` | 可选模型（不含密钥） |
| GET | `/api/v1/ai/packs` | 额度包目录（含每百万单价） |
| POST | `/api/v1/ai/packs/{id}/buy` | 用钱包余额购买 |
| GET | `/api/v1/ai/logs` | 调用明细 |

购买走**钱包余额直扣**，不接支付通道：已经到账的钱再花一次，比新开一条支付链路简单得多，
也避开了「下单 → 扫码 → 回调」中间所有可能出错的环节。

## 六、日常运维

**加一个模型**

```sql
INSERT INTO ai_models (code, name, vendor, base_url, upstream_model, api_key, output_weight, max_tokens, timeout_seconds, enabled, sort_order)
VALUES ('gpt-4o-mini', 'GPT-4o mini', 'openai', 'https://api.openai.com/v1', 'gpt-4o-mini', 'enc:v1:...', 3, 800, 25, true, 20);
```

`api_key` 要用平台主密钥加密后再存（`from app.core.crypto import encrypt_secret`），
别直接写明文 —— 虽然接口不回显，但库被拖走就全暴露了。

**改价**

直接改 `ai_credit_packs.price`，前端立刻生效。已买的额度不受影响。

**给某个用户补额度**

```sql
-- 推荐走代码，会同时写流水
python -c "
import asyncio
from app.db.base import AsyncSessionLocal
from app.services import ai_credits

async def main():
    async with AsyncSessionLocal() as db:
        await ai_credits.grant(db, 用户ID, 1000000, kind='adjust', description='客服补偿')
        await db.commit()

asyncio.run(main())
"
```

直接 `UPDATE ai_credit_accounts` 能改余额，但不会写流水，对账时会对不上。

**看谁在烧钱**

```sql
SELECT bot_id, SUM(cost_tokens) AS cost, COUNT(*) AS calls
FROM ai_usage_logs
WHERE created_at >= now() - interval '7 days'
GROUP BY bot_id ORDER BY cost DESC LIMIT 10;
```

## 七、已知边界

1. **上下文只在进程内**（30 分钟 TTL，最多 5000 个会话）。重启后端对话历史就没了，多副本部署时同一用户可能落到不同实例。真要持久化得上 Redis，现阶段不值得为它加一个依赖。
2. **仍然在推理**：易发云 4 个模型全是推理模型，`enable_thinking=false` / `reasoning_effort=none` 实测都被忽略。当前用 `deepseek-v4.1-flash`（实测 9.4 秒），reasoning token 照样按输出价计费。要真正关掉思考，得换有非推理模型的供应商。
3. **推理 token 不可见但计费**：一次 165 token 的输出里可能有 88 个是 reasoning，用户看到的是 70 多字的回答，账单按 165 算。这是行业常态，但要在「怎么算钱」里讲清楚，否则用户会觉得被多扣。
4. **试跑不扣额度**，靠每分钟 5 次限流防刷；有人写脚本刷试跑，平台会替他承担上游成本。
5. **`ai_usage_logs.user_id` 没有外键**（高频写，外键检查开销大），删用户时日志不会级联删，由 `retention.py` 按 30 天清。
6. **只支持 OpenAI 兼容协议**。不走 `/chat/completions` 的模型（比如某些只给 `/v1/messages` 的）要加适配层。
7. **一次只调一个模型**，没有故障转移。主模型挂了就走 `error_text` 兜底话术。

## 八、测试

```bash
cd backend
python tests/ai_chat_test.py        # 44 项：额度账户、上下文、限流、分发分支、买包
python tests/ai_chat_mock_test.py   # 30 项：起本地假上游，验证真实 HTTP 链路与计费
python tests/ai_chat_live_test.py   # 13 项：打真实上游，会花掉几百 token（约 ¥0.001）
```

- **mock** 会起一个 `127.0.0.1:18766` 的假 OpenAI 服务，不联网、不需要 Key，
  验证鉴权头、请求体结构、usage 解析、扣费金额、上下文累积与裁剪、余额耗尽停服、连不上不扣费。
- **live** 只有配好 Key 才会跑，没配就打印跳过。它会在真实响应上核对
  `cost_tokens == in + out × 3`、余额扣减、上下文记忆，并把**本次真实成本**打出来——
  改上游或改价之后跑一遍，定价才不会拍脑袋。

三个测试都会在跑完后删掉自己造的用户、机器人和模型。

## 九、和插件版的关系

| | 插件 `yifayun-ai-chat` | 内置 AI 对话 |
|---|---|---|
| 用户要做什么 | 自己申请 Key、填进去 | 打开开关、买额度 |
| 平台赚什么 | 插件售价（如有） | token 差价 |
| 多轮上下文 | 有 | 有 |
| 知识库 | 插件内置站点知识 | 配置页直接填 |
| 上游失败处理 | 多通道兜底 | 走 `error_text` |
| 适合谁 | 想用自己的 Key 省钱的用户 | 绝大多数用户 |

两者可以共存：内置开了就优先，插件留在市场里给进阶用户。
新用户引导默认走内置，别让他们先去折腾 Key。

## 十、知识库增强（2026-12-19）

内置对话的知识库已从「向量有结果就直接用、无结果才退回关键词」升级为：

- **混合检索**：向量路与关键词路各自召回，RRF（k=60）融合；自动生成的 FAQ 作为额外关键词路。
  配置 `ai_models.kind='rerank'` 的交叉编码器后对 RRF 候选池精排，失败/未配置时平滑保留 RRF 顺序；
- **摄取增强**：xlsx/docx/csv 输出保留表头与列对齐的 Markdown 表格、表格感知切块（重复表头）；
  LLM 按块自动生成 FAQ，成功失败都记进度，支持增量；同名同内容上传幂等，内容变化只重建该文件；
- **质量可观测**：调用日志记录 `kb_mode/kb_hit/kb_chunks/kb_citations/rerank_used/retrieval_ms`；
  机主可在质量报表里标「正确/错误」，报表给出检索命中率、人工标注准确率与单次成功问答折合 token；
- **产品化**：知识库文件支持逐文件启停（停用立即不参与全量/关键词/向量/FAQ，重新启用不用重建）；
  答案在句末用 `[S1]` 并在文末附「参考资料：[S1] 文件（第 N 段）」；服务端把来源快照写入调用日志；
- **参考资料输出开关**：每个机器人独立配置 `citation_enabled`（默认开启）。在 BotAI 页「知识库」区可开关；
  关闭后答案不再带 `[S#]` 标注和「参考资料」脚注，知识库检索与命中统计照常；
- **规模化**：继续用 JSON 向量 + 内存余弦；启用分块达到 20,000 预警、30,000 必须迁 pgvector，
  不提前引入扩展复杂度。阈值在 `KB_PGVECTOR_WARN_CHUNKS / KB_PGVECTOR_MIGRATE_CHUNKS` 可配。

完整口径、接口、报表字段、rerank 配置示例与 pgvector 迁移 runbook 见
[docs/KNOWLEDGE-RAG.md](KNOWLEDGE-RAG.md)。新增回归：

```bash
cd backend
python tests/ai_hybrid_rag_test.py       # RRF/rerank/引用/撤回/增量/阈值/报表端点
python tests/ai_ingest_test.py           # 表格保留 + FAQ 自动生成
python tests/ai_quality_report_test.py   # 命中率/准确率/成本口径
```

新增/变更接口：`PATCH /bots/{id}/ai/knowledge/{file_id}`、`POST /bots/{id}/ai/knowledge/faq`、
`GET /bots/{id}/ai/knowledge/faqs`、`GET /ai/reports/knowledge`、
`POST|DELETE /ai/logs/{log_id}/feedback`；试跑响应新增 `citations` 等知识元数据。
