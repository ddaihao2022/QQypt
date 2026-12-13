# 数据库方案：PostgreSQL 单机自托管 + 保留策略

## 一句话结论

**SQLite 彻底移除，只用 PostgreSQL 16（同机 Docker，自托管）**。
这台 4C/4G 的机器上，PG 的写入能力比 SQLite 高一个数量级，成本是 0 元；
真正的成本控制点在「别让日志表无限长」和「别让索引拖慢写入」，不在换数据库产品。

## 为什么不是别的方案

| 方案 | 结论 | 原因 |
|---|---|---|
| SQLite（原方案） | ❌ 移除 | 单写者：所有写入串行排队，一条慢 SQL 卡住全站；没有连接池；外键要靠 PRAGMA；备份时锁库 |
| 云 RDS / 托管 PG | ⚠️ 以后再说 | 同规格一个月几百上千元，而业务当前量级用本机 PG 完全够；等有 HA 需求再迁，只改 `DATABASE_URL` |
| MySQL | ❌ 不换 | 迁移成本高、收益为零；现有代码已按 PG 写（`ON CONFLICT`、BRIN、`ilike`） |
| MongoDB / ClickHouse | ❌ 现阶段不上 | 多一套组件就多一份运维与内存开销；4G 内存的机器上 ClickHouse 会跟业务抢资源 |
| Redis 做写入缓冲 | ⏳ 后续可选 | 只有当日均写入 > 50 万条、且 PG 的 commit 成为瓶颈时才需要（届时用 Redis List + 批量落库） |

**经济性判断**：自托管 PG = 0 元 + 约 200MB 内存；托管数据库 = 每月数百元。
真正决定成本的是「表有多大」——所以这套方案的重点是**写放大治理 + 保留策略 + 索引瘦身**。

## 数据量与容量估算

单条 `bot_events` 行（`EVENT_RAW_MODE=compact`，只存排障字段）：

```
id/bot_id/event_id/event_type/scene/msg_id/...  约 150 B
content（截断到 4000 字符，实际群消息多在 50 字内）  约 100 B
raw（compact JSON）                              约 200 B
索引开销（uq + bot_created + msg_id + BRIN）      约 250 B
------------------------------------------------------
合计                                            约 0.7 KB / 条
```

| 日消息量 | 每天新增 | 保留 30 天稳定占用（含索引） |
|---|---|---|
| 1 万 | ~7 MB | ~250 MB |
| 5 万 | ~35 MB | ~1.2 GB |
| 20 万 | ~140 MB | ~4.5 GB |

`send_logs` 量级与事件相当；`openapi_logs` / `login_logs` / `global_logs` 小一个数量级。
**结论：这台机器在 20 万条/天以内不需要分区，也不需要换数据库。**

## 写放大治理（代码层）

| 措施 | 位置 | 效果 |
|---|---|---|
| `raw` 只存排障必需字段（默认 compact） | `services/ingest.py::_raw_for_storage` | 单行从 1–3 KB 降到 ~0.7 KB；要排具体事件时把 `EVENT_RAW_MODE` 改 `full` |
| 正文截断 `EVENT_CONTENT_MAX_CHARS`（默认 4000） | 同上 | 防止超长文本把行撑成 TOAST |
| 主键不再重复建索引 | 各模型 `id = Column(Integer, primary_key=True)` | 每张热表少维护一棵 btree |
| 去掉低基数索引 | `bot_events.event_type`、`openapi_logs.endpoint`、`login_logs.username` | 每次写入少 3 次索引维护 |
| 连接池 LIFO + `jit=off` + `work_mem=8MB` | `db/base.py` | 空闲连接自然回收；短查询不付 JIT 编译开销；单条统计 SQL 打不满内存 |
| `commit_delay=2000` + `commit_siblings=5` | `docker-compose.yml` | 并发提交时合并 fsync（不是降低持久性，返回值仍在落盘后） |
| 批量 upsert（`ON CONFLICT DO UPDATE`） | `db/upsert.py` | 配额计数一次往返，不再 SELECT+INSERT 两次 |

## 索引清单（为什么留、为什么删）

| 表 | 保留 | 删除 | 理由 |
|---|---|---|---|
| `bot_events` | `bot_events_pkey`、`uq_bot_event`、`ix_bot_events_bot_created`、`ix_bot_events_msg_id`、`ix_bot_events_created_brin` | `ix_bot_events_id`、`ix_bot_events_event_type` | 主键自带索引；event_type 只有 48 种取值，优化器不用，白付写入成本 |
| `send_logs` | `send_logs_pkey`、`ix_send_logs_bot_created`、`ix_send_logs_created`、`ix_send_logs_created_brin`、`ix_send_logs_event_id` | `ix_send_logs_id` | 与事件表同理；`created` btree 供后台按时间翻页 |
| `openapi_logs` | `openapi_logs_pkey`、`ix_openapi_logs_user_created`、`ix_openapi_logs_created_brin` | `ix_openapi_logs_id`、`ix_openapi_logs_endpoint` | endpoint 就那么几个，按用户+时间查才是主路径 |
| `login_logs` | `login_logs_pkey`、`ix_login_logs_created`、`ix_login_logs_user_created`、`ix_login_logs_created_brin` | `ix_login_logs_id`、`ix_login_logs_username` | `username` 是复合索引前缀，单列索引重复 |

BRIN 只记录每个数据块的 min/max，几个 MB 的表上它「没意义」，但**它是为 5000 万行准备的成本极低的保险**：
按月归档/清理时扫时间范围不用 btree。

改完之后跑一次（幂等，可重复执行）：

```bash
cd backend
python tools/db_optimize.py --dry-run    # 看计划与现状
python tools/db_optimize.py              # 执行 DROP/CREATE INDEX + ANALYZE
```

## 保留策略（自动清理）

`app/services/retention.py`，每天本地时间 **04:00** 跑一次（可配），按表分天保留：

| 表 | 默认保留 | 配置项 |
|---|---|---|
| `bot_events` | 30 天 | `RETENTION_EVENTS_DAYS` |
| `send_logs` | 30 天 | `RETENTION_SEND_LOGS_DAYS` |
| `openapi_logs` | 14 天 | `RETENTION_OPENAPI_LOGS_DAYS` |
| `login_logs` | 90 天 | `RETENTION_LOGIN_LOGS_DAYS` |
| `global_logs` | 90 天 | `RETENTION_GLOBAL_LOGS_DAYS` |

- 每批 `RETENTION_BATCH_SIZE=5000` 行，单轮上限 50 万行（避免第一次就占满磁盘 IO，跑到上限下次继续）；
- 0 表示不清理；`RETENTION_ENABLED=false` 关闭整个任务；
- 手动执行：`python -m app.services.retention --dry-run`（只统计）/ 不带参数（真删）。

删完靠 autovacuum 回收空间，所以 compose 里把 autovacuum 调勤了（见下）。
长期只删不 VACUUM FULL 也不会持续膨胀——PG 会复用空闲页；真要缩文件才需要 `VACUUM FULL`（会锁表，挑低峰）。

## PostgreSQL 参数（4C / 4GB，写多）

在 `docker-compose.yml` 的 postgres `command` 里以 `-c` 传入，改完 `up -d` 生效：

| 参数 | 值 | 为什么 |
|---|---|---|
| `shared_buffers` | 512MB | 4G 机器上再大就会挤掉其它站点；PG 建议 25% |
| `effective_cache_size` | 1536MB | 告诉优化器系统缓存大概多少 |
| `work_mem` | 16MB（单会话默认 8MB，见 `db/base.py`） | 排序/哈希上限 |
| `maintenance_work_mem` | 128MB | VACUUM / 建索引更快 |
| `max_wal_size` / `min_wal_size` | 2GB / 256MB | 减少 checkpoint 抖动 |
| `checkpoint_timeout` | 15min | 同上 |
| `wal_compression` | on | WAL 更小，省 IO |
| `commit_delay` / `commit_siblings` | 2000µs / 5 | 并发提交合并 fsync |
| `autovacuum_naptime` | 30s | 高频写入表需要更勤的清理 |
| `autovacuum_vacuum_scale_factor` | 0.05 | 20% → 5% 死元组就触发 |
| `autovacuum_analyze_scale_factor` | 0.02 | 统计信息更及时，避免走错计划 |
| `random_page_cost` / `effective_io_concurrency` | 1.1 / 200 | SSD |
| `log_min_duration_statement` | 500 | 慢查询留痕 |
| `log_autovacuum_min_duration` | 1000 | 看 autovacuum 有没有拖后腿 |

本机 Windows 上装的是原生 PG 16，同样可以用 `ALTER SYSTEM` 套这套参数（不在仓库里改本机配置）。

## 观测

```sql
-- 谁是慢查询（需要 shared_preload_libraries=pg_stat_statements）
SELECT calls, round(mean_exec_time::numeric, 2) AS ms, query
  FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 10;

-- 表大小与膨胀
SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) AS total,
       n_live_tup, n_dead_tup
  FROM pg_stat_user_tables ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;

-- 写入速率（每秒插入/更新/删除）
SELECT sum(n_tup_ins + n_tup_upd + n_tup_del) AS total_tuples FROM pg_stat_user_tables;
```

应用侧：`DB_SLOW_QUERY_MS`（默认 500）以上会打日志；日志里搜「慢查询」即可。

## 备份

```bash
# 每天一次，保留 7 份（放 cron / systemd timer）
sudo docker exec ypt-postgres pg_dump -U ypt -Fc ypt \
  | gzip > /srv/qqbot/backup-$(date +%F).dump.gz
find /srv/qqbot -name 'backup-*.dump.gz' -mtime +7 -delete
```

`-Fc` 是自定义格式，恢复用 `pg_restore`（比纯 SQL 快，且能选择性恢复单表）。
真要能「丢机器不丢数据」，把 dump 同步到另一台机器或对象存储——**这是唯一值得花钱的地方**。

## 什么时候该上分区 / 读副本

触发条件（任一）：

- `bot_events` 单表 > 3000 万行或 > 15 GB；
- 写入 TPS 稳定 > 300，且 `commit_delay` 与索引瘦身都做过；
- 单条「消息记录」翻页开始出现 > 200ms。

分区步骤（`bot_events` 为例，届时按此执行）：

```sql
-- 1. 新表按月分区，主键必须是 (id, created_at)
CREATE TABLE bot_events_new (LIKE bot_events INCLUDING DEFAULTS)
  PARTITION BY RANGE (created_at);
ALTER TABLE bot_events_new ADD PRIMARY KEY (id, created_at);
-- 2. 建 2026_12、2027_01 … 的月分区
CREATE TABLE bot_events_2026_12 PARTITION OF bot_events_new
  FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');
-- 3. 迁移数据 + 改名（业务低峰 + 停写窗口）
-- 4. 清理改成 DROP PARTITION（秒级，元数据操作）
```

**代价**：`session.get(BotEvent, id)` 会失效（主键变成复合键），仓库里 30 处按 id 取事件的代码
要改成 `(id, created_at)`；`plans` 里要预建下个月分区。
所以这一步不在现在做——用 BRIN + 保留策略把 3000 万行的期限推到一年以后。

## 脚本与测试里的事件循环（换 PG 才暴露的坑）

`asyncio.run()` 每次都新建并关闭一个事件循环，而 **asyncpg 的连接绑定在创建它的事件循环上**。
测试脚本里常见的写法是：

```python
asyncio.run(promote("admin"))      # 第一次：池里留下连接
asyncio.run(publish_plugin(1))     # 第二次：复用上一轮的连接 → transport 已属于死循环
```

Windows 上的表现是 `AttributeError: 'NoneType' object has no attribute 'send'`，
Linux 上是 `RuntimeError: Event loop is closed`。SQLite 时代靠 aiosqlite 的线程模型侥幸没暴露。

**正确写法**：用 `app.db.base.run_db(coro)`，它跑完会 `engine.dispose()`：

```python
from app.db.base import run_db
run_db(promote("admin"))
```

`tests/` 下所有需要直连库的脚本已经统一改成 `run_db`；新增脚本请照做。

## 迁移记录：SQLite → PostgreSQL

| 改动 | 位置 |
|---|---|
| `DATABASE_URL` 只接受 `postgresql+asyncpg://`，否则启动即报错 | `core/config.py::_require_postgres` |
| 删掉 sqlite 分支（PRAGMA、connect_args、方言判断） | `db/base.py`、`db/migrate.py`、`db/upsert.py` |
| `upsert` 直接使用 PG 的 `ON CONFLICT` | `db/upsert.py` |
| `.env.local` 不再提供 SQLite 覆盖 | `backend/.env.local` |
| 本地 `bot_saas.db*` 归档后删除 | `backend/bot_saas.db.archived-sqlite` |
| 依赖里移除 `aiosqlite` | `requirements.txt` |
| 本机开发库：`ypt/ypt@127.0.0.1:5432/ypt` | `backend/.env` |
