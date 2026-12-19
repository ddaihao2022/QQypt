"""「输出参考资料」机器人级开关自测。

覆盖：
1. 模型/接口默认开启，关闭状态能保存并回读；
2. 关闭后提示词不要求引用，但知识库检索仍命中；
3. 关闭后非流式 answer、非流式 preview、流式 preview、流式 answer 都不带
   [S#] 标注与「参考资料」脚注，日志不保存引用快照但命中/token 统计正常；
4. 历史上下文不残留 [S1] 标记；
5. 重新开启后答案恢复正文编号 + 文末参考资料脚注，日志引用快照恢复。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.api.v1.endpoints import ai_chat as api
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
from app.schemas.ai_chat import AIBotConfigIn
from app.services import (
    ai_credits,
    ai_gateway,
    knowledge_embedding as ke,
    knowledge_rag as kr,
)
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
RAW_ANSWER = "下单后 7 天内可无理由退款 [S1]。"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def msg(bot_id: int) -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-cite-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content="无理由退款",
        msg_id=f"mid-cite-{time.time_ns()}",
        group_openid="group-cite",
        user_openid="user-cite",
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

    real_vector_search = ke.search_scored
    real_complete = ai_gateway._complete
    real_stream_complete = ai_gateway.stream_complete
    real_full_limit = kr.FULL_INJECT_LIMIT
    real_fallback_limit = kr.FALLBACK_FULL_LIMIT
    ke.search_scored = real_vector_search
    ai_gateway._complete = real_complete
    ai_gateway.stream_complete = real_stream_complete
    kr.FULL_INJECT_LIMIT = real_full_limit
    kr.FALLBACK_FULL_LIMIT = real_fallback_limit

    print("\n[1] 配置默认值与来源标记清理")
    check("接口入参默认开启输出参考资料", AIBotConfigIn().citation_enabled is True)
    check("关闭入参可显式传入", AIBotConfigIn(citation_enabled=False).citation_enabled is False)
    check("剥离 [S1] 且不留中文标点前多余空格", kr.strip_source_markers("支持退款 [S1]。") == "支持退款。", repr(kr.strip_source_markers("支持退款 [S1]。")))
    check("连续/大小写标记都被剥离", kr.strip_source_markers("A[s1][S2] B") == "A B", repr(kr.strip_source_markers("A[s1][S2] B")))
    check("普通文本不被改写", kr.strip_source_markers("7 天内可退款。") == "7 天内可退款。")

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    model_codes = [f"cit-emb-{tag}", f"cit-chat-{tag}"]
    user_id = None
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aicite_{tag}",
            email=f"aicite_{tag}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        user_id = user.id
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aicite_{tag}",
            bot_secret="enc:test",
            bot_name="引用开关测试机",
        )
        db.add(bot)
        await db.flush()
        bot_id = bot.id
        # 故意不传 citation_enabled，验证 ORM 默认值
        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            ai_source="platform",
            model_code=model_codes[1],
            system_prompt="你是客服助手",
            knowledge_enabled=True,
            context_turns=0,
            per_bot_minute=0,
            per_user_daily=0,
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
        await db.refresh(cfg)
        check("旧库迁移后的机器人配置默认开启", cfg.citation_enabled is True, str(cfg.citation_enabled))

        try:
            body = "退款政策：下单后 7 天内可无理由退款，需保持商品完好。"
            file_row = AIKnowledgeFile(
                bot_id=bot.id,
                filename="退款.txt",
                ext=".txt",
                size_bytes=len(body.encode("utf-8")),
                chars=len(body),
                content=body,
                enabled=True,
            )
            db.add(file_row)
            await db.flush()
            file_id = file_row.id
            api._store_chunks(db, bot.id, file_id, body)
            await db.commit()
            chunk = (
                await db.execute(
                    select(AIKnowledgeChunk).where(AIKnowledgeChunk.file_id == file_id)
                )
            ).scalar_one()

            print("\n[2] 配置接口：关闭并保存，回读为关闭")
            saved = await api.save_bot_ai(
                bot_id=bot.id,
                payload=AIBotConfigIn(
                    enabled=True,
                    ai_source="platform",
                    model_code=chat_model.code,
                    system_prompt="你是客服助手",
                    knowledge_enabled=True,
                    citation_enabled=False,
                    context_turns=0,
                    per_bot_minute=0,
                    per_user_daily=0,
                ),
                user=user,
                db=db,
            )
            check("保存接口返回 citation_enabled=False", saved.citation_enabled is False)
            loaded = await api.get_bot_ai(bot_id=bot.id, user=user, db=db)
            check("回读接口保留关闭状态", loaded.citation_enabled is False, str(loaded.citation_enabled))
            cfg = await ai_gateway.load_config(db, bot.id)
            check("数据库中的值为 False", cfg.citation_enabled is False)

            kr.FULL_INJECT_LIMIT = 1
            kr.FALLBACK_FULL_LIMIT = 0

            async def fake_vector(session, wanted_bot, query, model, top_k=5):
                return [(chunk.id, 0.92)]

            ke.search_scored = fake_vector
            await ai_credits.grant(db, user.id, 100_000, description="引用开关测试额度")
            await db.commit()

            print("\n[3] 关闭时提示词不要求引用，但知识库仍检索命中")
            prompt_off, ctx_off = await ai_gateway.build_system_prompt(db, cfg, "无理由退款")
            check("关闭时仍走检索并命中", ctx_off.hit is True and ctx_off.mode == "retrieval" and len(ctx_off.sources) == 1, f"{ctx_off.mode}/{ctx_off.hit}/{len(ctx_off.sources)}")
            check("关闭时提示词仍带知识库资料", "退款政策" in prompt_off and "[S1] 文件：《退款.txt》" in prompt_off)
            check("关闭时提示词不再要求 [S1] 引用规则", "引用规则（知识库）" not in prompt_off)

            print("\n[4] 关闭时非流式 answer / preview 不输出参考资料")
            captured: list[list[dict]] = []

            async def fake_complete(model, messages, cfg_arg):
                captured.append(messages)
                return True, RAW_ANSWER, 100, 20

            ai_gateway._complete = fake_complete
            result = await ai_gateway.answer(db, bot, msg(bot.id))
            await db.flush()
            check("关闭时 answer 仍正常返回", result is not None and result[0] == "text", str(result))
            final_off = result[1] if result else ""
            check("答案中不含 [S1] 标记", "[S1]" not in final_off and "退款 [S1]" not in final_off, final_off)
            check("答案中不含「参考资料」脚注", "参考资料" not in final_off and "退款.txt" not in final_off, final_off)
            check("正文内容保留、句末标点正常", final_off == "下单后 7 天内可无理由退款。", repr(final_off))
            log_off = await latest_log(db, bot.id)
            check("关闭输出时日志仍记检索命中与来源块数", log_off.kb_mode == "retrieval" and log_off.kb_hit is True and int(log_off.kb_chunks or 0) == 1, f"{log_off.kb_mode}/{log_off.kb_hit}/{log_off.kb_chunks}")
            check("关闭输出时不写引用快照", log_off.kb_citations is None, str(log_off.kb_citations))
            check("关闭输出不影响正常计费（100+20×3=160）", int(log_off.cost_tokens or 0) == 160, str(log_off.cost_tokens))
            check("关闭输出时落库答案同样干净", log_off.answer == "下单后 7 天内可无理由退款。", repr(log_off.answer))

            prev_off = await ai_gateway.preview(db, bot, "无理由退款")
            check("关闭时 preview 正常返回", prev_off.get("ok") is True and prev_off.get("kb_hit") is True)
            check("关闭时 preview 答案无标记/无脚注", prev_off.get("answer") == "下单后 7 天内可无理由退款。" and prev_off.get("citations") == [], str({k: prev_off.get(k) for k in ("answer", "citations")}))
            check("关闭时 preview system_prompt 无引用规则", "引用规则（知识库）" not in prev_off.get("system_prompt", ""))

            print("\n[5] 关闭时流式试跑与 QQ 流式答案同样不输出参考资料")
            stream_captured: list[list[dict]] = []

            async def fake_stream(model, messages, cfg_arg):
                stream_captured.append(messages)
                yield ("delta", RAW_ANSWER)
                yield ("done", (100, 20, RAW_ANSWER))

            ai_gateway.stream_complete = fake_stream
            meta_events: list[dict] = []
            preview_done = None
            async for kind, data in ai_gateway.stream_preview(db, bot, "无理由退款"):
                if kind == "meta":
                    meta_events.append(data)
                elif kind == "done":
                    preview_done = data
            check("关闭时流式试跑 meta 仍有检索命中但 citations 为空", bool(meta_events) and meta_events[0]["kb_hit"] is True and meta_events[0]["citations"] == [], str(meta_events[:1]))
            check("关闭时流式试跑 done 无标记/无脚注", preview_done is not None and preview_done[2] == "下单后 7 天内可无理由退款。", str(preview_done[2] if preview_done else None))

            # 打开上下文记忆，验证关闭输出的答案不会把 [S1] 带进下一轮历史
            ai_gateway.reset_runtime_state()
            cfg.context_turns = 1
            await db.flush()
            events = []
            async for kind, data in ai_gateway.stream_answer(db, bot, msg(bot.id)):
                events.append((kind, data))
            await db.flush()
            done_events = [data for kind, data in events if kind == "done"]
            check("关闭时 QQ 流式 done 无标记/无脚注", bool(done_events) and done_events[-1][2] == "下单后 7 天内可无理由退款。", str(done_events[-1][2] if done_events else None))
            first_stream_log = await latest_log(db, bot.id)
            check("关闭时流式调用日志不写引用快照但命中正常", first_stream_log.kb_citations is None and first_stream_log.kb_hit is True and first_stream_log.kb_chunks == 1, f"{first_stream_log.kb_citations}/{first_stream_log.kb_hit}/{first_stream_log.kb_chunks}")
            check("关闭时流式日志 answer 干净", first_stream_log.answer == "下单后 7 天内可无理由退款。", repr(first_stream_log.answer))

            # 第二轮同一会话：stream_captured[-1] 应包含上一轮历史
            # 清掉问答缓存但保留历史，确保第二轮真的走上游（否则相同问题会直接命中缓存）
            ai_gateway.clear_answer_cache()
            async for _kind, _data in ai_gateway.stream_answer(db, bot, msg(bot.id)):
                pass
            await db.flush()
            history_msgs = stream_captured[-1]
            assistant_history = [m["content"] for m in history_msgs if m.get("role") == "assistant"]
            user_history = [m["content"] for m in history_msgs if m.get("role") == "user"]
            check("第二轮确实带上了上一轮历史", assistant_history == ["下单后 7 天内可无理由退款。"] and user_history[0] == "无理由退款", str(assistant_history))
            check("历史答案中没有残留 [S1] 或脚注", all("[S1]" not in m and "参考资料" not in m for m in assistant_history), str(assistant_history))
            check("第二轮系统提示词仍不要求引用", "引用规则（知识库）" not in history_msgs[0]["content"])

            print("\n[6] 重新开启：答案恢复正文标注 + 文末参考资料，日志恢复引用快照")
            reopened = await api.save_bot_ai(
                bot_id=bot.id,
                payload=AIBotConfigIn(
                    enabled=True,
                    ai_source="platform",
                    model_code=chat_model.code,
                    system_prompt="你是客服助手",
                    knowledge_enabled=True,
                    citation_enabled=True,
                    context_turns=0,
                    per_bot_minute=0,
                    per_user_daily=0,
                ),
                user=user,
                db=db,
            )
            check("配置接口可重新开启并回读", reopened.citation_enabled is True and (await api.get_bot_ai(bot_id=bot.id, user=user, db=db)).citation_enabled is True)
            cfg = await ai_gateway.load_config(db, bot.id)
            ai_gateway.reset_runtime_state()
            prompt_on, ctx_on = await ai_gateway.build_system_prompt(db, cfg, "无理由退款")
            check("开启时提示词重新包含引用规则", "引用规则（知识库）" in prompt_on and ctx_on.hit is True)
            # save_bot_ai 默认会把模型选择等重置成传入值；_complete 仍是假上游，不触网
            result_on = await ai_gateway.answer(db, bot, msg(bot.id))
            await db.flush()
            final_on = result_on[1] if result_on else ""
            check("开启时答案保留正文 [S1]", "[S1]" in final_on, final_on)
            check("开启时答案末尾带「参考资料」及文件/段落", "参考资料：" in final_on and "[S1] 退款.txt（第 1 段）" in final_on, final_on)
            log_on = await latest_log(db, bot.id)
            cites_on = json.loads(log_on.kb_citations or "[]")
            check("开启时日志恢复来源快照且标记 cited=True", len(cites_on) == 1 and cites_on[0]["filename"] == "退款.txt" and cites_on[0]["paragraph"] == 1 and cites_on[0]["cited"] is True, str(cites_on))
            prev_on = await ai_gateway.preview(db, bot, "无理由退款")
            check("开启时 preview 也恢复标记、脚注与结构化引用", "[S1]" in prev_on.get("answer", "") and "参考资料：" in prev_on.get("answer", "") and len(prev_on.get("citations", [])) == 1 and prev_on["citations"][0]["cited"] is True, str(prev_on.get("citations")))
            meta_on: list[dict] = []
            done_on = None
            async for kind, data in ai_gateway.stream_preview(db, bot, "无理由退款"):
                if kind == "meta":
                    meta_on.append(data)
                elif kind == "done":
                    done_on = data
            check("开启时流式试跑恢复 citations 与脚注", bool(meta_on) and len(meta_on[0]["citations"]) == 1 and done_on is not None and "参考资料：" in done_on[2] and "[S1]" in done_on[2], str(meta_on[:1]))

        finally:
            ke.search_scored = real_vector_search
            ai_gateway._complete = real_complete
            ai_gateway.stream_complete = real_stream_complete
            kr.FULL_INJECT_LIMIT = real_full_limit
            kr.FALLBACK_FULL_LIMIT = real_fallback_limit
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
            await db.execute(delete(AIModel).where(AIModel.code.in_(model_codes)))
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
