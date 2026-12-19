# AStudio 原生执行实据｜知识盲区雷达 MVP（增量）

> 证据日期：2026-12-19 20:01–20:19（北京时间）  
> AStudio 任务：`QBot feature/knowledge-gaps 知识盲区雷达 MVP`  
> 执行结果截图：[01-AStudio执行结果-知识盲区雷达.png](./01-AStudio执行结果-知识盲区雷达.png)（由项目 owner 从 AStudio 会话界面截图提供）

## 1. 范围声明（必须如实说明）

- 本文档证明的是：**“知识盲区雷达”这一增量功能由 AStudio 在 22 分 14 秒内完成**，产出 4 个真实 Git commit（`3d9c72b` → `269bd26` → `4631c27` → `29c8033`），随后由项目 owner 合并到 `master` 并部署生产。
- 此前已有的 QBot 平台、知识库 RAG、TokenDance 接入、人工接管等代码由 DeepSeek Harness 编码 Agent 开发。**不把此前工作追认为 AStudio 原生开发，也不声称使用过 Spark-X2.6**（本次 AStudio 界面只显示执行结果与积分，未显示模型名称）。
- 当前已保存的原生证据：AStudio 结果界面截图、AStudio 产出代码的 4 个 Git 提交（哈希/作者时间/真实 diff）、独立复跑测试与生产部署验证。  
  **仍建议从 AStudio 平台导出完整 `/init` 记录与会话轨迹（如平台支持导出）**，原样放入 `raw/`；如无法导出，向主办方确认截图 + 提交记录 + 独立验证是否可接受。

## 2. AStudio 提交记录（实际 Git）

| 顺序 | Commit | 时间 (+0800) | 内容 |
|---|---|---|---|
| 1 | `3d9c72b1f97bcf10d3380a4a6c1b5a54788167e0` (`3d9c72b`) | 2026-12-19 20:01:07 | `feat(ai): 新增知识盲区数据表 ai_knowledge_gaps 与迁移` |
| 2 | `269bd261174c0919e418dd72ec680949ad30499f` (`269bd26`) | 2026-12-19 20:06:22 | `feat(ai): 知识盲区服务、记录接入与查询接口` |
| 3 | `4631c275a269b2d4f3b08f9a1c9314242bc7b1cc` (`4631c27`) | 2026-12-19 20:12:48 | `test(ai): 补充知识盲区雷达后端测试并修正聚合 case 写法` |
| 4 | `29c8033e4b8ca447f72995749b6a8ac124cf48ce` (`29c8033`) | 2026-12-19 20:18:46 | `feat(frontend): 新增知识盲区雷达页面与导航入口` |

- 基线：`243f6e7`（AI 人工接管提交）  
- 改动：13 个文件，+1496 / -2  
- 涉及：模型/迁移 `0008_knowledge_gaps`、服务 `ai_knowledge_gaps.py`、接口 `knowledge_gaps.py`、`ai_gateway.py` 4 处接入、`AIKnowledgeGaps.vue` 页面与路由/导航/API。
- 合并与部署：Fast-forward 合并到 `master`；`master` 已推送 `29c8033`（GitHub `origin/master` 已核对）；生产部署镜像 `sha256:ea0701d172b8af32f94a40e4e3244a364823b2add7c4aa82adcd81c038d0fcf5`，容器 `healthy`。

## 3. 功能实现（经代码审阅）

- **数据表**：`ai_knowledge_gaps`，字段含 `user_id`、`bot_id`、`question`、`source_reason`（CHECK：`miss` / `handoff_keyword` / `handoff_ai`）、`kb_mode`、`status`（CHECK：`open` / `resolved` / `ignored`）、`note`、时间戳；迁移 `0008_knowledge_gaps` 以 `0007_ai_handoff` 为父，创建表与 5 个索引。
- **记录口径**：  
  - `answer` 与 `stream_answer`：知识库 `knowledge.mode == "miss"`（大库检索零命中且无全量兜底）记 `miss`；显式关键词接管记 `handoff_keyword`；AI 标记/提示需人工实际接管时记 `handoff_ai`。  
  - 同机器人 + 同问题 + 同来源在 600 秒内去重；问题空白归一化并截断 2000 字；`session.add` 不单独 commit，随调用方事务提交。  
  - 普通回答、小库全量注入、寒暄、知识库关闭等不误记（测试覆盖）。
- **接口**：  
  - `GET /api/v1/ai/knowledge/gaps`：支持 `bot_id`、`status`、`days`、`skip`、`limit`；按当前登录用户隔离；返回聚合（总数/待处理/已解决/误报、来源分布、按机器人分布）与分页列表（带 `bot_name`）。  
  - `PATCH /api/v1/ai/knowledge/gaps/{gap_id}`：仅本人可改 `status` 与 `note`（≤500 字）。
- **前端**：`/ai/knowledge/gaps` → `AIKnowledgeGaps.vue`，AI 子菜单「知识盲区」；机器人/状态/时间筛选、四张指标卡、按来源/机器人分布、盲区问题表、行内「已解决/误报」、编辑弹窗填备注/改回待处理。

## 4. 独立验证（由 Lead 在 AStudio 产出后复跑，非 AStudio 自述）

| 检查 | 结果 |
|---|---|
| `ai_knowledge_gaps_test.py` | 24/24 通过 |
| 重点回归 `ai_handoff_test.py` / `ai_hybrid_rag_test.py` / `ai_quality_report_test.py` | 47/47、78/78、299/299 通过 |
| 合并后全量 AI 回归（17 个脚本，含真实流式 7 项） | **863 项全部通过**，详见 `verification-backend-summary.txt` |
| 前端 `npm run build` | 成功 |
| 前端 `npm run check:render` | **53 个页面文件，失败 0** |
| 生产数据库 | `ai_knowledge_gaps` 表已创建，初始 0 行；其余数据未受影响 |
| 生产运行 | 容器 `running/healthy`；前端入口 `assets/index-CxdkdMa8.js`，新资源 `assets/AIKnowledgeGaps-8eP7yQeI.js` 已上线；部署后错误日志 0 |
| 代码完整性 | 生产运行文件哈希与本地 `master` 一致（`ai_knowledge_gaps.py`、`ai_gateway.py`、`endpoints/knowledge_gaps.py`、`models/ai_chat.py`） |

复跑命令（在仓库根目录）：

```powershell
cd backend
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'
.\venv\Scripts\python.exe tests\ai_knowledge_gaps_test.py
cd ..\frontend
npm.cmd run build
npm.cmd run check:render
```

## 5. 证据缺口与提交建议

- [ ] 如 AStudio 平台支持：导出本次 `/init` 原始记录、完整会话/执行轨迹、任务 ID 或 Spark-X2.6 信息（若实际使用），原始文件放入本目录 `raw/`；不要重写或伪造日志。
- [ ] 提交时附本文件 PDF（`知擎智服-AStudio执行实据-知识盲区雷达.pdf`）与 AStudio 截图；一页案例卡单独附 `知擎智服-一页案例卡.pdf`。
- [ ] 如主办方硬性要求 Spark-X2.6 且本任务并非该模型产出，先与主办方确认是否接受本实据；不要将增量功能夸大为整个项目原生开发。
