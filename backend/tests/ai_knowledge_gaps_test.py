"""知识盲区雷达自测。

覆盖：
1. 服务层：miss/转人工记录、短窗口去重、空问题与非法来源、列表/聚合、状态更新与归属校验；
2. 回答链路：知识库 miss 记一条、普通回答不误记；显式关键词/AI 标记转人工各记一条；流式链路同样记录；
3. 查询接口：聚合+列表、按状态更新（仅本人可改）。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.api.v1.endpoints import handoff as handoff_api
from app.api.v1.endpoints import knowledge_gaps as kg_api
from app.core.config import settings
from app.core.crypto import encrypt_secret
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AIHandoffConfig,
    AIKnowledgeGap,
    AIUsageLog,
    BotAIConfig,
    TokenDanceAuthorization,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.ai_chat import AIHandoffUpdateIn, AIKnowledgeGapUpdateIn
from app.services import ai_credits, ai_gateway, ai_handoff, ai_knowledge_gaps
from app.services.dispatcher import IncomingMessage
from app.services.knowledge_rag import KnowledgeContext

PASS = 0
FAIL = 0
HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/knowledge-gaps-token"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def msg(bot_id: int, openid: str, content: str) -> IncomingMessage:
    eid = f"evt-gap-{time.time_ns()}"
    return IncomingMessage(
        bot_id=bot_id,
        event_id=eid,
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-{eid}",
        group_openid="group-gap",
        user_openid=openid,
        author_name="测试用户",
        raw={},
    )


async def gaps_for(db, bot_id: int) -> list[AIKnowledgeGap]:
    rows = (
        await db.execute(
            select(AIKnowledgeGap).where(AIKnowledgeGap.bot_id == bot_id).order_by(AIKnowledgeGap.id)
        )
    ).scalars().all()
    return list(rows)


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "knowledge_gaps" in ddl:
            print(f"[迁移] {ddl}")

    real_gw_complete = ai_gateway._complete
    real_gw_stream = ai_gateway.stream_complete
    real_schedule = ai_handoff.schedule_notification
    real_build_prompt = ai_gateway.build_system_prompt
    real_public = settings.PUBLIC_BASE_URL
    settings.PUBLIC_BASE_URL = "https://qbot.example.test"

    captured_payloads: list[dict] = []
    ai_handoff.schedule_notification = lambda payload: captured_payloads.append(payload)

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    async with AsyncSessionLocal() as db:
        user = User(username=f"gap_{tag}", email=f"gap_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
        db.add(user)
        await db.flush()
        user_id = user.id
        bot = Bot(user_id=user.id, bot_appid=f"gap_{tag}", bot_secret="enc:test", bot_name="知识盲区测试机")
        db.add(bot)
        await db.flush()
        bot_id = bot.id
        cfg = BotAIConfig(
            bot_id=bot.id, enabled=True, model_code="deepseek-v4.1-flash",
            system_prompt="你是客服助手", context_turns=0, per_bot_minute=0, per_user_daily=0,
        )
        db.add(cfg)
        db.add(TokenDanceAuthorization(
            user_id=user.id,
            api_key_encrypted=encrypt_secret("td_gap_test_key"),
            key_masked="td_g*********_key",
            status="connected",
            app_url=settings.TOKENDANCE_APP_URL,
        ))
        await db.commit()
        await db.refresh(cfg)

        try:
            print("\n[1] 服务层：记录、去重、空问题、非法来源")
            r = await ai_knowledge_gaps.record_miss(db, user_id=user.id, bot_id=bot.id, question="你们的退款政策是什么", kb_mode="miss")
            await db.flush()
            check("miss 记录落库，来源/kb_mode/状态正确", r is not None and r.source_reason == "miss" and r.kb_mode == "miss" and r.status == "open")
            dup = await ai_knowledge_gaps.record_miss(db, user_id=user.id, bot_id=bot.id, question="你们的退款政策是什么", kb_mode="miss")
            await db.flush()
            check("短窗口内同题同源去重，不新增记录", dup is None and len(await gaps_for(db, bot.id)) == 1)
            kw = await ai_knowledge_gaps.record_handoff(db, user_id=user.id, bot_id=bot.id, question="我要转人工", source_reason="handoff_keyword")
            ai_ = await ai_knowledge_gaps.record_handoff(db, user_id=user.id, bot_id=bot.id, question="订单异常", source_reason="handoff_ai")
            await db.flush()
            check("关键词与 AI 两种转人工来源各自落库", kw is not None and ai_ is not None and {g.source_reason for g in await gaps_for(db, bot.id)} == {"miss", "handoff_keyword", "handoff_ai"})
            check("空问题不记录", await ai_knowledge_gaps.record(db, user_id=user.id, bot_id=bot.id, question="   ", source_reason="miss") is None)
            bad = None
            try:
                await ai_knowledge_gaps.record(db, user_id=user.id, bot_id=bot.id, question="x", source_reason="nope")
            except ValueError as exc:
                bad = exc
            check("非法 source_reason 抛错", bad is not None)
            print("\n[2] 服务层：列表过滤、聚合、状态更新与归属校验")
            total, rows = await ai_knowledge_gaps.list_gaps(db, user_id=user.id, bot_id=bot.id)
            check("列表返回总数与按时间倒序的行", total == 3 and len(rows) == 3 and [r.id for r in rows] == sorted([r.id for r in rows], reverse=True))
            total_open, open_rows = await ai_knowledge_gaps.list_gaps(db, user_id=user.id, bot_id=bot.id, status="open")
            check("按 open 状态过滤", total_open == 3 and len(open_rows) == 3)
            total_res, res_rows = await ai_knowledge_gaps.list_gaps(db, user_id=user.id, bot_id=bot.id, status="resolved")
            check("按 resolved 状态过滤为空", total_res == 0 and res_rows == [])
            stats = await ai_knowledge_gaps.aggregate(db, user_id=user.id, bot_id=bot.id)
            check("聚合统计总数/状态/来源/机器人分布", stats["total"] == 3 and stats["open"] == 3 and stats["by_source"].get("miss") == 1 and stats["by_source"].get("handoff_keyword") == 1 and stats["by_source"].get("handoff_ai") == 1 and stats["by_bot"] == [{"bot_id": bot_id, "total": 3, "open": 3}], str(stats))

            target = (await gaps_for(db, bot.id))[0]
            updated = await ai_knowledge_gaps.update_status(db, gap_id=target.id, user_id=user.id, status="resolved", note="已补资料")
            await db.flush()
            check("状态更新写回 note 并刷新 updated_at", updated is not None and updated.status == "resolved" and updated.note == "已补资料" and updated.updated_at is not None)
            check("非本人不能更新该盲区", await ai_knowledge_gaps.update_status(db, gap_id=target.id, user_id=999999, status="ignored") is None)
            check("非法 status 抛错", await _expect_value_error(db, target.id, user_id, "bad_status"))

            print("\n[3] 查询接口：聚合+列表、状态更新")
            ep_list = await kg_api.list_knowledge_gaps(bot_id=bot.id, days=30, skip=0, limit=50, user=user, db=db)
            check("列表接口返回 stats/total/items 且带机器人名", ep_list["stats"]["total"] == 3 and ep_list["total"] == 3 and len(ep_list["items"]) == 3 and all(item["bot_name"] == "知识盲区测试机" for item in ep_list["items"]), str(ep_list)[:200])
            one = ep_list["items"][0]
            ep_upd = await kg_api.update_knowledge_gap(one["id"], AIKnowledgeGapUpdateIn(status="ignored", note="误报"), user=user, db=db)
            check("状态更新接口返回更新后的记录", ep_upd.status == "ignored" and ep_upd.note == "误报")
            print("\n[4] 回答链路：miss 记录、普通回答不误记、转人工记录、流式记录")
            await db.execute(delete(AIKnowledgeGap).where(AIKnowledgeGap.bot_id == bot.id))
            await db.flush()
            await handoff_api.save_handoff_config(
                bot.id,
                AIHandoffUpdateIn(
                    enabled=True,
                    feishu_webhook=HOOK,
                    keywords="转人工",
                    ai_detect_enabled=True,
                    reply_text="已通知人工同事，请稍等。",
                ),
                user=user, db=db,
            )

            async def fake_complete(model, messages, cfg_arg):
                return True, "这是正常回答。", 100, 20

            async def fake_stream(model, messages, cfg_arg):
                yield ("delta", "这是正常流式回答。")
                yield ("done", (100, 20, "这是正常流式回答。"))

            async def fake_complete_marker(model, messages, cfg_arg):
                return True, "这个需要人工核对。\n[[NEED_HUMAN]]", 100, 20

            ai_gateway._complete = fake_complete
            ai_gateway.stream_complete = fake_stream
            ai_gateway.reset_runtime_state()
            ai_gateway.clear_answer_cache()
            captured_payloads.clear()

            async def fake_build_miss(session, cfg_arg, query="", handoff=None):
                return "你是客服助手", KnowledgeContext(mode="miss", hit=False)

            ai_gateway.build_system_prompt = fake_build_miss
            r_miss = await ai_gateway.answer(db, bot, msg(bot.id, "u-miss", "知识库完全没收录的问题"))
            await db.flush()
            miss_rows = [g for g in await gaps_for(db, bot.id) if g.source_reason == "miss"]
            check("回答链路：知识库 miss 记一条，kb_mode=miss", len(miss_rows) == 1 and miss_rows[0].question == "知识库完全没收录的问题" and miss_rows[0].kb_mode == "miss", str([(g.question, g.source_reason, g.kb_mode) for g in await gaps_for(db, bot.id)]))
            check("miss 回答本身正常返回", r_miss is not None and r_miss[1] == "这是正常回答。")

            ai_gateway.build_system_prompt = real_build_prompt
            r_ok = await ai_gateway.answer(db, bot, msg(bot.id, "u-ok", "一个普通问题"))
            await db.flush()
            check("普通回答不产生任何盲区记录", len(await gaps_for(db, bot.id)) == 1, str(len(await gaps_for(db, bot.id))))

            r_kw = await ai_gateway.answer(db, bot, msg(bot.id, "u-kw", "我要转人工"))
            await db.flush()
            kw_rows = [g for g in await gaps_for(db, bot.id) if g.source_reason == "handoff_keyword"]
            check("显式关键词转人工记 handoff_keyword", len(kw_rows) == 1 and kw_rows[0].question == "我要转人工" and kw_rows[0].kb_mode == "off", str([(g.question, g.source_reason, g.kb_mode) for g in await gaps_for(db, bot.id)]))
            check("关键词接管返回接管话术", r_kw is not None and r_kw[1] == "已通知人工同事，请稍等。")

            ai_gateway._complete = fake_complete_marker
            r_ai = await ai_gateway.answer(db, bot, msg(bot.id, "u-ai", "订单异常要核对"))
            await db.flush()
            ai_rows = [g for g in await gaps_for(db, bot.id) if g.source_reason == "handoff_ai"]
            check("AI 标记转人工记 handoff_ai", len(ai_rows) == 1 and ai_rows[0].question == "订单异常要核对", str([(g.question, g.source_reason) for g in await gaps_for(db, bot.id)]))
            check("AI 标记接管不泄露草稿", r_ai is not None and r_ai[1] == "已通知人工同事，请稍等。")

            ai_gateway._complete = fake_complete
            ai_gateway.build_system_prompt = fake_build_miss
            ev_miss = [e async for e in ai_gateway.stream_answer(db, bot, msg(bot.id, "u-smiss", "流式未收录问题"))]
            await db.flush()
            smiss_rows = [g for g in await gaps_for(db, bot.id) if g.source_reason == "miss" and g.question == "流式未收录问题"]
            check("流式回答：miss 同样记一条", len(smiss_rows) == 1, str([(g.question, g.source_reason) for g in await gaps_for(db, bot.id)]))
            check("流式 miss 正常返回 delta+done", ev_miss == [("delta", "这是正常流式回答。"), ("done", (100, 20, "这是正常流式回答。"))], str(ev_miss))

            ai_gateway.build_system_prompt = real_build_prompt
            ev_kw = [e async for e in ai_gateway.stream_answer(db, bot, msg(bot.id, "u-skw", "转人工"))]
            await db.flush()
            skw_rows = [g for g in await gaps_for(db, bot.id) if g.source_reason == "handoff_keyword" and g.question == "转人工"]
            check("流式显式关键词转人工记 handoff_keyword", len(skw_rows) == 1 and ev_kw == [("fallback", "已通知人工同事，请稍等。")], str(ev_kw))
        finally:
            settings.PUBLIC_BASE_URL = real_public
            ai_gateway._complete = real_gw_complete
            ai_gateway.stream_complete = real_gw_stream
            ai_gateway.build_system_prompt = real_build_prompt
            ai_handoff.schedule_notification = real_schedule
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(AIKnowledgeGap).where(AIKnowledgeGap.user_id == user_id))
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user_id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user_id))
            await db.execute(delete(AICreditAccount).where(AICreditAccount.user_id == user_id))
            await db.execute(delete(AIHandoffConfig).where(AIHandoffConfig.bot_id == bot_id))
            await db.execute(delete(TokenDanceAuthorization).where(TokenDanceAuthorization.user_id == user_id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot_id))
            await db.execute(delete(Bot).where(Bot.id == bot_id))
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            ai_gateway.reset_runtime_state()
            ai_handoff._LAST_NOTIFIED.clear()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


async def _expect_value_error(db, gap_id: int, user_id: int, status: str) -> bool:
    try:
        await ai_knowledge_gaps.update_status(db, gap_id=gap_id, user_id=user_id, status=status)
        return False
    except ValueError:
        return True


if __name__ == "__main__":
    asyncio.run(main())
