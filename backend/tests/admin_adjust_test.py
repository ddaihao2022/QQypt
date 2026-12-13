"""管理员调整额度的自测：钱包 / AI 额度 / 机器人消息额度。

重点在边界：
- 三种 scope 各自的计价单位和流水；
- 扣减不能扣成负数，也不能把消息额度扣成 0（0 在系统里表示「不限」）。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import delete

from app.api.v1.endpoints.billing import adjust_balance
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AIUsageLog
from app.models.billing import Ledger, Order
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.billing import AdjustIn
from app.services import ai_credits

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


async def expect_http(coro, code: int) -> tuple[bool, str]:
    try:
        await coro
        return False, "没有抛异常"
    except HTTPException as exc:
        return exc.status_code == code, f"{exc.status_code} {exc.detail}"


async def main() -> None:
    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        admin = User(
            username=f"adjadmin_{stamp}",
            email=f"adjadmin_{stamp}@example.com",
            password_hash="x",
            role=UserRole.ADMIN,
            is_active=True,
            balance=0.0,
        )
        user = User(
            username=f"adjuser_{stamp}",
            email=f"adjuser_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add_all([admin, user])
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"adjbot_{stamp}",
            bot_secret="enc:test",
            bot_name="额度测试机",
            quota=10000,
            quota_used=300,
        )
        db.add(bot)
        await db.flush()

        try:
            # ---------------------------------------------- 钱包
            print("[1] 钱包余额")
            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, amount=100, scope="balance", description="测试加钱"),
                current_user=admin,
                db=db,
            )
            check("加钱成功", r["ok"] and r["scope"] == "balance")
            await db.refresh(user)
            check("余额 100", round(float(user.balance), 2) == 100.0, str(user.balance))

            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, amount=-40, scope="balance", description="测试扣钱"),
                current_user=admin,
                db=db,
            )
            await db.refresh(user)
            check("扣钱后余额 60", round(float(user.balance), 2) == 60.0, str(user.balance))

            ok, detail = await expect_http(
                adjust_balance(
                    payload=AdjustIn(user_id=user.id, amount=-9999, scope="balance"),
                    current_user=admin,
                    db=db,
                ),
                400,
            )
            check("超额扣款被拒", ok, detail)

            # ---------------------------------------------- AI 额度
            print("\n[2] AI 额度")
            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, amount=1_000_000, scope="ai", description="测试加 AI"),
                current_user=admin,
                db=db,
            )
            check("加 AI 额度成功", r["scope"] == "ai" and r["ai_balance"] == 1_000_000, str(r))
            check("提示里有数字", "1,000,000" in r["message"], r["message"])

            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, amount=-400_000, scope="ai", description="测试扣 AI"),
                current_user=admin,
                db=db,
            )
            check("扣 AI 后剩 60 万", r["ai_balance"] == 600_000, str(r["ai_balance"]))

            ok, detail = await expect_http(
                adjust_balance(
                    payload=AdjustIn(user_id=user.id, amount=-9_999_999, scope="ai"),
                    current_user=admin,
                    db=db,
                ),
                400,
            )
            check("AI 超额扣减被拒且提示余额", ok and "额度" in detail, detail)

            await db.flush()
            logs = [l for l in (await db.execute(
                __import__("sqlalchemy").select(AICreditLog).where(AICreditLog.user_id == user.id)
            )).scalars().all()]
            check("AI 流水 2 条", len(logs) == 2, f"实际 {len(logs)}")
            check("流水 kind=adjust", all(l.kind == "adjust" for l in logs), str([l.kind for l in logs]))

            # ---------------------------------------------- 消息额度
            print("\n[3] 机器人消息额度")
            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, bot_id=bot.id, amount=5000, scope="quota"),
                current_user=admin,
                db=db,
            )
            await db.refresh(bot)
            check("加 5000 条", r["quota"] == 15000 and bot.quota == 15000, str(r))

            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, bot_id=bot.id, amount=-14000, scope="quota"),
                current_user=admin,
                db=db,
            )
            await db.refresh(bot)
            check("扣到 1000 条", bot.quota == 1000, str(bot.quota))
            check("已用量没被动过", bot.quota_used == 300, str(bot.quota_used))

            r = await adjust_balance(
                payload=AdjustIn(user_id=user.id, bot_id=bot.id, amount=-5000, scope="quota"),
                current_user=admin,
                db=db,
            )
            await db.refresh(bot)
            check(
                "★ 扣穿时不会变成 0（0 表示不限）",
                bot.quota > 0,
                f"quota={bot.quota}",
            )
            check("留在「刚好用尽」= 已用+1", bot.quota == bot.quota_used + 1, f"{bot.quota} vs {bot.quota_used}")

            ok, detail = await expect_http(
                adjust_balance(
                    payload=AdjustIn(user_id=user.id, amount=100, scope="quota"),
                    current_user=admin,
                    db=db,
                ),
                400,
            )
            check("不指定机器人被拒", ok, detail)

            # ---------------------------------------------- 其它
            print("\n[4] 边界")
            ok, detail = await expect_http(
                adjust_balance(
                    payload=AdjustIn(user_id=user.id, amount=0, scope="ai"),
                    current_user=admin,
                    db=db,
                ),
                400,
            )
            check("调整 0 被拒", ok, detail)

            ok, detail = await expect_http(
                adjust_balance(
                    payload=AdjustIn(user_id=999999, amount=10, scope="balance"),
                    current_user=admin,
                    db=db,
                ),
                404,
            )
            check("用户不存在返回 404", ok, detail)

        finally:
            for sql in (
                delete(AIUsageLog).where(AIUsageLog.user_id == user.id),
                delete(AICreditLog).where(AICreditLog.user_id == user.id),
                delete(Ledger).where(Ledger.user_id == user.id),
                delete(Order).where(Order.user_id == user.id),
                delete(Bot).where(Bot.id == bot.id),
                delete(User).where(User.id.in_([user.id, admin.id])),
            ):
                await db.execute(sql)
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
