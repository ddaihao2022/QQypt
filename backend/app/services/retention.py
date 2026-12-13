"""老数据清理（保留策略）。

为什么需要它
------------
``bot_events`` / ``send_logs`` / ``openapi_logs`` 这类 append-only 表，
上线后每天会按消息量线性增长。放在同一台 4C4G 的机器上，不加约束的后果是：
索引变大 → 写入变慢 → autovacuum 越来越吃力 → 磁盘被日志吃满。

策略（不需要分区表也能撑住早期体量）
------------------------------------
* **按天保留**：每张表一个保留天数（``RETENTION_*_DAYS``），0 表示不清理；
* **小批量删**：每批 ``RETENTION_BATCH_SIZE`` 行，避免一个长事务锁表/拖慢 autovacuum；
* **每天一次**：只在本地时间 ``RETENTION_HOUR_LOCAL`` 点跑，扫到就执行；
* **可手动跑**：``python -m app.services.retention --dry-run`` 先看会删多少。

真到单表上亿行再上分区（见 docs/DB.md 的「什么时候该分区」），
届时这里的 DELETE 换成 DROP PARTITION 即可，调用方不用改。
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.config import settings
from app.db.base import AsyncSessionLocal

logger = logging.getLogger(__name__)

#: 表 → (保留天数配置字段名, 是否有 created_at 索引)
TABLES: dict[str, str] = {
    "bot_events": "RETENTION_EVENTS_DAYS",
    "send_logs": "RETENTION_SEND_LOGS_DAYS",
    "openapi_logs": "RETENTION_OPENAPI_LOGS_DAYS",
    "login_logs": "RETENTION_LOGIN_LOGS_DAYS",
    "global_logs": "RETENTION_GLOBAL_LOGS_DAYS",
    # 验证码表也是只增不减：过期即无用，留 7 天足够排障
    "email_codes": "RETENTION_EMAIL_CODES_DAYS",
}

#: 单轮最多删行数，防止第一次跑就把磁盘 IO 占满
MAX_ROWS_PER_RUN = 500_000
#: 每批之间让出事件循环的时间（秒）
BATCH_PAUSE = 0.05


@dataclass
class TableResult:
    table: str
    days: int
    cutoff: str
    deleted: int
    capped: bool = False


async def _count_before(session, table: str, cutoff: datetime) -> int:
    try:
        value = await session.scalar(
            text(f'SELECT count(*) FROM "{table}" WHERE created_at < :cutoff'),
            {"cutoff": cutoff},
        )
        return int(value or 0)
    except Exception:  # noqa: BLE001 - 表不存在（旧库/精简部署）就跳过
        return -1


async def _delete_batch(session, table: str, cutoff: datetime, limit: int) -> int:
    """删一批。用 id 子查询而不是 DELETE ... LIMIT（PG 不支持后者）。"""
    result = await session.execute(
        text(
            f'DELETE FROM "{table}" WHERE id IN ('
            f'  SELECT id FROM "{table}" WHERE created_at < :cutoff LIMIT :limit'
            ")"
        ),
        {"cutoff": cutoff, "limit": limit},
    )
    return int(result.rowcount or 0)


async def prune_table(table: str, days: int, *, dry_run: bool = False) -> TableResult:
    """清一张表。days<=0 表示不清理。"""
    cutoff = datetime.utcnow() - timedelta(days=max(1, days))
    stamp = cutoff.isoformat(sep=" ", timespec="seconds")

    async with AsyncSessionLocal() as session:
        pending = await _count_before(session, table, cutoff)
        if pending <= 0:
            return TableResult(table=table, days=days, cutoff=stamp, deleted=0)

        if dry_run:
            return TableResult(table=table, days=days, cutoff=stamp, deleted=pending)

        deleted = 0
        capped = False
        while deleted < MAX_ROWS_PER_RUN:
            batch = min(settings.RETENTION_BATCH_SIZE, MAX_ROWS_PER_RUN - deleted)
            rows = await _delete_batch(session, table, cutoff, batch)
            await session.commit()
            if rows <= 0:
                break
            deleted += rows
            if rows < batch:
                break
            await asyncio.sleep(BATCH_PAUSE)
        else:
            capped = True

        return TableResult(
            table=table, days=days, cutoff=stamp, deleted=deleted, capped=capped
        )


async def run_once(*, dry_run: bool = False) -> list[TableResult]:
    """按配置逐表清理，返回每张表的结果。"""
    results: list[TableResult] = []
    for table, field in TABLES.items():
        days = int(getattr(settings, field, 0) or 0)
        if days <= 0:
            logger.debug("跳过 %s：%s=0（不清理）", table, field)
            continue
        try:
            result = await prune_table(table, days, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其它表
            logger.warning("清理 %s 失败：%s", table, exc)
            continue
        if result.deleted:
            logger.info(
                "%s %s：截至 %s 清理 %d 行%s",
                table,
                "将清理" if dry_run else "已清理",
                result.cutoff,
                result.deleted,
                "（达到单轮上限，下次继续）" if result.capped else "",
            )
        results.append(result)
    return results


# ---------------------------------------------------------------- 常驻任务

_task: asyncio.Task | None = None
_last_run_day: str | None = None


def _should_run(now: datetime | None = None) -> bool:
    """每天到点跑一次：小时对得上且今天还没跑过。"""
    if not settings.RETENTION_ENABLED:
        return False
    now = now or datetime.now()
    if now.hour != settings.RETENTION_HOUR_LOCAL:
        return False
    return _last_run_day != now.strftime("%Y-%m-%d")


async def _loop() -> None:
    global _last_run_day
    logger.info(
        "数据清理任务已启动：每天 %02d:00 检查（事件 %d 天 / 发送 %d 天 / 开放接口 %d 天）",
        settings.RETENTION_HOUR_LOCAL,
        settings.RETENTION_EVENTS_DAYS,
        settings.RETENTION_SEND_LOGS_DAYS,
        settings.RETENTION_OPENAPI_LOGS_DAYS,
    )
    while True:
        try:
            if _should_run():
                _last_run_day = datetime.now().strftime("%Y-%m-%d")
                results = await run_once()
                total = sum(r.deleted for r in results)
                logger.info("数据清理完成，共删除 %d 行", total)
                await asyncio.sleep(3600)  # 本轮跑完多歇一会儿
                continue
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 循环不能死
            logger.exception("数据清理出错，10 分钟后重试")
            await asyncio.sleep(600)
            continue
        await asyncio.sleep(300)


async def start_retention() -> None:
    global _task
    if not settings.RETENTION_ENABLED:
        logger.info("数据清理已关闭（RETENTION_ENABLED=false）")
        return
    if _task is not None and not _task.done():
        return
    _task = asyncio.create_task(_loop(), name="log-retention")


async def stop_retention() -> None:
    global _task
    task, _task = _task, None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------- CLI

def _print(results: list[TableResult], dry_run: bool) -> None:
    if not results:
        print("没有需要清理的表（保留天数都是 0 或表为空）")
        return
    print(f"{'表':<18}{'保留':>6}{'截止时间':>22}{'行数':>10}")
    for r in results:
        print(f"{r.table:<18}{r.days:>5}天{r.cutoff:>22}{r.deleted:>10}")
    print(("将清理" if dry_run else "已清理") + f" 共 {sum(r.deleted for r in results)} 行")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按保留天数清理老数据")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不删除")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    _print(asyncio.run(run_once(dry_run=args.dry_run)), args.dry_run)
