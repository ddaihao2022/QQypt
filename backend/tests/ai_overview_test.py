"""验证 /ai/overview 的数据组装（直接调函数，不走 HTTP 鉴权）。

这个接口上一版漏了 `datetime` / `text` 两个 import，上线后 500。
本地补一个用例，保证同样的错不会再犯。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete

from app.api.v1.endpoints.ai_chat import get_overview
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AIUsageLog, BotAIConfig
from app.models.bot import Bot
from app.models.user import User, UserRole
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


async def main() -> None:
    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aiov_{stamp}",
            email=f"aiov_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add(user)
        await db.flush()

        print("[1] 没有机器人")
        data = await get_overview(user=user, db=db)
        check("返回 account", isinstance(data.get("account"), dict))
        check("bots 是空列表", data.get("bots") == [], str(data.get("bots")))

        print("\n[2] 有机器人 + 已配 AI")
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aiov_{stamp}",
            bot_secret="enc:test",
            bot_name="总览测试机器人",
            remark="总览测试",
        )
        db.add(bot)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            model_code="deepseek-v4.1-flash",
            context_turns=4,
        )
        db.add(cfg)

        await ai_credits.grant(db, user.id, 5000, description="测试")
        ai_credits.log_usage(
            db,
            user_id=user.id,
            bot_id=bot.id,
            event_id="evt-1",
            scene="group",
            model_code="deepseek-v4.1-flash",
            tokens_in=100,
            tokens_out=50,
            cost_tokens=250,
            latency_ms=900,
            ok=True,
            asker="u1",
        )
        await db.commit()

        try:
            data = await get_overview(user=user, db=db)
            bots = data.get("bots") or []
            check("返回 1 台机器人", len(bots) == 1, f"实际 {len(bots)}")
            if bots:
                row = bots[0]
                check("bot_id 正确", row.get("bot_id") == bot.id)
                check("name 用备注", row.get("name") == "总览测试", str(row.get("name")))
                check("enabled 为 True", row.get("enabled") is True)
                check("model_code 正确", row.get("model_code") == "deepseek-v4.1-flash")
                check("context_turns 正确", row.get("context_turns") == 4)
                check("本机消耗聚合正确", row.get("month_cost") == 250, str(row.get("month_cost")))
                check("本机调用次数正确", row.get("month_calls") == 1, str(row.get("month_calls")))

            acc = data.get("account") or {}
            check("账户余额 5000", acc.get("balance") == 5000, str(acc.get("balance")))
            check("账户本月消耗 250", acc.get("month_cost") == 250, str(acc.get("month_cost")))
        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 44}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
