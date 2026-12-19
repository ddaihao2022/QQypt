# 知识库 RAG：混合检索、可核对来源、质量报表与规模化阈值

这份文档说明内置 AI 对话的知识库增强：从「向量有结果就直接用，没有才退回关键词」升级为
**向量 + 关键词 RRF 融合 + 可选 rerank 重排**，并把摄取、来源治理、质量度量和
pgvector 的迁移时机定成可执行的口径。

相关代码：

| 路径 | 职责 |
|---|---|
| `backend/app/services/knowledge_rag.py` | 切块、表格感知分块、关键词召回、RRF、rerank 调用、全量注入、来源脚注 |
| `backend/app/services/knowledge_embedding.py` | 向量化与余弦召回（只查启用文件） |
| `backend/app/services/knowledge_rerank.py` | 交叉编码器 rerank 适配与失败降级 |
| `backend/app/services/knowledge_extract.py` | xlsx/docx/csv 按 Markdown 管道表格保留结构 |
| `backend/app/services/knowledge_faq.py` | LLM 自动生成 FAQ、增量进度、FAQ 召回 |
| `backend/app/services/knowledge_index.py` | 向量/标签/FAQ 索引进度与重置 |
| `backend/app/services/knowledge_scale.py` | 20,000 / 30,000 分块阈值评估（不提前切 pgvector） |
| `backend/app/services/knowledge_analytics.py` | 命中率、准确率标注、单 token 成本聚合与报表 |
| `backend/app/services/ai_gateway.py` | 提示词拼装、引用后处理、问答/流式/试跑与调用日志 |
| `backend/alembic/versions/0003_knowledge_rag_ops.py` | 可重入迁移：启停、FAQ、引用日志、人工标注 |
| `frontend/src/views/ai/AIKnowledgeReport.vue` | 质量报表 UI（近期问答可标正确/错误） |

---

## 一、检索链路

### 1. 按体量自动选全量还是检索

只统计 **启用的文件**（`ai_knowledge_files.enabled = TRUE`）：

```
启用文件总字数 ≤ 8,000            → 全量注入（每个文件一个 [S#] 来源）
启用文件总字数 > 8,000            → 混合检索（见下）
混合检索零命中，且启用总字数 ≤ 30,000 → 退回全量，避免「明明传了资料却说没查到」
其余零命中                          → 本次不带知识库，日志 kb_mode=miss，不编造来源
知识库开关关闭 / 没有启用文件        → 不拼任何资料，日志 kb_mode=off
```

关闭文件是软撤回：不会重新切块、不会清向量；全量注入、关键词、向量、FAQ 四条路都过滤它。

### 2. 每个通道都召回，不再「向量有结果就一锤定音」

对启用文件的分块：

1. **向量路**：查询向量与所有启用分块的余弦相似度，阈值 0.35，取前 20 条；
   查询向量只算一次。没有 embedding 模型或接口失败时，该路为空，其余照跑。
2. **关键词路**：中文 2-gram + 英文单词、TF-IDF 简化打分（带确定性同义词扩展），
   过滤原始分低于 1.6 的噪音，取前 20 条。**即使向量有结果也会跑这一路。**
3. **FAQ 路**：取自动生成的 FAQ 做关键词召回前 5 条，给口语化问题（「怎么退钱」）
   多一个精确入口；FAQ 的引用回指原文件与来源分块段落。

融合公式采用经典 **RRF（Reciprocal Rank Fusion）**，常数 `k=60`：

```
score(item) = Σ_channels 1 / (60 + rank_in_channel)     # 某路没召回则该项为 0
```

同一路先对候选去重再编号；按融合分取前 12 条组成候选池。没有 embedding 模型时只有
关键词 + FAQ 两路，公式不变。由于每路只提供名次，不需要把余弦（0~1）与 TF-IDF（无界）
硬凑到同一量纲。

**为什么能补「向量召回了但不够准」**：设向量把泛泛而谈的 A 排第 1、真正回答问题的 B 排第 2；
关键词只命中了 B。融合后 B 得到 `1/61 + 1/62`，A 只有 `1/61`，B 反超。反过来，
向量独有召回的语义近义块也仍留在候选池里，不会因为关键词没命中就被丢掉。

### 3. rerank 重排（可选增强，失败不阻断）

平台在 `ai_models` 里配置 `kind='rerank'` 的交叉编码器后，把 RRF 候选池的原文交它精排：

```
POST {base_url}/rerank
Authorization: Bearer <解密后的 key>
{
  "model": "<upstream_model>",
  "query": "<用户问题>",
  "documents": ["候选1原文", "候选2原文", ...],
  "top_n": 3
}
→ {"results":[{"index":2,"relevance_score":0.93}, ...]}
```

- 兼容响应包裹 `results` 或 `data`；校验 `index` 不越界、不重复，按 `relevance_score` 降序。
- **精排成功后只保留前 3 条高置信证据**（`RERANK_FINAL_K=3`），并按新顺序重新编号 `[S1]…`。
  交叉编码器已逐条按问题打分，前 3 条通常覆盖答案；少发低分块既减少 prompt token，也降低
  无关资料对模型的干扰。没有精排/精排失败时保留 RRF 的 `TOP_K=5`，不牺牲无精排场景的召回。
- 没配模型、超时、返回非 JSON、结果为空/非法 → 保留 RRF 顺序，问答照常；只有真实重排成功
  时 `ai_usage_logs.rerank_used` 才是 `TRUE`。
- **不拿对话模型自评当 rerank**：慢、额外烧 token，还会把重排成本藏进问答账单。
  `knowledge_rerank` 是唯一重排入口；`/ai/models` 与保存配置也不会把 `rerank`/`embedding` 当对话模型展示或选中。

配置示例（key 必须用平台主密钥加密后入库，不能写明文；base_url 写到版本前缀即可）：

```sql
-- 以硅基流动的 BGE reranker 为例；以供应商实际支持的 /rerank 协议为准
INSERT INTO ai_models
  (code, name, vendor, base_url, upstream_model, api_key, output_weight, max_tokens,
   timeout_seconds, enabled, kind, sort_order, created_at)
VALUES
  ('bge-reranker-v2', 'BGE 重排', 'siliconflow', 'https://api.siliconflow.cn/v1',
   'BAAI/bge-reranker-v2-m3', '<enc:v1:...>', 1, 64, 15, TRUE, 'rerank', 30, now());
```

未配置时 RRF 已经是可用排序，配置后无需改代码；`GET /api/v1/bots/{id}/ai/knowledge/index/status`
的 `rerank_available` 告诉页面当前是否启用精排。

### 4. 响应速度与 Token 成本优化

在不更换上游对话模型、不降低知识库覆盖的前提下，做了以下通用优化：

| 优化 | 作用 | 配置/位置 |
|---|---|---|
| 精排后最多 3 条证据 | 5 条上下文降到 3 条高置信资料：少输入、少噪音、更准 | `knowledge_rag.RERANK_FINAL_K=3` |
| 多轮历史字符预算 | `context_turns` 只限轮数，挡不住一条超长旧回答把输入撑到上万 token；现在历史所有消息合计不超过 2000 字、单条不超过 600 字，从最新完整问答对开始保留；短对话不受影响 | `AI_HISTORY_CHAR_BUDGET=2000`、`AI_HISTORY_MESSAGE_CHARS=600`；设 0 可关闭对应限制 |
| 纯寒暄跳过检索 | 「你好/谢谢/哈哈/好的」等整句寒暄不调用查询向量化与精排、不注入知识上下文；带问题的句子（「你好，套餐多少钱」）不误伤 | `knowledge_rag.is_smalltalk` |
| 查询向量 TTL/LRU 缓存 | 同模型同问题的向量在 10 分钟内复用（最多 512 条），第二次问答省一次 embedding 网络往返；不同问题/模型不会误用 | `knowledge_embedding.QUERY_CACHE_TTL=600`、`QUERY_CACHE_MAX=512` |
| 上游 HTTP 长连接复用 | 对话（含流式）、查询向量化、rerank 共用一个 `httpx.AsyncClient`，复用 TLS 连接，不再每次请求重新握手；每次请求仍带各自模型超时 | `services/http_pool.py` |
| 知识库首问答案缓存 | 相同机器人/模型/知识库状态下，完全相同的独立问题在 TTL 内直接复用上次成功答案（普通与流式共用），跳过上游模型：0 token、毫秒级返回；命中仍写调用明细。只缓存「无历史上下文 + 知识命中 + 无风险处理 + 扣费成功」的首问，带上下文的回答不写缓存，避免依赖前文的结果串到别的会话。配置、引用开关、文件内容/启停、向量索引或 FAQ 变化都会改变缓存键失效；命中时按当前过滤词重新扫描，失效则淘汰重算。模式开关为 `AI_ANSWER_CACHE_TTL_SECONDS=600`（0 关闭）、`AI_ANSWER_CACHE_MAX_ENTRIES=512`；进程内缓存，重启即清 | `ai_gateway._ANSWER_CACHE`、`clear_answer_cache()` |

说明：实测延迟的绝大部分来自上游推理模型本身的排队与思考时间，输入/上下文越短通常首 token 越快；
但单次延迟会随上游波动。优化目标看多日 p50/p95 与平均输入 token，而不是拿一次偶然快慢下结论。
不建议通过把 `max_tokens` 压得很低来省 token（推理模型的思考也占输出预算，容易把正文挤空）。
答案缓存只影响重复的独立问题（客服 FAQ 场景很常见）；它不替代模型质量，也不会缓存失败/被拦截的回答。

**生产实测（2026-12-19，bot 6，问题「套餐多少钱」，无历史）**

- 上下文：`5 条 / 2582 字` → `3 条（重排后）/ 1529 字`（-40.8%）；整段 prompt：`3920 字` → `2867 字`（-26.9%）。
  旧版无精排时检索约 182~202ms；启用 BGE 精排后同一进程首问检索约 441ms，再次查询因复用查询向量与
  HTTP 连接约 270ms。精排增加约 0.1~0.25 秒检索耗时，换来更少上下文与更准的证据排序。
- 真实上游同条件对比（只把引用开关在内存中临时开启做对照，不改线上配置）：优化前单次 `tokens_in=2526`、
  `tokens_out=261`、折合成本 `3309`、耗时 `10.56s`；优化后连续三次 `tokens_in=1845`（**-27.0%**）、
  `tokens_out=253/275/218`、折合成本 `2604/2670/2499`（中位 **-21.3%**）、耗时 `11.29/10.71/8.95s`
  （中位 10.71s，处在推理模型单次波动范围内）。**结论：首问 token 明显下降；首问耗时主要受上游模型自身
  推理/排队支配，不能承诺靠压上下文大幅提速。**
- 速度的确定性收益来自重复问答缓存：生产容器内用假上游避免额外计费，以生产 bot 6 的真实知识与配置验证：
  第一次走上游（调用次数 1，命中 3 块证据、`rerank_used=true`），第二次同问仅 **58ms** 返回、上游调用次数
  仍为 1、`tokens_in/out=0`、`cost=0`、回答一致；命中仍写调用明细。线上 `citation_enabled` 等配置未改动。

---

## 二、摄取增强

### 1. 表格结构保留

`knowledge_extract.extract()` 返回值仍是纯文本，便于旧调用方兼容；内部对表格改为 **Markdown 管道表格**：

- **xlsx**：每个工作表先输出 `### 工作表名`，再输出表格；保留表头、空单元格与列对齐，
  不再像旧版那样把空列直接丢掉造成串列；首个非空行为表头，空表头补成 `列N`。
- **docx**：按文档正文顺序遍历段落与表格（旧版把所有表格堆到文末，丢掉上下文位置）；
  单元格内换行压成 `<br>`、`|` 转义，表格仍是合法 Markdown 表格。
- **csv**：用 `csv` 模块识别逗号/制表符/分号/竖线等分隔符，转成 Markdown 表格；
  带引号、单元格内逗号不再串列。
- txt/md/编码探测/不支持格式提示保持原语义。

切块时 `knowledge_rag._iter_blocks()` 把连续 `|` 行识别成完整表格块，**不按句子/换行把表头和行拦腰截断**：
放得进 `CHUNK_HARD_MAX=800` 的表格整体一块；放不下按行切，每一片都重复表头与分隔行。
单行本身超长时不截断单元格（保结构优先），其余普通文本仍受 500 字目标 / 800 字硬上限约束。

表格结构保留让「套餐档位 / 价格 / 额度分别对应哪一列」在检索片段里仍可读，模型不会把相邻两列对错。

### 2. 自动生成 FAQ（增量）

- 对启用的每个分块调对话模型，生成最多 2 条用户可能直接问的问题与基于该片段的答案；
  只准用片段事实，不做承诺。输出 JSON 经过容错解析（代码围栏、前后说明、中文标点等）。
- 存在 `ai_knowledge_faqs`，带 `file_id` 和 `source_chunk_id`；召回命中后引用原文件和原段落，
  文件被停用/删除/更新时一并失效。
- `ai_knowledge_chunks.faq_indexed_at` 标记处理进度；成功或失败都会标记该块，避免一块坏数据卡死批次。
- 接口：`POST /api/v1/bots/{id}/ai/knowledge/faq?limit=3`（一批）、
  `GET /api/v1/bots/{id}/ai/knowledge/faqs?file_id=`（查看）、
  `GET /api/v1/bots/{id}/ai/knowledge/index/status` 的 `faq_total/faq_done/faq_pending/faq_enabled`。
- 控制台在索引完成后**自动循环生成 FAQ 直到 `remaining=0`**；关闭知识库开关时不生成。
- FAQ 召回目前是关键词路（问题+答案分词）；向量仍由原文分块承担，避免重复 embedding 成本。

### 3. 增量索引 / 幂等上传

- 文件记录保存正文 SHA-256 `content_hash`、`enabled`、`updated_at`。
- 同一机器人下**同名同内容**重复上传直接跳过，返回 `unchanged=true`，不动分块/向量/FAQ。
- **同名但内容变化**：更新原记录，只删除并重建这个文件的旧分块与旧 FAQ；其它文件的分块、
  向量、索引和 FAQ 完全不动。新分块没有旧向量/旧标签，之后建索引只补这些新块。
- 新文件只追加自己的分块；`build_vectors` 只处理启用文件中 `embedding IS NULL` 的块，
  `knowledge_index.build_batch` 只处理启用文件中 `indexed_at IS NULL` 的块：天然增量。
- 更新内容会保留文件原有启停状态：不会因为重新上传就悄悄重新启用一份已撤回资料。

---

## 三、产品化：文件级启停、来源与撤回

### 1. 文件启停 API

```
PATCH /api/v1/bots/{bot_id}/ai/knowledge/{file_id}
{"enabled": true | false}
```

- 停用立即生效：下一轮提问的所有通道、全量注入都读不到该文件。
- 停用是软撤回：分块、向量、FAQ 保留，重新启用后原有索引立即恢复，无需重建/重新花成本。
- 彻底删除仍用 `DELETE`，数据库级联清理分块与 FAQ。
- 列表 `GET /api/v1/bots/{bot_id}/ai/knowledge` 每行返回 `enabled`、`chunks`、`indexed_chunks`、
  `faq_count`、`updated_at`；`total_chars` 只算启用文件，`all_chars` 另给。

### 2. 答案标注来源文件与段落

- 上下文里每条资料带稳定编号与定位：`[S1] 文件：《退款政策.pdf》｜第 3 段`；
  FAQ 额外标 `｜FAQ`，仍指向原段落。系统提示词要求模型在相关句末保留 `[S1]`。
- 服务端在敏感词扫描之后做引用后处理，**文件和段落来自服务端真实上下文，不信任模型编造的来源**：
  - 正文出现有效编号时，`参考资料：[S2] 退款政策.pdf（第 3 段）` 只列正文实际标注的来源；
  - 模型没写标记、或只写了不存在的编号时，仍把本次实际提供的资料列在
    `参考资料（模型未在正文中标注来源，以下为本次提供的资料）：…`，结构化快照全部标 `cited=false`。
    这样用户能核对「模型当时看到了什么」，报表也不会把没标注误算成已引用。
- `ai_usage_logs.kb_citations` 保存来源快照 JSON：
  `[{source_id, file_id, filename, paragraph, kind, faq_id, chunk_id, quote, cited}]`。
  `quote` 是短摘录（≤200 字），不存整段原文。**用快照而不是事后回查当前文件**：资料之后被修改或撤回，
  历史问答仍能核对当时依据。
- 非流式、流式、控制台试跑都走同一后处理；流式 `done` 给最终全文（含脚注），
  QQ 单聊最后一片用最终全文收尾，所以用户最终看到脚注。
- **输出参考资料开关**：每个机器人可独立配置 `citation_enabled`（默认 `true`，在
  「机器人详情 → AI 对话 → 知识库」里开关并保存）。关闭后提示词不再要求引用，
  非流式/流式/试跑的答案都会剥离 `[S#]` 标注且不追加「参考资料」脚注，历史上下文
  也不会残留标记；知识库检索、命中统计和计费照常，只是来源不展示给用户。
- 控制台试跑 `POST /bots/{id}/ai/test` 返回 `citations`、`kb_mode`、`kb_hit`、`rerank_used`、`retrieval_ms`；
  流式试跑在 `done` 前发 `{"type":"meta","citations":[...],"kb_mode":...}` 事件。

---

## 四、质量可观测

### 1. 每次问答留下什么

`ai_usage_logs` 新增：

| 列 | 含义 |
|---|---|
| `kb_mode` | `off` / `full`（小库全量）/ `retrieval`（检索命中）/ `fallback_full`（检索未命中但兜底全量）/ `miss`（无知识上下文） |
| `kb_hit` | 本次回答是否真的带上了知识库内容 |
| `kb_chunks` | 带进提示词的来源数（top-K 或启用文件数） |
| `kb_citations` | 最终答案展示的来源快照 JSON（见上） |
| `rerank_used` | 是否真的被 rerank 模型重排过（成功才 True） |
| `retrieval_ms` | 召回 + 融合 + 重排耗时，不含大模型生成 |

试跑不扣额度、不写调用明细，因此不进报表；这与原有「试跑免费」一致。

### 2. 三个指标的口径

报表接口：`GET /api/v1/ai/reports/knowledge?bot_id=&days=30&recent_limit=20`（仅本人数据，
可限定自己的机器人；默认最近 30 天，UTC 回溯）。前端页面：`/ai/knowledge/report`。

- **知识库命中率** `hit_rate = retrieval_hits / retrieval_attempts`
  - 分母：走混合检索的大知识库调用，即 `kb_mode ∈ {retrieval, fallback_full, miss}`；
    失败的上游调用也计入（召回是否命中与生成是否成功是两件事）。
  - 分子：`kb_mode = retrieval`（检索真的召回了可注入内容）。
  - 小库全量注入不计入分子分母，单独给 `full_injection_calls`；它本来就一定能用资料。
  - 没有检索样本时 `hit_rate = null`，不是 0%，避免误读。
- **回答准确率** `accuracy_rate = correct_count / labeled_count`
  - 只统计**成功且有机器主标注**的问答（`ok=true` 且存在 `ai_answer_feedback`，label 为 correct/incorrect）。
  - 机主在报表近期问答里点「正确 / 错误」：`POST /api/v1/ai/logs/{log_id}/feedback`
    `{label, note?}`，可覆盖；`DELETE` 清除。只能标注自己的调用记录。
  - 没有标注时 `accuracy_rate = null`；`label_coverage = 已标注成功数 / 成功调用数` 提醒样本量是否足够。
    **绝不用模型自评或引用数冒充准确率**。
  - `citation_coverage = 成功且带知识上下文的调用中，来源快照至少有一条 cited=true 的占比`，
    用来观察模型是否真的按提示词写内联标注（与准确率分开看）。
- **单次问答 token 成本**
  - 沿用平台计费口径：`cost_tokens = tokens_in + tokens_out × output_weight`（折合 token）。
  - `avg_cost_per_success = cost_tokens / successful_calls` 是单次成功问答的平均折合 token；
    同时给 `tokens_in`、`tokens_out`、`cost_tokens`、`avg_cost_per_call`（全部调用，含失败）。
  - 报表按 UTC 日期 `by_day`、按机器人 `by_bot` 分组，便于看优化前后变化。

`summary` 字段：`calls`、`successful_calls`、`tokens_in`、`tokens_out`、`cost_tokens`、
`avg_cost_per_call`、`avg_cost_per_success`、`retrieval_attempts`、`retrieval_hits`、`hit_rate`、
`full_injection_calls`、`kb_calls`、`rerank_calls`、`labeled_count`、`correct_count`、
`accuracy_rate`、`label_coverage`、`citation_coverage`。所有比率为 0~1 或 `null`。
`recent` 每条含问答、token、`kb_mode`、`citations`、`feedback`，不截断标注所需信息。

---

## 五、规模化：什么时候才迁 pgvector

**不提前引入 pgvector。** 当前每块向量以 JSON 存在 `ai_knowledge_chunks.embedding`，查询时只把
一台机器人启用分块读进内存算余弦：几千块是毫秒级，没有新扩展、新镜像、索引调参和备份恢复负担。

### 1. 明确阈值

阈值定义在 `backend/app/core/config.py`，只按 **单台机器人 + 启用文件** 的分块数计
（停用文件不参与检索，不应提前触发迁移）：

| 配置 | 默认 | 含义 |
|---|---|---|
| `KB_PGVECTOR_WARN_CHUNKS` | 20,000 | 达到：`level=near`，开始准备、基准/容量检查、目标环境演练；**不切** |
| `KB_PGVECTOR_MIGRATE_CHUNKS` | 30,000 | 达到：`level=migrate`，必须完成 pgvector 迁移后才继续扩量 |

`GET /api/v1/bots/{id}/ai/knowledge/index/status` 返回：

```json
"scale": {
  "active_chunks": 21300,
  "threshold": 30000,
  "warn_threshold": 20000,
  "level": "near",
  "engine": "memory_cosine",
  "pgvector_enabled": false,
  "message": "当前 21,300 个启用分块，已接近 30,000 块的 pgvector 迁移阈值。……"
}
```

阈值不会自动切库，也不在阈值以下偷偷启用 pgvector；达到 `migrate` 时页面出现明确告警。
容量粗估：30,000 × 1,024 维 × 4 字节 ≈ 117 MB 原始向量；HNSW 索引通常还需数百 MB 内存，
加上并发连接与 PostgreSQL 共享缓存，建议目标实例留出 ≥ 2 GB 可用内存并实测。

### 2. 迁移路径（达到 30k 时执行）

1. **准备目标环境**：PostgreSQL 16 + 官方 `pgvector` 扩展；确定 embedding 维度（如 bge-m3=1024，
   OpenAI small=1536）；`CREATE EXTENSION IF NOT EXISTS vector;`。先备份并确认可回滚。
2. **加列，不动旧 JSON**：
   ```sql
   ALTER TABLE ai_knowledge_chunks
     ADD COLUMN IF NOT EXISTS embedding_vec vector(1024);
   ```
3. **回填本机器人启用分块**（分批提交，避免长事务锁表）：
   ```sql
   UPDATE ai_knowledge_chunks c
      SET embedding_vec = c.embedding::vector(1024)
     FROM ai_knowledge_files f
    WHERE f.id = c.file_id
      AND c.bot_id = :bot_id
      AND c.embedding IS NOT NULL
      AND c.embedding_vec IS NULL;
   ```
4. **建 ANN 索引**（30k 量级 HNSW 足够；确认区县/内存后按 `EXPLAIN ANALYZE` 调整 `m`、`ef_construction`）：
   ```sql
   CREATE INDEX IF NOT EXISTS ix_ai_chunk_embedding_hnsw
     ON ai_knowledge_chunks USING hnsw (embedding_vec vector_cosine_ops);
   ```
5. **查询适配层**：新增向量存储接口（建议 `knowledge_vector_store.py`），保留现有
   `knowledge_embedding.search_scored` 的返回契约 `[(chunk_id, cosine)]`，RRF/rerank 及上层完全不变：
   ```sql
   SELECT c.id, 1 - (c.embedding_vec <=> :qvec) AS score
     FROM ai_knowledge_chunks c
     JOIN ai_knowledge_files f ON f.id = c.file_id
    WHERE c.bot_id = :bot_id
      AND f.enabled = TRUE
      AND c.embedding_vec IS NOT NULL
      AND 1 - (c.embedding_vec <=> :qvec) >= 0.35
    ORDER BY c.embedding_vec <=> :qvec
    LIMIT :recall_k;
   ```
   注意 `JOIN enabled` 的过滤发生在 ANN 取 top-N 之后时可能少于 `recall_k`；30k 规模可先取更多候选
   再过滤，或使用 pgvector 0.8+ 的迭代索引扫描。用 `EXPLAIN ANALYZE` 验证确实走 HNSW。
6. **双写 + 对齐**：新写入/重新计算向量时同时写 `embedding`（旧）和 `embedding_vec`（新），
   在 `build_knowledge_embedding` 的写入点加分支即可；迁移期间以旧路径为主，随机抽 100 条查询对比
   新旧的 top-K 集合、RRF 后 top-K、引用文件/段落一致。
7. **切流与回滚**：用显式配置开关（如 `KB_VECTOR_BACKEND=memory|pgvector`）切到 pgvector；
   观察 `retrieval_ms`、命中率、错误日志与数据库负载。出问题把开关切回旧路径即可，旧 JSON 列保留到
   观察期结束（至少一个完整流量周期/7 天），再单独做破坏性清理。
8. **验收**：30k 启用分块下 `search_scored` 结果正确、延迟与容量符合预算；
   停用文件/删除文件语义保持一致；`rerank_used`/引用快照不受影响；备份恢复演练通过。

**在 20,000 预警时**做 1、2、4 的演练与基准测试即可，不切流；**30,000 必须迁移**才继续扩量。
这套阈值与步骤是刻意的：低于阈值不增加运维复杂度，到了阈值有现成路径，不靠拍脑袋。

---

## 六、接口速查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/bots/{id}/ai/knowledge` | 文件列表（启用态、分块/索引/FAQ 计数）+ 启用字数 |
| POST | `/api/v1/bots/{id}/ai/knowledge` | 单文件上传（指纹幂等/增量更新） |
| POST | `/api/v1/bots/{id}/ai/knowledge/batch` | 批量上传，单个失败不影响其它 |
| PATCH | `/api/v1/bots/{id}/ai/knowledge/{file_id}` | `{"enabled":false}` 软撤回 / `true` 恢复 |
| DELETE | `/api/v1/bots/{id}/ai/knowledge/{file_id}` | 彻底删除，级联清分块/FAQ |
| GET | `/api/v1/bots/{id}/ai/knowledge/index/status` | 索引/FAQ/向量进度、检索模式、rerank 可用性、规模化阈值 |
| POST | `/api/v1/bots/{id}/ai/knowledge/index?limit=6` | 建向量或同义词标签（一批） |
| POST | `/api/v1/bots/{id}/ai/knowledge/faq?limit=3` | 自动生成 FAQ（一批，增量） |
| GET | `/api/v1/bots/{id}/ai/knowledge/faqs` | 查看已生成 FAQ |
| POST | `/api/v1/bots/{id}/ai/knowledge/index/reset` | 清空向量/标签/FAQ 进度准备重建 |
| POST | `/api/v1/bots/{id}/ai/test` | 试跑（免费），返回 `citations` 等元数据 |
| POST | `/api/v1/bots/{id}/ai/test/stream` | 试跑 SSE，`done` 前有 `meta` 事件 |
| PUT | `/api/v1/bots/{id}/ai` | 保存机器人 AI 配置；`citation_enabled=false` 关闭回答里的参考资料输出（默认 `true`） |
| GET | `/api/v1/ai/reports/knowledge?bot_id=&days=30&recent_limit=20` | 命中率/准确率/单 token 成本报表 |
| GET | `/api/v1/ai/logs` | 调用明细（含知识字段、来源快照、标注） |
| POST | `/api/v1/ai/logs/{log_id}/feedback` | 标正确/错误 `{label, note?}` |
| DELETE | `/api/v1/ai/logs/{log_id}/feedback` | 清除标注 |

---

## 七、验证

```bash
cd backend
export PYTHONUTF8=1                 # Windows PowerShell: $env:PYTHONUTF8='1'
python tests/ai_hybrid_rag_test.py  # 78 项：RRF/rerank/表格切块/引用/撤回/增量/阈值/报表端点
python tests/ai_citation_toggle_test.py  # 38 项：输出参考资料开关（配置/非流式/流式/历史/日志）
python tests/ai_perf_opt_test.py    # 37 项：精排取 3 条/历史预算/寒暄短路/查询缓存/HTTP 连接池
python tests/ai_answer_cache_test.py  # 32 项：知识库首问答案缓存（0 token/失效/防上下文串答）
python tests/ai_ingest_test.py      # 表格保留 + FAQ 自动生成/增量
python tests/ai_quality_report_test.py
python tests/ai_knowledge_test.py
python tests/ai_rag_test.py
python tests/ai_embedding_test.py
python tests/ai_chat_test.py
python tests/ai_chat_mock_test.py
python tests/ai_audit_risk_test.py
```
