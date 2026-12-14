"""把「自然月用量」并入「订阅周期用量」，用于额度口径切换的那一次迁移。

背景：额度周期从「自然月」改成「跟着订阅走」之后，订阅用户的发送量记在
``S%y%m%d`` 这类周期键上，原来的 ``YYYY-MM`` 行不再被读取——用户会看到
「本期已发」突然变 0。本脚本把当前自然月的用量**拷贝**到当前周期行，
让切换当天的数字保持连续（旧行保留，不删）。

幂等：目标周期行已经有 ``sent``（>= 源值）就跳过；重复跑不会翻倍。
只处理「有有效订阅」的用户，免费版用户本来就是自然月，不受影响。

用法（backend 目录）：

    python tools/migrate_usage_to_period.py            # 只打印计划
    python tools/migrate_usage_to_period.py --apply    # 真的写库

生产（容器内）：

    sudo docker cp tools/migrate_usage_to_period.py ypt-backend:/tmp/
    sudo docker exec -w /app ypt-backend python /tmp/migrate_usage_to_period.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.dialects.postgresql import insert as pg_insert  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.plan import UsageMonth  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import plans as plan_service  # noqa: E402


def _parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="把自然月用量并入订阅周期用量")
    p.add_argument("--apply", action="store_true", help="真的写库（默认只打印）")
    return p.parse_args()


async def _run(apply: bool) -> int:
    moved = skipped = 0
    async with AsyncSessionLocal() as session:
        users = (await session.execute(select(User))).scalars().all()
        for user in users:
            period = await plan_service.current_period(session, user.id)
            if period["kind"] != "subscription":
                continue  # 免费版就是自然月，不用搬

            # 周期可能跨月（如 11-20 ~ 12-19），要把落在窗口里的**所有自然月行**加起来，
            # 只取「周期起点所在的那个月」会漏掉后半段。
            months: list[str] = []
            cursor = period["start"].replace(day=1)
            while cursor < period["end"]:
                months.append(plan_service.month_key(cursor))
                cursor = (cursor + timedelta(days=32)).replace(day=1)

            sent = received = 0
            found: list[str] = []
            for key in months:
                row = await plan_service.usage_row(session, user.id, key)
                if row is None:
                    continue
                if (row.sent or 0) or (row.received or 0):
                    found.append(key)
                sent += int(row.sent or 0)
                received += int(row.received or 0)

            if not found:
                continue

            cycle_row = await plan_service.usage_row(session, user.id, period["key"])
            if cycle_row is not None and int(cycle_row.sent or 0) >= sent:
                skipped += 1
                print(
                    f"  跳过 user={user.id} {user.username}：周期 {period['key']} "
                    f"已有 sent={int(cycle_row.sent or 0)} ≥ 自然月合计 {sent}"
                )
                continue

            print(
                f"  {'写入' if apply else '将写入'} user={user.id} {user.username}："
                f"{'+'.join(found)}（sent={sent}, received={received}）→ "
                f"周期 {period['key']}（{period['label']}）"
            )
            if not apply:
                moved += 1
                continue

            stmt = pg_insert(UsageMonth).values(
                user_id=user.id, month=period["key"], sent=sent, received=received
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_usage_user_month",
                set_={"sent": sent, "received": received},
            )
            await session.execute(stmt)
            moved += 1

        if apply:
            await session.commit()

    print(f"\n{'已迁移' if apply else '待迁移'} {moved} 个用户，跳过 {skipped} 个")
    if not apply:
        print("（这是预览。确认无误后加 --apply 真正写库）")
    return 0


def main() -> int:
    args = _parse()
    return asyncio.run(_run(args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
