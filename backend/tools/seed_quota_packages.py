"""写入「机器人专属」与「账户共享」两套配额包（幂等，按名字去重）。

为什么要有这个脚本
------------------
配额包是运营配置，不是代码常量；但一套「能直接卖」的初始商品表总得有人建。
本脚本按「同一额度下，账户共享包比专属包贵约 20%」这条规则一次写齐六档，
价格与理由写在 ``docs/PRICING.md``，改价请直接改脚本里的常量再重跑。

用法（在 backend 目录）：

    python tools/seed_quota_packages.py            # 只打印将要写入的内容
    python tools/seed_quota_packages.py --apply    # 真的写库

名字已存在就跳过，所以重复跑不会产生重复商品，也不会覆盖你手工改过的价格。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.billing import QuotaPackage  # noqa: E402

#: 专属包的基准价（名称后缀, 条数, 元, 天数）；账户共享包 = 专属价 × 1.2（灵活度溢价）
BOT_TIERS: list[tuple[str, int, float, int]] = [
    ("1 千条", 1_000, 4.0, 30),
    ("5 千条", 5_000, 16.0, 30),
    ("1 万条", 10_000, 30.0, 30),
    ("5 万条", 50_000, 120.0, 30),
    ("20 万条", 200_000, 400.0, 30),
    ("100 万条", 1_000_000, 1_600.0, 30),
]

#: 账户共享包的展示天数给足（额度有效期跟着订阅走，不按天回收，见 docs/ACCOUNT_QUOTA.md）
ACCOUNT_DAYS = 3650


def build_rows() -> list[dict]:
    rows: list[dict] = []

    # 账户共享包排前面：更灵活、更贵，先让用户看见
    for idx, (suffix, messages, price, _days) in enumerate(BOT_TIERS, start=1):
        account_price = round(price * 1.2)
        rows.append(
            {
                "name": f"账户共享 · {suffix}",
                "scope": "account",
                "messages": messages,
                "price": float(account_price),
                "days": ACCOUNT_DAYS,
                "description": "该账户下所有机器人共用；专属额度不够时自动使用，不重复扣费",
                "sort_order": idx * 10,
            }
        )

    for idx, (suffix, messages, price, days) in enumerate(BOT_TIERS, start=1):
        rows.append(
            {
                "name": f"机器人专属 · {suffix}",
                "scope": "bot",
                "messages": messages,
                "price": float(price),
                "days": days,
                "description": "只加到下单时指定的那台机器人",
                "sort_order": 100 + idx * 10,
            }
        )

    return rows


def _parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="写入机器人专属 / 账户共享配额包")
    p.add_argument("--apply", action="store_true", help="真的写库（默认只打印）")
    return p.parse_args()


async def _run(apply: bool) -> int:
    rows = build_rows()
    added = 0
    async with AsyncSessionLocal() as session:
        existing = {
            name
            for (name,) in (
                await session.execute(select(QuotaPackage.name))
            ).all()
        }
        for row in rows:
            mark = "跳过（已存在）" if row["name"] in existing else "写入"
            print(
                f"  [{mark}] {row['scope']:>7} · {row['name']} · "
                f"{row['messages']:,} 条 · {row['price']:.2f} 元"
            )
            if row["name"] in existing or not apply:
                continue
            session.add(QuotaPackage(enabled=True, **row))
            added += 1
        if apply:
            await session.commit()
    if not apply:
        print("\n（这是预览。确认无误后加 --apply 真正写库）")
        return 0
    print(f"\n完成：新增 {added} 个配额包")
    return 0


def main() -> int:
    args = _parse()
    return asyncio.run(_run(args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
