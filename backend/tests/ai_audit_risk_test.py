"""AI 内容审计 + 风险控制自测。

三个必须成立的点：

1. **内容留得下来**：提问和回复都写进 ai_usage_logs，流式也一样；
2. **出站也要过敏感词**：入站过滤只管用户说什么，模型自己「说」出来的没人管才是漏洞；
3. **流式要边生成边拦**：等生成完再拦，半截违规内容早就发到用户屏幕上了。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

import app.services.ai_gateway as gw
from app.db.base import AsyncSessionLocal, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import AICreditLog, AIModel, AIUsageLog, BotAIConfig
from app.models.bot import Bot
from app.models.keyword import KeywordFilter, MatchType
from app.models.ops import GlobalFilter
from app.models.user import User, UserRole
from app.services import ai_credits
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
BAD_WORD = "违禁样本词"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def make_msg(bot_id: int, content: str = "你好") -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-{time.time_ns()}",
        event_type="C2C_MESSAGE_CREATE",
        scene="c2c",
        content=content,
        msg_id=f"mid-{time.time_ns()}",
        user_openid="u-audit",
    )


async def fake_complete(model, messages, cfg):
    """假上游：回复里故意带敏感词。"""
    return True, f"这个回答里有 {BAD_WORD} 出现在中间", 20, 30


async def fake_stream_complete(model, messages, cfg):
    for piece in ["先给个结论：", f"这里出现了{BAD_WORD}", "，后面继续。"]:
        yield ("delta", piece)
        await asyncio.sleep(0.02)
    yield ("done", (20, 30, f"先给个结论：这里出现了{BAD_WORD}，后面继续。"))


async def main() -> None:
    for ddl in await run_migrations(engine):
        print(f"[迁移] {ddl}")

    gw._complete = fake_complete
    gw.stream_complete = fake_stream_complete

    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        model = (
            await db.execute(
                select(AIModel).where(AIModel.enabled.is_(True)).limit(1)
            )
        ).scalar_one_or_none()
        if model is None:
            print("跳过：库里没有启用的模型")
            return

        user = User(
            username=f"aiaudit_{stamp}",
            email=f"aiaudit_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        bot = Bot(
            user_id=None,  # 先占位，flush 后回填
            bot_appid=f"aiaudit_{stamp}",
            bot_secret="enc:test",
            bot_name="审计测试机",
        )
        db.add(user)
        await db.flush()
        bot.user_id = user.id
        db.add(bot)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            ai_source="platform",
            model_code=model.code,
            system_prompt="你是客服",
            context_turns=0,
            blocked_text="抱歉，这个回答不便展示。",
        )
        db.add(cfg)

        # 平台级拦截词
        gfilter = GlobalFilter(word=BAD_WORD, action="block", enabled=True, note="审计测试")
        db.add(gfilter)
        await db.commit()

        try:
            await ai_credits.grant(db, user.id, 1_000_000, description="测试")
            await db.commit()
            gw.reset_runtime_state()

            print("\n[1] 一次性回复：内容入库 + 出站拦截")
            result = await gw.answer(db, bot, make_msg(bot.id, "请介绍一下"))
            await db.commit()
            check("返回兜底话术", result is not None and result[1] == cfg.blocked_text, str(result))

            await db.flush()
            logs = (
                await db.execute(
                    select(AIUsageLog).where(AIUsageLog.bot_id == bot.id).order_by(AIUsageLog.id)
                )
            ).scalars().all()
            check("写了 1 条审计", len(logs) == 1, f"实际 {len(logs)}")
            if logs:
                row = logs[0]
                check("记了提问", row.question == "请介绍一下", str(row.question))
                check("记了回复（是兜底话术，不是原文）", row.answer == cfg.blocked_text, str(row.answer))
                check("risk_level=blocked", row.risk_level == "blocked", str(row.risk_level))
                check("risk_reason 指出了词", BAD_WORD in (row.risk_reason or ""), str(row.risk_reason))
                check("标记非流式", row.streamed is False)

            print("\n[2] 流式回复：边生成边拦")
            gw.reset_runtime_state()
            events: list[str] = []
            deltas = 0
            async for kind, data in gw.stream_answer(db, bot, make_msg(bot.id, "再来一次")):
                events.append(kind)
                if kind == "delta":
                    deltas += 1
            await db.commit()

            check("出现了 blocked 事件", "blocked" in events, str(events))
            check("没有产出 done（被中断了）", "done" not in events, str(events))
            check("只吐出了命中前的那一块", deltas <= 1, f"实际 {deltas} 块")

            await db.flush()
            rows = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc())
                )
            ).scalars().all()
            latest = rows[0]
            check("流式也写了审计", latest is not None)
            check("标记 streamed=True", latest.streamed is True, str(latest.streamed))
            check("risk_level=blocked", latest.risk_level == "blocked", str(latest.risk_level))
            check("记下了已生成的内容（审计用）", BAD_WORD in (latest.answer or ""), str(latest.answer))
            check(
                "★ 拦截也正常扣费（token 已经烧了）",
                latest.cost_tokens > 0,
                str(latest.cost_tokens),
            )
            check(
                "按已生成内容估算 tokens",
                latest.tokens_in > 0 and latest.tokens_out > 0,
                f"in={latest.tokens_in} out={latest.tokens_out}",
            )

            print("\n[3] 干净内容：正常放行并留全文")
            gfilter.enabled = False
            await db.commit()
            gw.reset_runtime_state()
            result = await gw.answer(db, bot, make_msg(bot.id, "正常问题"))
            await db.commit()
            check("正常返回", result is not None and len(result[1]) > 5, str(result))

            await db.flush()
            last = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc()).limit(1)
                )
            ).scalar_one()
            check("risk_level=none", last.risk_level == "none", str(last.risk_level))
            check("全文入库", "违禁样本词" in (last.answer or ""), str(last.answer)[:40])
            check("扣了额度", last.cost_tokens > 0, str(last.cost_tokens))

            print("\n[4] 机器人级屏蔽词（替换而非拦截）")
            kf = KeywordFilter(
                bot_id=bot.id, word="中间", action="replace", replacement="***", enabled=True
            )
            db.add(kf)
            await db.commit()
            gw.reset_runtime_state()
            result = await gw.answer(db, bot, make_msg(bot.id, "再问一次"))
            await db.commit()
            check("没有被拦死（仍返回内容）", result is not None and len(result[1]) > 5, str(result))
            await db.flush()
            last = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc()).limit(1)
                )
            ).scalar_one()
            check("risk_level=warn", last.risk_level == "warn", str(last.risk_level))
            check("内容被替换", "***" in (last.answer or ""), str(last.answer)[:40])
            check(
                "★ 替换后带安全提示尾巴",
                "安全策略" in (last.answer or ""),
                str(last.answer)[-40:],
            )
            await db.execute(delete(KeywordFilter).where(KeywordFilter.id == kf.id))

        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.bot_id == bot.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(GlobalFilter).where(GlobalFilter.id == gfilter.id))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
