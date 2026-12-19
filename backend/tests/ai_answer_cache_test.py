"""知识库问答结果缓存自测（速度 + 省 token 的关键路径）。

覆盖：
1. 相同独立问题第二次回答不再调用上游，0 token/0 扣费，文案/引用/知识元数据一致；
2. 尾部标点不同仍视为同一问题；不同问题不串答案；
3. 流式回答与普通回答共用缓存（流式消费者协议仍是 delta/done）；
4. 带历史上下文的回答绝不写入缓存，避免把依赖前文的结果泄漏给其它会话；
5. 关闭引用开关、增删/替换资料、文件状态变化会令缓存键失效；
6. TTL=0 禁用缓存；缓存过期后重新调用上游；
7. 命中缓存仍写调用明细（ok=True、tokens=0、latency_ms、引用快照），计费与可观测不受损。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, select

from app.api.v1.endpoints import ai_chat as api
from app.core.config import settings
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AIKnowledgeChunk,
    AIKnowledgeFile,
    AIModel,
    AIUsageLog,
    BotAIConfig,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.ai_chat import AIKnowledgeFileUpdateIn
from app.services import (
    ai_credits,
    ai_gateway,
    knowledge_embedding as ke,
    knowledge_rag as kr,
)
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
RAW = "专业版每月 89 元，年付 890 元 [S1]。"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def msg(bot_id: int, content: str = "套餐多少钱", openid: str = "u1") -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-cache-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-cache-{time.time_ns()}",
        group_openid="group-cache",
        user_openid=openid,
        author_name="tester",
        raw={},
    )


async def latest_log(db, bot_id: int) -> AIUsageLog:
    return (
        await db.execute(
            select(AIUsageLog)
            .where(AIUsageLog.bot_id == bot_id)
            .order_by(AIUsageLog.id.desc())
            .limit(1)
        )
    ).scalar_one()


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "citation_enabled" in ddl:
            print(f"[迁移] {ddl}")

    real_embed_search = ke.search_scored
    real_complete = ai_gateway._complete
    real_stream_complete = ai_gateway.stream_complete
    real_full_limit = kr.FULL_INJECT_LIMIT
    real_fallback_limit = kr.FALLBACK_FULL_LIMIT
    old_ttl = settings.AI_ANSWER_CACHE_TTL_SECONDS
    old_max = settings.AI_ANSWER_CACHE_MAX_ENTRIES
    ke.search_scored = real_embed_search
    ai_gateway._complete = real_complete
    ai_gateway.stream_complete = real_stream_complete
    kr.FULL_INJECT_LIMIT = real_full_limit
    kr.FALLBACK_FULL_LIMIT = real_fallback_limit

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    model_codes = [f"cache-emb-{tag}", f"cache-chat-{tag}"]
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aicache_{tag}",
            email=f"aicache_{tag}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        user_id = user.id
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aicache_{tag}",
            bot_secret="enc:test",
            bot_name="答案缓存测试机",
        )
        db.add(bot)
        await db.flush()
        bot_id = bot.id
        cfg = BotAIConfig(
            bot_id=bot.id, enabled=True, model_code=model_codes[1],
            ai_source="platform",
            system_prompt="你是客服助手", knowledge_enabled=True,
            citation_enabled=True, context_turns=0, per_bot_minute=0, per_user_daily=0,
        )
        db.add(cfg)
        emb_model = AIModel(
            code=model_codes[0], name="测试向量模型", kind="embedding",
            upstream_model="fake-embed", base_url="https://example.invalid/v1",
            api_key="enc:x", enabled=True, timeout_seconds=5,
        )
        chat_model = AIModel(
            code=model_codes[1], name="测试对话模型", kind="chat",
            upstream_model="fake-chat", base_url="https://example.invalid/v1",
            api_key="enc:x", enabled=True, timeout_seconds=5,
        )
        db.add_all([emb_model, chat_model])
        await db.commit()
        model_ids = [emb_model.id, chat_model.id]

        try:
            body = "套餐说明：专业版每月 89 元，年付 890 元。"
            file_row = AIKnowledgeFile(
                bot_id=bot.id, filename="套餐.txt", ext=".txt",
                size_bytes=len(body.encode("utf-8")), chars=len(body), content=body,
                enabled=True,
            )
            db.add(file_row)
            await db.flush()
            file_id = file_row.id
            chunk = AIKnowledgeChunk(
                bot_id=bot.id, file_id=file_id, idx=0, text=body, chars=len(body),
                tokens=kr.tokens_to_str(body),
            )
            db.add(chunk)
            await db.flush()
            chunk_id = chunk.id
            await db.commit()

            ai_gateway.reset_runtime_state()
            kr.FULL_INJECT_LIMIT = 1
            kr.FALLBACK_FULL_LIMIT = 0

            async def fake_vector(session, wanted_bot, query, model, top_k=5):
                return [(chunk_id, 0.93)]

            ke.search_scored = fake_vector
            await ai_credits.grant(db, user.id, 100_000, description="答案缓存测试额度")
            await db.commit()

            calls: list[str] = []
            stream_calls: list[str] = []

            async def fake_complete(model, messages, cfg_arg):
                calls.append(messages[-1]["content"])
                return True, RAW, 100, 20

            async def fake_stream(model, messages, cfg_arg):
                stream_calls.append(messages[-1]["content"])
                yield ("delta", RAW)
                yield ("done", (100, 20, RAW))

            ai_gateway._complete = fake_complete
            ai_gateway.stream_complete = fake_stream

            print("\n[1] 首次知识库问答正常调用上游并写缓存")
            r1 = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱"))
            await db.flush()
            check("首次回答正常返回并带上游引用脚注", r1 is not None and "[S1]" in r1[1] and "参考资料：" in r1[1] and "套餐.txt" in r1[1], str(r1)[:160])
            check("上游只调用 1 次", calls == ["套餐多少钱"])
            log1 = await latest_log(db, bot.id)
            check("首次调用按正常 token 计费", log1.tokens_in == 100 and log1.tokens_out == 20 and log1.cost_tokens == 160, f"{log1.tokens_in}/{log1.tokens_out}/{log1.cost_tokens}")
            check("缓存里写入 1 条独立问答", len(ai_gateway._ANSWER_CACHE) == 1, str(len(ai_gateway._ANSWER_CACHE)))

            print("\n[2] 相同问题再次提问：命中缓存，0 token、毫秒级、引用一致")
            before_count = len(calls)
            r2 = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u2"))
            await db.flush()
            check("第二次不再调用上游模型", len(calls) == before_count, f"{before_count} -> {len(calls)}")
            check("命中缓存回答全文一致（含参考资料）", r2 is not None and r2[1] == r1[1], str(r2)[:160])
            log2 = await latest_log(db, bot.id)
            check("缓存命中记录 0 token、0 扣费、ok=True", log2.tokens_in == 0 and log2.tokens_out == 0 and log2.cost_tokens == 0 and log2.ok is True and log2.error is None, f"{log2.tokens_in}/{log2.tokens_out}/{log2.cost_tokens}/{log2.ok}")
            check("缓存命中是毫秒级且明显快于上游调用", 0 <= (log2.latency_ms or -1) <= 200, str(log2.latency_ms))
            check("调用明细保留知识命中与来源快照", log2.kb_mode == "retrieval" and log2.kb_hit is True and log2.kb_chunks == 1 and "套餐.txt" in (log2.kb_citations or ""), f"{log2.kb_mode}/{log2.kb_hit}/{log2.kb_chunks}/{log2.kb_citations}")
            check("缓存命中 answer 与日志落库一致", log2.answer == r1[1] and log2.question == "套餐多少钱")

            # 尾部标点差异归一化；来自不同用户也共享独立知识答案
            before_count = len(calls)
            r_punct = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱？", "u3"))
            await db.flush()
            check("问号/句号等尾部标点不影响缓存命中", len(calls) == before_count and r_punct is not None and r_punct[1] == r1[1], f"calls={len(calls)}")

            # 不同问题必须重新生成，不能串答案
            before_count = len(calls)
            r_other = await ai_gateway.answer(db, bot, msg(bot.id, "退款怎么申请", "u2"))
            await db.flush()
            check("不同问题不命中旧缓存，重新调用上游", len(calls) == before_count + 1 and calls[-1] == "退款怎么申请", str(calls))
            check("第二个问题写入独立缓存项", len(ai_gateway._ANSWER_CACHE) == 2, str(len(ai_gateway._ANSWER_CACHE)))

            print("\n[3] 流式回答与普通回答共用缓存")
            before_count = len(calls)
            stream_calls.clear()
            events = []
            async for kind, data in ai_gateway.stream_answer(db, bot, msg(bot.id, "套餐多少钱", "u2")):
                events.append((kind, data))
            await db.flush()
            done = [data for kind, data in events if kind == "done"]
            check("流式问答命中普通问答缓存，不调用 stream_complete", stream_calls == [] and len(calls) == before_count, f"stream={stream_calls} calls={len(calls)}")
            check("流式协议仍产出 delta + done(0 token, 全文)", events and events[0][0] == "delta" and events[0][1] == r1[1] and len(done) == 1 and done[0][0] == 0 and done[0][1] == 0 and done[0][2] == r1[1], str(events[:1])[:160])
            log_stream = await latest_log(db, bot.id)
            check("流式缓存命中日志 streamed=True、0 token、带引用快照", log_stream.streamed is True and log_stream.tokens_in == 0 and log_stream.cost_tokens == 0 and "套餐.txt" in (log_stream.kb_citations or ""), f"{log_stream.streamed}/{log_stream.tokens_in}")

            print("\n[4] 带历史上下文的回答不写缓存，避免上下文结果泄漏")
            cfg.context_turns = 2
            await db.commit()
            ai_gateway.reset_runtime_state()
            hist_key = ai_gateway._hkey(bot.id, "group", "u-hist")
            ai_gateway._remember(hist_key, "上一个问题", "上一个回答", turns=2)
            before_count = len(calls)
            rh1 = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-hist"))
            await db.flush()
            check("带历史时首次仍调用上游", len(calls) == before_count + 1, f"{before_count} -> {len(calls)}")
            check("带历史回答没有写入缓存", len(ai_gateway._ANSWER_CACHE) == 0, str(len(ai_gateway._ANSWER_CACHE)))
            rh2 = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-hist"))
            await db.flush()
            check("带历史时重复提问仍重新生成，不误用缓存", len(calls) == before_count + 2, f"{before_count} -> {len(calls)}")
            check("带历史回答也正常可返回", rh1 is not None and rh2 is not None)

            print("\n[5] 配置/资料/索引变化会让缓存失效")
            cfg.context_turns = 0
            await db.commit()
            ai_gateway.reset_runtime_state()
            calls.clear()
            await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-cfg"))
            await db.flush()
            check("配置变更前首问走上游并写缓存", calls == ["套餐多少钱"] and len(ai_gateway._ANSWER_CACHE) == 1, str(calls))
            # 关闭引用输出：配置变化 -> 新 key，旧缓存不可复用
            cfg.citation_enabled = False
            await db.commit()
            before_count = len(calls)
            r_no_cite = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-cfg"))
            await db.flush()
            check("切换引用开关后 cache miss，重新走上游", len(calls) == before_count + 1, str(calls))
            check("新配置答案按关闭引用规则输出（无 [S1]/无脚注）", r_no_cite is not None and "[S1]" not in r_no_cite[1] and "参考资料" not in r_no_cite[1], str(r_no_cite)[:120])
            before_count = len(calls)
            r_no_cite2 = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-cfg2"))
            await db.flush()
            check("关闭引用后的答案缓存可命中且 0 token", len(calls) == before_count and r_no_cite2 is not None and r_no_cite2[1] == r_no_cite[1] and (await latest_log(db, bot.id)).cost_tokens == 0)
            # 打开回引用，配置再次变化
            cfg.citation_enabled = True
            await db.commit()
            calls.clear()
            r_on = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-cfg3"))
            await db.flush()
            check("重新开启引用后 cache miss 并恢复带脚注答案", len(calls) == 1 and r_on is not None and "参考资料：" in r_on[1], str(r_on)[:120])

            # 停用资料：无启用文件 → 不做知识缓存；重新启用后 updated_at 变化 → key 变化
            await api.update_knowledge_file(
                bot_id=bot.id, file_id=file_id,
                payload=AIKnowledgeFileUpdateIn(enabled=False), user=user, db=db,
            )
            calls.clear()
            r_disabled = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-file"))
            await db.flush()
            log_disabled = await latest_log(db, bot.id)
            check("停用文件后不走旧缓存，重新调用上游且 kb_mode=off", len(calls) == 1 and log_disabled.kb_mode == "off" and log_disabled.kb_hit is False, f"calls={calls} mode={log_disabled.kb_mode}")
            await api.update_knowledge_file(
                bot_id=bot.id, file_id=file_id,
                payload=AIKnowledgeFileUpdateIn(enabled=True), user=user, db=db,
            )
            calls.clear()
            r_reenabled = await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-file"))
            await db.flush()
            log_reenabled = await latest_log(db, bot.id)
            check("重新启用后不复用停用前旧缓存，重新检索命中并生成", len(calls) == 1 and log_reenabled.kb_mode == "retrieval" and log_reenabled.kb_hit is True and r_reenabled is not None and "参考资料：" in r_reenabled[1], f"calls={calls} mode={log_reenabled.kb_mode}")
            before_count = len(calls)
            await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-file2"))
            await db.flush()
            check("重新启用后的新答案已缓存，再次提问 0 token", len(calls) == before_count and (await latest_log(db, bot.id)).cost_tokens == 0)

            print("\n[6] TTL=0 关闭缓存；过期条目自动重新生成")
            settings.AI_ANSWER_CACHE_TTL_SECONDS = 0
            before_count = len(calls)
            await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-ttl"))
            await db.flush()
            check("TTL=0 时即使有旧条目也不会命中，直接调用上游", len(calls) == before_count + 1, f"{before_count} -> {len(calls)}")
            settings.AI_ANSWER_CACHE_TTL_SECONDS = 600
            # 让现有缓存项过期，再问一次应重新调用上游
            ai_gateway.reset_runtime_state()
            calls.clear()
            await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-exp"))
            await db.flush()
            check("正常 TTL 下写入缓存", len(calls) == 1 and len(ai_gateway._ANSWER_CACHE) == 1)
            for k in list(ai_gateway._ANSWER_CACHE):
                _exp, entry = ai_gateway._ANSWER_CACHE[k]
                ai_gateway._ANSWER_CACHE[k] = (time.monotonic() - 1, entry)
            await ai_gateway.answer(db, bot, msg(bot.id, "套餐多少钱", "u-exp2"))
            await db.flush()
            check("过期缓存不返回旧答案，重新调用上游", len(calls) == 2, str(calls))
            # 最大条数 LRU 简单验证
            settings.AI_ANSWER_CACHE_MAX_ENTRIES = 1
            ai_gateway.reset_runtime_state()
            for q in ("问题甲", "问题乙"):
                await ai_gateway.answer(db, bot, msg(bot.id, q, "u-lru"))
                await db.flush()
            check("缓存条数受 AI_ANSWER_CACHE_MAX_ENTRIES 限制", len(ai_gateway._ANSWER_CACHE) == 1, str(len(ai_gateway._ANSWER_CACHE)))
            settings.AI_ANSWER_CACHE_MAX_ENTRIES = old_max

        finally:
            settings.AI_ANSWER_CACHE_TTL_SECONDS = old_ttl
            settings.AI_ANSWER_CACHE_MAX_ENTRIES = old_max
            ke.search_scored = real_embed_search
            ai_gateway._complete = real_complete
            ai_gateway.stream_complete = real_stream_complete
            kr.FULL_INJECT_LIMIT = real_full_limit
            kr.FALLBACK_FULL_LIMIT = real_fallback_limit
            ai_gateway.reset_runtime_state()
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user_id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user_id))
            await db.execute(delete(AICreditAccount).where(AICreditAccount.user_id == user_id))
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot_id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot_id))
            await db.execute(delete(Bot).where(Bot.id == bot_id))
            await db.execute(delete(AIModel).where(AIModel.id.in_(model_ids)))
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
