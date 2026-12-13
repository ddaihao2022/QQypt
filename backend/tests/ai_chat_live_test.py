"""内置 AI 对话的**真实上游**联调。

和 mock 测试的区别：这个打真接口，会消耗几百 token（约 ¥0.001），
用来验证真实返回结构下的解析与计费——尤其是推理模型的 usage 字段。

没配 Key 时自动跳过，不会报错。

跑法：

    cd backend
    python tests/ai_chat_live_test.py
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
from app.services import ai_credits, ai_gateway
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
SKIP = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def make_msg(bot_id: int, content: str) -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"live-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"live-{time.time_ns()}",
        group_openid="group-live",
        user_openid="user-live",
        author_name="tester",
        raw={},
    )


async def main() -> None:
    global SKIP

    async with AsyncSessionLocal() as db:
        model = (
            await db.execute(
                select(AIModel)
                .where(AIModel.enabled.is_(True), AIModel.api_key != "")
                .order_by(AIModel.sort_order.asc(), AIModel.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if model is None:
            print("跳过：库里没有配好 Key 的启用模型。")
            print("      先跑 python tools/seed_ai.py --apply 并在 .env 里配 AI_UPSTREAM_API_KEY")
            return

        print(f"使用模型：{model.code} @ {model.base_url}")
        print(f"  max_tokens={model.max_tokens} timeout={model.timeout_seconds}s\n")

        stamp = int(time.time())
        user = User(
            username=f"ailive_{stamp}",
            email=f"ailive_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add(user)
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"ailive_{stamp}",
            bot_secret="enc:test",
            bot_name="联调机器人",
            remark="联调机器人",
        )
        db.add(bot)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            model_code=model.code,
            system_prompt="你是客服助手，回答简洁，先给结论再给要点。",
            knowledge="我们的支持渠道：群里 @ 客服、工单邮箱 support@example.com。",
            context_turns=2,
            max_tokens=model.max_tokens,
            per_user_daily=0,
            per_bot_minute=0,
        )
        db.add(cfg)
        await db.flush()

        try:
            await run(db, user, bot, cfg, model)
        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 52}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


async def run(db, user, bot, cfg: BotAIConfig, model: AIModel) -> None:
    ai_gateway.reset_runtime_state()
    await ai_credits.grant(db, user.id, 100_000, description="联调额度")
    await db.commit()

    print("[1] 真实调用")
    started = time.perf_counter()
    result = await ai_gateway.answer(db, bot, make_msg(bot.id, "你们的客服怎么联系？"))
    elapsed = int((time.perf_counter() - started) * 1000)
    await db.commit()

    check("拿到非空回复", result is not None and len(result[1]) > 5, str(result)[:120])
    print(f"     回复：{(result[1] if result else '')[:100]}")
    print(f"     耗时：{elapsed} ms")

    await db.flush()
    logs = (
        await db.execute(
            select(AIUsageLog)
            .where(AIUsageLog.bot_id == bot.id)
            .order_by(AIUsageLog.id.asc())
        )
    ).scalars().all()

    check("写了调用明细", len(logs) == 1, f"实际 {len(logs)}")
    if logs:
        row = logs[0]
        check("明细 ok=True", row.ok is True, str(row.error))
        check("tokens_in > 0", row.tokens_in > 0, str(row.tokens_in))
        check("tokens_out > 0", row.tokens_out > 0, str(row.tokens_out))
        expected = row.tokens_in + row.tokens_out * int(model.output_weight or 3)
        check("cost_tokens 与公式一致", row.cost_tokens == expected,
              f"{row.cost_tokens} vs {expected}")
        print(f"     token：in={row.tokens_in} out={row.tokens_out} "
              f"折合={row.cost_tokens}")

        balance = await ai_credits.balance_of(db, user.id)
        check("余额按折合扣减", balance == 100_000 - expected, f"余额 {balance}")

        # 换算真实成本，方便核对定价
        cost_yuan = row.tokens_in / 1_000_000 * 1.0 + row.tokens_out / 1_000_000 * 4.0
        per_million = (cost_yuan / row.cost_tokens * 1_000_000) if row.cost_tokens else 0
        print(f"     本次上游成本 ≈ ¥{cost_yuan:.6f}"
              f"（off_peak，in ¥1/M + out ¥4/M）")
        print(f"     成本 ≈ ¥{per_million:.2f} / 百万折合 token")

    print("\n[2] 第二轮（验证上下文真的带上了）")
    result2 = await ai_gateway.answer(db, bot, make_msg(bot.id, "刚才说的是什么？"))
    await db.commit()
    check("第二轮也有回复", result2 is not None and len(result2[1]) > 5, str(result2)[:100])

    history = ai_gateway._history_of(f"{bot.id}:group:user-live", 2)
    check("进程内已记住 2 轮", len(history) == 4, f"实际 {len(history)}")
    if len(history) >= 2:
        check("记住了第一轮提问", history[0].get("content") == "你们的客服怎么联系？",
              str(history[0].get("content"))[:40])

    total = (
        await db.execute(
            select(AIUsageLog).where(AIUsageLog.bot_id == bot.id)
        )
    ).scalars().all()
    check("累计 2 条调用明细", len(total) == 2, f"实际 {len(total)}")

    print("\n[3] 输出预算给小，验证新诊断")
    cfg.max_tokens = 64
    await db.flush()
    ai_gateway.reset_runtime_state()

    result3 = await ai_gateway.answer(db, bot, make_msg(bot.id, "介绍一下你们的服务。"))
    await db.commit()
    check("预算不足时不返回空串", result3 is not None and len(result3[1]) > 0, str(result3)[:80])

    await db.flush()
    latest = (
        await db.execute(
            select(AIUsageLog)
            .where(AIUsageLog.bot_id == bot.id)
            .order_by(AIUsageLog.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is not None:
        print(f"     明细：ok={latest.ok} error={latest.error}")
        if not latest.ok:
            check("错误信息说明了是推理吃光预算",
                  "推理" in (latest.error or "") or "reasoning" in (latest.error or ""),
                  str(latest.error))


if __name__ == "__main__":
    asyncio.run(main())
