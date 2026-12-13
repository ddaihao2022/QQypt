"""日志归档的**兼容入口**。

真正的实现已经收敛到 ``app.services.retention``（按表分天保留 + 每天自动跑）。
这个文件保留下来，是因为部署脚本/文档里可能还写着：

    python -m app.scripts.archive_logs --days 90 --dry-run

它现在只是把「保留天数」逐个表传给 retention，行为与在线任务完全一致，
避免两份实现各说各话（旧实现里的 ``open_api_logs`` / ``plugin_logs`` 表根本不存在）。

**财务数据（ledger / orders）永不自动删除**——retention 的清理清单里没有它们。
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time

from app.services import retention

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("archive_logs")

KEEP_FOREVER = ("ledger", "orders", "users", "bots", "plugins")


async def main(days: int, dry_run: bool) -> int:
    """把所有日志表统一按 ``days`` 天清理。"""
    started = time.time()
    total = 0
    for table in retention.TABLES:
        try:
            result = await retention.prune_table(table, days, dry_run=dry_run)
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其它表
            logger.error("%s 清理失败：%s", table, exc)
            continue
        if result.deleted:
            logger.info(
                "%s %s %d 行（早于 %s）",
                table,
                "将删除" if dry_run else "已删除",
                result.deleted,
                result.cutoff,
            )
        total += result.deleted

    logger.info(
        "全部完成，共 %s 行，耗时 %.1fs。财务表 %s 未动。",
        "将清理" if dry_run else "已清理",
        total,
        time.time() - started,
        ", ".join(KEEP_FOREVER),
    )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="清理历史运行日志（不动财务数据）")
    parser.add_argument("--days", type=int, default=90, help="保留天数，默认 90")
    parser.add_argument(
        "--batch",
        type=int,
        default=0,
        help="已废弃：批大小改由 RETENTION_BATCH_SIZE 控制",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计不删除")
    args = parser.parse_args()

    if args.batch:
        logger.info("--batch 已废弃，请用环境变量 RETENTION_BATCH_SIZE 调整")
    sys.exit(asyncio.run(main(args.days, args.dry_run)))
