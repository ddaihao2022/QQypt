"""流式输出自测（打真实上游，会花掉几百 token）。

验证三件事：
1. SSE 解析能逐块拿到增量（chunk 数 > 1，不是一次性吐完）；
2. done 事件带回 usage；
3. 拼起来的全文与增量之和对得上。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AIModel, AIUsageLog, BotAIConfig
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import ai_gateway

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
        model = (
            await db.execute(
                select(AIModel).where(AIModel.enabled.is_(True), AIModel.api_key != "").limit(1)
            )
        ).scalar_one_or_none()
        if model is None:
            print("跳过：没有配好 Key 的模型")
            return

        user = User(
            username=f"aistream_{stamp}",
            email=f"aistream_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"aistream_{stamp}",
            bot_secret="enc:test",
            bot_name="流式测试机",
        )
        db.add(bot)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            ai_source="platform",
            model_code=model.code,
            system_prompt="你是客服助手，回答用三句话。",
            context_turns=0,
        )
        db.add(cfg)
        await db.commit()

        try:
            print(f"模型：{model.code}\n")
            print("[1] 增量收集")
            chunks: list[str] = []
            done = None
            error = None
            async for kind, data in ai_gateway.stream_preview(
                db, bot, "你们的服务支持哪些支付方式？用三句话回答。"
            ):
                if kind == "delta":
                    chunks.append(data)
                elif kind == "done":
                    done = data
                elif kind == "error":
                    error = data

            if error:
                check("没有报错", False, str(error))
            else:
                check("没有报错", True)
                check(f"分块到达（{len(chunks)} 块）", len(chunks) > 1, f"只有 {len(chunks)} 块")
                check("done 事件带回 usage", done is not None, "没有 done")

                if done:
                    tin, tout, full = done
                    joined = "".join(chunks).strip()
                    print(f"     全文：{full[:80]}…")
                    print(f"     tokens: in={tin} out={tout}")
                    check("tokens_in > 0", tin > 0, str(tin))
                    check("tokens_out > 0", tout > 0, str(tout))
                    check("增量拼接 == done 全文", joined == full, f"{len(joined)} vs {len(full)}")
                    check("正文非空", len(full) > 5, str(len(full)))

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
