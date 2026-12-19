# 知识盲区雷达（Knowledge Gaps）

用于回答“知识库到底漏了哪些问题”：把 AI 回答过程中**知识库大库检索零命中且无全量兜底**、以及**真正触发人工接管**的用户问题记录下来，供运营复盘、补资料并标状态。

## 记录口径

| source_reason | 触发时机 | 说明 |
|---|---|---|
| `miss` | `build_system_prompt` 返回 `knowledge.mode == "miss"` | 只统计启用了知识库的大库未命中；小库全量注入、寒暄跳过、知识库关闭、额度不足等不记录 |
| `handoff_keyword` | 显式转人工关键词直接接管 | 在 `answer` 与 `stream_answer` 的关键词接管分支记录 |
| `handoff_ai` | AI 标记/提示需要人工而接管 | 仅当真正触发人工接管且配置了通知渠道时记录；用户只收到接管话术 |

- 同一机器人 + 同一问题（归一化空白后）+ 同一来源，在 `600` 秒窗口内去重；窗口后再次出现作为新记录。
- 问题截断到 2000 字；记录 `user_id`（机器人主人）用于严格归属隔离，所有列表/聚合按 `user_id` 过滤。
- 记录通过 `session.add` 写入，不单独 `commit`，随回答/发送链路事务提交，不额外拖慢主流程。

## 数据表（迁移 `0008_knowledge_gaps`，基于 `0007_ai_handoff`）

`ai_knowledge_gaps`：

| 字段 | 说明 |
|---|---|
| `id` | 主键 |
| `user_id` | 机器人主人，接口归属校验用 |
| `bot_id` | 机器人外键，级联删除 |
| `question` | 用户问题（归一化/截断） |
| `source_reason` | `miss` / `handoff_keyword` / `handoff_ai`，带 CHECK 约束 |
| `kb_mode` | 触发时知识库模式（`miss`/`retrieval`/`off` 等） |
| `status` | `open` 待处理 / `resolved` 已解决 / `ignored` 误报 |
| `note` | 处理备注，最多 500 字 |
| `created_at` / `updated_at` | 记录时间 / 最后更新时间 |

索引：`(bot_id, created_at)`、`(user_id, created_at)`、`(status, created_at)`、`bot_id`、`id`。

## 接口

- `GET /api/v1/ai/knowledge/gaps`（登录）  
  Query：`bot_id`（可选，需为本人机器人）、`status`（open/resolved/ignored）、`days`（1–365，默认 30）、`skip`、`limit`（1–200，默认 50）。  
  返回：`stats`（total/open/resolved/ignored、by_status、by_source、by_bot、days）、`total`、`items`（含 `bot_name`，按时间倒序）。聚合不受分页影响。
- `PATCH /api/v1/ai/knowledge/gaps/{gap_id}`（登录，仅本人）  
  Body：`{status: "open"|"resolved"|"ignored", note?: string(≤500)}`；不存在/非本人返回 404。

## 前端

- 路由 `/ai/knowledge/gaps`，页面 `frontend/src/views/ai/AIKnowledgeGaps.vue`，AI 子菜单新增「知识盲区」。
- 能力：机器人/状态/时间（7/30/90 天）筛选；盲区总数/待处理/已解决/误报指标；按来源与按机器人分布；盲区问题列表（问题、来源、知识库模式、状态、备注、时间）；行内「已解决/误报」快捷标记；编辑弹窗可改回待处理并填写处理备注。

## 测试

`backend/tests/ai_knowledge_gaps_test.py`（24 项）：服务层记录/去重/空问题/非法来源/列表过滤/聚合/状态与归属；接口聚合+列表+更新；回答链路 `miss` 记录、普通回答不误记、关键词/AI 标记转人工、流式链路记录。独立复跑 24/24 通过；全量 17 个 AI 回归脚本 863 项通过。

## 说明

该功能为参赛期间由 AStudio 在 `feature/knowledge-gaps` 分支完成的增量 MVP，4 个提交 `3d9c72b` → `269bd26` → `4631c27` → `29c8033`；此前平台核心由 DeepSeek Harness 开发。独立验证与部署记录见 `competition/astudio-evidence/`。
