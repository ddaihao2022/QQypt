"""写入三档代理等级（幂等，按名字去重）。

价格与分成的依据写在 docs/AGENT.md：铜 9.5 折/12%、银 9 折/20%、金 8.5 折/30%。
折扣是「代理自己下单时的价格」，分成是「他名下用户下单时他拿的比例」。

用法（backend 目录）：

    python tools/seed_agent_levels.py            # 只打印
    python tools/seed_agent_levels.py --apply    # 真的写库
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.agent import AgentLevel  # noqa: E402

LEVELS: list[dict] = [
    {
        "name": "铜牌代理",
        "discount": 0.95,
        "price": 99.0,
        "commission_rate": 0.12,
        "priority": 10,
    },
    {
        "name": "银牌代理",
        "discount": 0.90,
        "price": 299.0,
        "commission_rate": 0.20,
        "priority": 20,
    },
    {
        "name": "金牌代理",
        "discount": 0.85,
        "price": 699.0,
        "commission_rate": 0.30,
        "priority": 30,
    },
]


def _parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="写入代理等级")
    p.add_argument("--apply", action="store_true", help="真的写库（默认只打印）")
    return p.parse_args()


async def _run(apply: bool) -> int:
    added = 0
    async with AsyncSessionLocal() as s:
        existing = {name for (name,) in (await s.execute(select(AgentLevel.name))).all()}
        for row in LEVELS:
            mark = "跳过（已存在）" if row["name"] in existing else "写入"
            print(
                f"  [{mark}] {row['name']}：{row['discount'] * 10:.1f} 折 · "
                f"{row['price']:.0f} 元 · 分成 {row['commission_rate'] * 100:.0f}%"
            )
            if row["name"] in existing or not apply:
                continue
            s.add(AgentLevel(enabled=True, **row))
            added += 1
        if apply:
            await s.commit()
    if not apply:
        print("\n（这是预览。确认无误后加 --apply 真正写库）")
        return 0
    print(f"\n完成：新增 {added} 个代理等级")
    return 0


def main() -> int:
    return asyncio.run(_run(_parse().apply))


if __name__ == "__main__":
    raise SystemExit(main())
