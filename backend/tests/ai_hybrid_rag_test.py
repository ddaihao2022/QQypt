"""混合检索 / rerank / 来源标注 / 文件级撤回 / 增量摄取 自测。

全部跑真实数据库，只 mock 上游 embedding/rerank/对话调用，不联网：
1. RRF：向量召回但不准的块，会被关键词精确命中的块顶下去；
2. rerank：配置了重排模型时按精排顺序取块，失败平滑退回 RRF；
3. 来源标注：答案里的 [S1] 映射为真实文件+段落，模型不写标记也不丢参考资料；
4. 撤回：停用文件后关键词/向量/全量都不再使用它，重新启用无需重建索引；
5. 增量摄取：同内容重复上传跳过、内容变了只替换该文件，已建索引不被误清。
"""
from __future__ import annotations

import asyncio
import io
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import delete, select
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.v1.endpoints import ai_chat as api
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AIAnswerFeedback,
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIModel,
    AIUsageLog,
    BotAIConfig,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.ai_chat import AIAnswerFeedbackIn, AIKnowledgeFileUpdateIn
from app.services import (
    ai_credits,
    ai_gateway,
    knowledge_embedding as ke,
    knowledge_faq,
    knowledge_rag as kr,
    knowledge_rerank,
    knowledge_scale,
)
from app.services.dispatcher import IncomingMessage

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


def upload(name: str, content: str | bytes) -> StarletteUploadFile:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return StarletteUploadFile(filename=name, file=io.BytesIO(data))


def msg(bot_id: int, content: str) -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-hybrid-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-hybrid-{time.time_ns()}",
        group_openid="group-hybrid",
        user_openid="user-hybrid",
        author_name="tester",
        raw={},
    )


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "ai_knowledge" in ddl or "ai_usage_logs" in ddl:
            print(f"[迁移] {ddl}")

    # 保存被替换的模块函数/常量，finally 里恢复，避免影响同进程其它测试
    real_vector_search = ke.search_scored
    real_rerank = knowledge_rerank.rerank
    real_complete = ai_gateway._complete
    real_stream_complete = ai_gateway.stream_complete
    real_full_limit = kr.FULL_INJECT_LIMIT
    real_fallback_limit = kr.FALLBACK_FULL_LIMIT
    ke.search_scored = real_vector_search
    knowledge_rerank.rerank = real_rerank
    ai_gateway._complete = real_complete
    ai_gateway.stream_complete = real_stream_complete
    kr.FULL_INJECT_LIMIT = real_full_limit
    kr.FALLBACK_FULL_LIMIT = real_fallback_limit

    print("\n[1] RRF 融合（纯函数）")
    fused = kr.rrf_fuse([[10, 11, 12], [20, 21, 10]], k=60)
    scores = dict(fused)
    check("两路都靠前的 10 排第一", fused and fused[0][0] == 10, str(fused))
    check(
        "10 的分数 = 1/61 + 1/63",
        abs(scores[10] - (1 / 61 + 1 / 63)) < 1e-12,
        str(scores.get(10)),
    )
    check("只有关键词召回的 20 也进入融合池", 20 in scores, str(fused))
    dup = dict(kr.rrf_fuse([[1, 1, 2]], k=60))
    check("同一路重复条目只计一次", abs(dup[1] - 1 / 61) < 1e-12 and dup[2] == 1 / 62, str(dup))
    check("空路返回空", kr.rrf_fuse([[], []]) == [])

    print("\n[1b] 表格感知切块：整表不拆行，大表每片重复表头")
    table_header = "| 套餐 | 月费 | 额度 |\n| --- | --- | --- |"
    table_rows = [f"| 套餐{i:03d} | {i} 元 | {i * 10} 额度 |" for i in range(1, 91)]
    small_table = table_header + "\n" + "\n".join(table_rows[:3])
    check("放得下的小表整块保留（不按句子拆）", kr.split_text(small_table) == [small_table])
    big_table = "### 价格表\n\n" + table_header + "\n" + "\n".join(table_rows)
    table_chunks = [c for c in kr.split_text(big_table) if c.lstrip().startswith("|")]
    check("超长表格切成多片", len(table_chunks) > 1, str(len(table_chunks)))
    check(
        "表格每一片都重复表头与分隔行",
        bool(table_chunks)
        and all(c.startswith(table_header + "\n") for c in table_chunks),
        str([c[:30] for c in table_chunks[:2]]),
    )
    all_table_lines = [
        line for chunk in table_chunks for line in chunk.splitlines()[2:]
    ]
    check(
        "按整行切表：90 行一条不少、没有半截行",
        all_table_lines == table_rows,
        f"{len(all_table_lines)} vs {len(table_rows)}",
    )

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    user_id = bot_id = None
    model_codes = [f"hyb-emb-{tag}", f"hyb-chat-{tag}", f"hyb-rerank-{tag}"]
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aihyb_{tag}",
            email=f"aihyb_{tag}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aihyb_{tag}",
            bot_secret="enc:test",
            bot_name="混合检索测试机",
        )
        db.add(bot)
        await db.flush()
        user_id, bot_id = user.id, bot.id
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
            code=model_codes[0],
            name="测试向量模型",
            kind="embedding",
            upstream_model="fake-embed",
            base_url="https://example.invalid/v1",
            api_key="enc:x",
            enabled=True,
            timeout_seconds=5,
        )
        chat_model = AIModel(
            code=model_codes[1],
            name="测试对话模型",
            kind="chat",
            upstream_model="fake-chat",
            base_url="https://example.invalid/v1",
            api_key="enc:x",
            enabled=True,
            timeout_seconds=5,
        )
        db.add_all([emb_model, chat_model])
        await db.commit()

        try:
            # 强制走混合检索分支；不兜底全量，方便观察 miss
            kr.FULL_INJECT_LIMIT = 50
            kr.FALLBACK_FULL_LIMIT = 0

            price = await api.upload_knowledge(
                bot_id=bot.id,
                file=upload("价格.txt", "标准版价格 89 元每月，适合小型团队。\n\n功能：支持自动回复与多机器人管理。"),
                user=user,
                db=db,
            )
            refund_body = (
                "退款政策：下单后 7 天内可无理由退款，需保持商品完好。\n\n"
                "退款申请：联系客服提交订单号，审核通过后 3 个工作日内原路退回。"
            )
            refund = await api.upload_knowledge(
                bot_id=bot.id,
                file=upload("退款.txt", refund_body),
                user=user,
                db=db,
            )
            logistics = await api.upload_knowledge(
                bot_id=bot.id,
                file=upload("物流.txt", "物流说明：全国包邮，新疆西藏等偏远地区需补运费。"),
                user=user,
                db=db,
            )
            rows = (
                await db.execute(
                    select(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot.id)
                )
            ).scalars().all()
            by_file = {int(r.file_id): r for r in rows}
            price_chunk = by_file[price["id"]]
            refund_chunk = by_file[refund["id"]]
            check("三份资料各切成一块", len(rows) == 3, str(len(rows)))
            check("新文件默认启用", bool((await db.get(AIKnowledgeFile, refund["id"])).enabled))

            print("\n[2] 混合检索：向量召回不准时由关键词精准块顶上")
            vec_calls: list[str] = []

            async def fake_vector(session, wanted_bot, query, model, top_k=5):
                vec_calls.append(query)
                # 模拟「向量召回了但不够准」：价格块分数最高，退款块只排第二
                # 注意这里只给启用文件返回，和真实 search_scored 的行为一致。
                refund_row = await session.get(AIKnowledgeChunk, refund_chunk.id)
                refund_file = await session.get(AIKnowledgeFile, refund_row.file_id)
                if refund_file is None or not refund_file.enabled:
                    return [(price_chunk.id, 0.91)]
                return [(price_chunk.id, 0.91), (refund_chunk.id, 0.72)]

            ke.search_scored = fake_vector
            ctx = await kr.retrieve_context(db, bot.id, "无理由退款", top_k=2)
            check("向量路与关键词路都参与了（两路结果都留在候选）", len(ctx.sources) == 2, str([(s.filename, s.source_id) for s in ctx.sources]))
            check("首条是关键词精确命中的退款块，而不是向量第一的价格块", bool(ctx.sources) and ctx.sources[0].filename == "退款.txt", str([(s.filename, s.paragraph) for s in ctx.sources]))
            check("次条保留了向量召回的价格块", len(ctx.sources) > 1 and ctx.sources[1].filename == "价格.txt")
            check("来源带文件内段号", ctx.sources[0].paragraph == 1, str(ctx.sources[0].paragraph))
            check("关键词精确命中的其他退款块也在上下文中", "原路退回" in ctx.sources[0].text)
            check("上下文带 [S1] 编号与文件名", "[S1] 文件：《退款.txt》｜第 1 段" in ctx.text, ctx.text[:80])
            check("向量查询只做一次", len(vec_calls) == 1, str(len(vec_calls)))
            check("未配置 rerank 时 rerank_used=False", ctx.rerank_used is False)

            print("\n[3] rerank 精排与失败降级")
            # 重排夹具直接按候选下标打分，模拟交叉编码器把价格块判得更相关
            rerank_model = AIModel(
                code=model_codes[2],
                name="测试重排模型",
                kind="rerank",
                upstream_model="fake-reranker",
                base_url="https://example.invalid/v1",
                api_key="enc:x",
                enabled=True,
                timeout_seconds=5,
            )
            db.add(rerank_model)
            await db.commit()
            rerank_seen: list[list[str]] = []

            async def fake_rerank(model, query, documents, top_n):
                rerank_seen.append(list(documents))
                # 候选池按 RRF：退款块在前、价格块在后；故意把价格块排第一
                return [(1, 0.99), (0, 0.12)]

            knowledge_rerank.rerank = fake_rerank
            ctx_re = await kr.retrieve_context(db, bot.id, "无理由退款", top_k=2)
            check("配置 rerank 模型后真的调用重排", ctx_re.rerank_used is True and len(rerank_seen) == 1)
            check("重排后价格块被排到第一", bool(ctx_re.sources) and ctx_re.sources[0].filename == "价格.txt", str([s.filename for s in ctx_re.sources]))
            check("重排只看到 RRF 候选且带原文", bool(rerank_seen) and any("退款政策" in d for d in rerank_seen[0]))
            check("重排后来源编号按新顺序重新编号", ctx_re.sources[0].source_id == "S1" and ctx_re.sources[1].source_id == "S2")

            async def broken_rerank(model, query, documents, top_n):
                return None

            knowledge_rerank.rerank = broken_rerank
            ctx_fallback = await kr.retrieve_context(db, bot.id, "无理由退款", top_k=2)
            check("重排失败/不可用平滑退回 RRF 顺序", ctx_fallback.rerank_used is False and ctx_fallback.sources[0].filename == "退款.txt", str([s.filename for s in ctx_fallback.sources]))
            rerank_model.enabled = False
            await db.commit()
            knowledge_rerank.rerank = real_rerank

            print("\n[4] 来源脚注与引用快照（纯函数）")
            s1 = kr.Source("S1", 1, "价格.txt", 1, quote="标准版 89 元", text="标准版价格 89 元每月")
            s2 = kr.Source("S2", 2, "退款.txt", 2, quote="7 天内可退", text="退款政策：7 天内可退")
            final, cites = kr.attach_citations("下单后 7 天内可无理由退款 [S2]。", [s1, s2])
            check("正文里的 [S2] 映射到真实文件和段落", len(cites) == 1 and cites[0]["filename"] == "退款.txt" and cites[0]["paragraph"] == 2 and cites[0]["cited"] is True, str(cites))
            check("脚注只列正文标注过的来源", "[S2] 退款.txt（第 2 段）" in final and "[S1]" not in final.split("参考资料：")[-1], final[-120:])
            final2, cites2 = kr.attach_citations("下单后 7 天内可退。", [s1, s2])
            check("模型没写标记时仍列参考资料但 cited=False", "未在正文中标注来源" in final2 and len(cites2) == 2 and all(c["cited"] is False for c in cites2), final2[-120:])
            final3, cites3 = kr.attach_citations("乱编来源 [S9]。", [s1])
            check("无效编号不会被当成引用", len(cites3) == 1 and cites3[0]["cited"] is False, str(cites3))

            print("\n[5] 网关接入：答案脚注、调用日志与试跑元数据")
            await ai_credits.grant(db, user.id, 100_000, description="混合检索测试额度")
            await db.commit()

            captured_messages: list[list[dict]] = []

            async def fake_complete(model, messages, cfg_arg):
                captured_messages.append(messages)
                return True, "下单后 7 天内可无理由退款 [S1]。", 120, 24

            ai_gateway._complete = fake_complete
            result = await ai_gateway.answer(db, bot, msg(bot.id, "无理由退款"))
            await db.flush()
            check("answer 返回了文本", result is not None and result[0] == "text", str(result))
            final_text = result[1] if result else ""
            check("QQ 侧最终答案带来源脚注", "参考资料：" in final_text and "[S1] 退款.txt（第 1 段）" in final_text, final_text)
            system_seen = captured_messages[-1][0]["content"] if captured_messages else ""
            check("提示词包含来源编号+文件+段落", "[S1] 文件：《退款.txt》｜第 1 段" in system_seen, system_seen[:180])
            check("提示词包含引用规则且敏感话题边界仍在最后", "引用规则（知识库）" in system_seen and system_seen.rstrip().endswith("建议联系客服即可。"), system_seen[-120:])

            log = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc())
                    .limit(1)
                )
            ).scalar_one()
            check("调用日志记录知识模式 retrieval 与命中", log.kb_mode == "retrieval" and log.kb_hit is True and int(log.kb_chunks or 0) == 2, f"{log.kb_mode}/{log.kb_hit}/{log.kb_chunks}")
            saved_cites = json.loads(log.kb_citations or "[]")
            check("调用日志保存来源快照（文件/段落/cited）", len(saved_cites) == 1 and saved_cites[0]["filename"] == "退款.txt" and saved_cites[0]["paragraph"] == 1 and saved_cites[0]["cited"] is True, str(saved_cites))
            check("调用日志记录检索耗时与未重排", log.retrieval_ms is not None and log.retrieval_ms >= 0 and log.rerank_used is False, f"{log.retrieval_ms}/{log.rerank_used}")
            check("调用日志保存的 answer 含脚注", "参考资料：" in (log.answer or ""))
            check("计费按真实 usage（120+24×3=192）", int(log.cost_tokens or 0) == 192, str(log.cost_tokens))

            preview = await ai_gateway.preview(db, bot, "无理由退款")
            check("试跑返回结构化引用与知识模式", preview.get("ok") is True and preview.get("kb_mode") == "retrieval" and preview.get("kb_hit") is True and len(preview.get("citations", [])) == 1, str({k: preview.get(k) for k in ("ok", "kb_mode", "kb_hit")}))
            check("试跑 answer 带脚注、system_prompt 有编号", "参考资料：" in preview.get("answer", "") and "[S1] 文件：《退款.txt》" in preview.get("system_prompt", ""))

            async def fake_stream(model, messages, cfg_arg):
                yield ("delta", "下单后 7 天内可无理由退款 [S1]。")
                yield ("done", (120, 24, "下单后 7 天内可无理由退款 [S1]。"))

            ai_gateway.stream_complete = fake_stream
            events = []
            async for kind, data in ai_gateway.stream_answer(db, bot, msg(bot.id, "无理由退款")):
                events.append((kind, data))
            await db.flush()
            done_events = [data for kind, data in events if kind == "done"]
            check("流式最终 done 也带来源脚注", bool(done_events) and "参考资料：" in done_events[-1][2] and "[S1] 退款.txt（第 1 段）" in done_events[-1][2], str(done_events[-1:])[:160])
            stream_log = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc())
                    .limit(1)
                )
            ).scalar_one()
            check("流式调用日志也记 kb_mode/kb_citations", stream_log.streamed is True and stream_log.kb_mode == "retrieval" and "退款.txt" in (stream_log.kb_citations or ""), f"{stream_log.streamed}/{stream_log.kb_mode}")

            # 预览流式的 meta 事件（控制台通过 SSE 消费）
            meta_events = []
            done_preview = None
            async for kind, data in ai_gateway.stream_preview(db, bot, "无理由退款"):
                if kind == "meta":
                    meta_events.append(data)
                elif kind == "done":
                    done_preview = data
            check("流式试跑先推 meta（结构化来源+命中）", bool(meta_events) and meta_events[0]["kb_mode"] == "retrieval" and len(meta_events[0]["citations"]) == 1, str(meta_events[:1]))
            check("流式试跑 done 全文带脚注", done_preview is not None and "参考资料：" in done_preview[2])

            ai_gateway._complete = real_complete
            ai_gateway.stream_complete = real_stream_complete

            print("\n[6] 文件级撤回 / 恢复 / 彻底删除")
            # 生成（或手工放一条）FAQ，验证停用后 FAQ 路也查不到
            faq = AIKnowledgeFAQ(
                bot_id=bot.id,
                file_id=refund["id"],
                source_chunk_id=refund_chunk.id,
                question="怎么申请退款？",
                answer="7 天内联系客服提交订单号可无理由退款。",
                tokens=kr.tokens_to_str("怎么申请退款？ 7 天内联系客服提交订单号可无理由退款。"),
            )
            db.add(faq)
            await db.commit()

            patched = await api.update_knowledge_file(
                bot_id=bot.id,
                file_id=refund["id"],
                payload=AIKnowledgeFileUpdateIn(enabled=False),
                user=user,
                db=db,
            )
            check("停用接口返回 enabled=False", patched["enabled"] is False)

            # 把向量召回 mock 成仍返回已停用文件的 id：即使向量缓存/旧结果残留，
            # 加载候选时也必须被 enabled 过滤掉。
            async def stale_vector(session, wanted_bot, query, model, top_k=5):
                return [(refund_chunk.id, 0.99)]

            ke.search_scored = stale_vector
            ctx_off = await kr.retrieve_context(db, bot.id, "无理由退款", top_k=3)
            check("停用后关键词/向量/FAQ 均不再命中该文件", ctx_off.hit is False and ctx_off.sources == [], str([(s.filename, s.kind) for s in ctx_off.sources]))
            check("停用不会删除分块/FAQ（软撤回可恢复）", (await db.get(AIKnowledgeChunk, refund_chunk.id)) is not None and (await db.get(AIKnowledgeFAQ, faq.id)) is not None)
            full_ctx = await kr.build_full_context(db, bot.id)
            check("全量注入也不含已停用文件", "退款政策" not in full_ctx.text and "退款.txt" not in full_ctx.text)

            # 停用后重跑一个问答：日志显示 miss，且不引用已撤回文件
            ai_gateway._complete = fake_complete
            miss_ans = await ai_gateway.answer(db, bot, msg(bot.id, "无理由退款"))
            await db.flush()
            miss_log = (
                await db.execute(
                    select(AIUsageLog)
                    .where(AIUsageLog.bot_id == bot.id)
                    .order_by(AIUsageLog.id.desc())
                    .limit(1)
                )
            ).scalar_one()
            check("撤回后下一次问答为 miss 且无引用", miss_log.kb_mode == "miss" and miss_log.kb_hit is False and miss_log.kb_citations is None, f"{miss_log.kb_mode}/{miss_log.kb_hit}/{miss_log.kb_citations}")
            check("撤回后答案不再附已撤回资料的脚注", miss_ans is not None and "参考资料：" not in miss_ans[1], str(miss_ans)[:120])
            ai_gateway._complete = real_complete

            await api.update_knowledge_file(
                bot_id=bot.id,
                file_id=refund["id"],
                payload=AIKnowledgeFileUpdateIn(enabled=True),
                user=user,
                db=db,
            )
            ke.search_scored = fake_vector
            ctx_back = await kr.retrieve_context(db, bot.id, "无理由退款", top_k=2)
            check("重新启用后原有分块立即可检索，无需重建", ctx_back.hit is True and ctx_back.sources[0].filename == "退款.txt")
            # FAQ 路单独召回：即使向量不相关、关键词走 FAQ 也能命中
            faq_hits = await knowledge_faq.search_faqs_scored(db, bot.id, "怎么申请退款", limit=5)
            check("FAQ 关键词召回能找到该文件的 FAQ", bool(faq_hits) and faq_hits[0][0] == faq.id, str(faq_hits))

            # 删除文件：分块与 FAQ 级联清理
            await api.delete_knowledge(
                bot_id=bot.id, file_id=refund["id"], user=user, db=db
            )
            left_chunks = (
                await db.execute(
                    select(AIKnowledgeChunk.id).where(AIKnowledgeChunk.file_id == refund["id"])
                )
            ).all()
            left_faqs = (
                await db.execute(
                    select(AIKnowledgeFAQ.id).where(AIKnowledgeFAQ.file_id == refund["id"])
                )
            ).all()
            check("彻底删除文件后分块与 FAQ 级联清理", not left_chunks and not left_faqs, f"{len(left_chunks)}/{len(left_faqs)}")

            print("\n[7] 增量摄取：重复上传幂等、内容变更只换该文件")
            # 用独立的 third bot 避免受前面删除影响，也让计数清晰
            bot2 = Bot(
                user_id=user.id,
                bot_appid=f"aihyb2_{tag}",
                bot_secret="enc:test",
                bot_name="增量测试机",
            )
            db.add(bot2)
            await db.flush()
            bot2_id = bot2.id
            v1 = "积分规则：每消费 1 元累计 1 积分，积分可在下单时抵扣。"
            up1 = await api.upload_knowledge(
                bot_id=bot2.id, file=upload("积分.txt", v1), user=user, db=db
            )
            other = await api.upload_knowledge(
                bot_id=bot2.id,
                file=upload("会员.txt", "会员说明：月度会员每月自动续费，可随时取消。"),
                user=user,
                db=db,
            )
            rows2 = (
                await db.execute(
                    select(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot2.id)
                )
            ).scalars().all()
            other_chunk = next(r for r in rows2 if r.file_id == other["id"])
            other_chunk.embedding = "[0.1,0.2]"
            other_chunk.embedding_dim = 2
            other_chunk.indexed_at = datetime.utcnow()
            other_tokens_before = other_chunk.tokens
            other_chunk_id = other_chunk.id
            await db.commit()

            up_again = await api.upload_knowledge(
                bot_id=bot2.id, file=upload("积分.txt", v1), user=user, db=db
            )
            check("同名同内容重复上传被跳过（unchanged）", up_again["unchanged"] is True and up_again["id"] == up1["id"] and up_again["chunks_added"] == 0, str(up_again))
            count_after_dup = len(
                (
                    await db.execute(
                        select(AIKnowledgeChunk.id).where(AIKnowledgeChunk.bot_id == bot2.id)
                    )
                ).all()
            )
            check("重复上传不新增分块", count_after_dup == len(rows2), f"{count_after_dup} vs {len(rows2)}")

            # 模拟该文件已有向量/索引，看内容变更只清自己
            old_chunk = next(r for r in rows2 if r.file_id == up1["id"])
            old_chunk.embedding = "[9,9]"
            old_chunk.embedding_dim = 2
            old_chunk.indexed_at = datetime.utcnow()
            old_chunk_id = old_chunk.id
            await db.commit()
            v2 = (
                "积分规则（新版）：每消费 2 元累计 1 积分，积分有效期为 12 个月。\n\n"
                "积分兑换：可在结算页选择抵扣，单笔订单最多抵扣 20 元。"
            )
            changed = await api.upload_knowledge(
                bot_id=bot2.id, file=upload("积分.txt", v2), user=user, db=db
            )
            check("同名内容变化标记 updated 且沿用原文件 id", changed["updated"] is True and changed["unchanged"] is False and changed["id"] == up1["id"], str(changed))
            check("变更时只替换旧分块（旧 chunk 不再存在）", (await db.get(AIKnowledgeChunk, old_chunk_id)) is None)
            new_chunks = (
                await db.execute(
                    select(AIKnowledgeChunk).where(
                        AIKnowledgeChunk.bot_id == bot2.id,
                        AIKnowledgeChunk.file_id == up1["id"],
                    )
                )
            ).scalars().all()
            check("新内容重新切块且不继承旧向量（可增量补建）", bool(new_chunks) and all(r.embedding is None and "新版" in (r.text or "") for r in new_chunks), str([(r.embedding, r.text[:12]) for r in new_chunks]))
            other_after = (
                await db.execute(
                    select(
                        AIKnowledgeChunk.embedding,
                        AIKnowledgeChunk.tokens,
                        AIKnowledgeChunk.indexed_at,
                    ).where(AIKnowledgeChunk.id == other_chunk_id)
                )
            ).one()
            check("其它文件的分块、向量、索引完全不动", other_after[0] == "[0.1,0.2]" and other_after[1] == other_tokens_before and other_after[2] is not None, str(tuple(other_after)))
            stats = await api.knowledge_index_status(bot_id=bot2.id, user=user, db=db)
            check("索引状态给出混合/关键词模式与进度总数", stats["total"] >= 2 and stats["indexed"] >= 1 and stats["mode"] in ("hybrid", "keyword"), str({k: stats.get(k) for k in ("total", "indexed", "mode")}))
            check("索引状态包含 20k/30k 规模化阈值评估", stats["scale"]["threshold"] == 30000 and stats["scale"]["level"] == "ok", str(stats.get("scale")))
            listed = await api.list_knowledge(bot_id=bot2.id, user=user, db=db)
            item = next(x for x in listed["items"] if x["id"] == up1["id"])
            check("文件列表返回启停/分块/索引/FAQ 状态", item["enabled"] is True and item["chunks"] >= 1 and x_has(item, "indexed_chunks") and x_has(item, "faq_count"), str(item))

            print("\n[8] pgvector 迁移阈值")
            check("0 块 → ok", knowledge_scale.assess_scale(0)["level"] == "ok")
            check("19,999 块 → 仍 ok", knowledge_scale.assess_scale(19_999)["level"] == "ok")
            check("20,000 块 → near（开始准备，不提前迁移）", knowledge_scale.assess_scale(20_000)["level"] == "near")
            check("29,999 块 → near", knowledge_scale.assess_scale(29_999)["level"] == "near")
            migrated = knowledge_scale.assess_scale(30_000)
            check("30,000 块 → migrate 且给出文档指引", migrated["level"] == "migrate" and "docs/KNOWLEDGE-RAG.md" in migrated["message"] and migrated["threshold"] == 30_000, str(migrated))

            print("\n[9] 质量报表与人工标注端点联调")
            logs_out = await api.list_logs(
                bot_id=bot.id, limit=20, skip=0, user=user, db=db
            )
            target_out = next((x for x in logs_out if x.id == log.id), None)
            check(
                "调用明细分页接口解析知识字段与引用快照",
                target_out is not None
                and target_out.kb_mode == "retrieval"
                and target_out.kb_hit is True
                and len(target_out.citations) == 1
                and target_out.citations[0]["filename"] == "退款.txt"
                and target_out.feedback is None,
                str(target_out)[:220],
            )

            report = await api.get_knowledge_report(
                bot_id=bot.id, days=30, recent_limit=20, user=user, db=db
            )
            s = report["summary"]
            check(
                "报表命中率 = 检索命中 / 检索尝试（2/3）",
                s["retrieval_attempts"] == 3
                and s["retrieval_hits"] == 2
                and abs((s["hit_rate"] or 0) - 2 / 3) < 1e-9,
                str({k: s.get(k) for k in ("retrieval_attempts", "retrieval_hits", "hit_rate")}),
            )
            check(
                "报表单次问答成本 = 折合 token / 成功数（含缓存命中 0 token：384/3=128）",
                s["calls"] == 3
                and s["successful_calls"] == 3
                and s["tokens_in"] == 240
                and s["tokens_out"] == 48
                and s["cost_tokens"] == 384
                and abs(s["avg_cost_per_success"] - 128.0) < 1e-9,
                str({k: s.get(k) for k in ("calls", "tokens_in", "tokens_out", "cost_tokens", "avg_cost_per_success")}),
            )
            check(
                "无人工标注时准确率为 None（不拿模型自评冒充）",
                s["accuracy_rate"] is None
                and s["labeled_count"] == 0
                and s["label_coverage"] == 0.0
                and abs(s["citation_coverage"] - 1.0) < 1e-9,
                str({k: s.get(k) for k in ("accuracy_rate", "labeled_count", "label_coverage", "citation_coverage")}),
            )
            recent_item = next((x for x in report["recent"] if x["id"] == log.id), None)
            check(
                "报表近期明细含问答、来源和 cited 标记",
                recent_item is not None
                and recent_item["question"] == "无理由退款"
                and recent_item["cited"] is True
                and recent_item["citations"][0]["paragraph"] == 1
                and recent_item["feedback"] is None,
                str(recent_item)[:220],
            )
            check("报表按天/按机器人有分组", bool(report["by_day"]) and bool(report["by_bot"]), str(report.keys()))

            fb1 = await api.set_answer_feedback(
                log_id=log.id,
                payload=AIAnswerFeedbackIn(label="correct", note="有据可查"),
                user=user,
                db=db,
            )
            check("标注为正确成功返回", fb1.label == "correct" and fb1.note == "有据可查", str(fb1))
            report2 = await api.get_knowledge_report(
                bot_id=bot.id, days=30, recent_limit=20, user=user, db=db
            )
            s2 = report2["summary"]
            check(
                "标注正确后准确率 = 1/1、标注覆盖 = 1/3",
                s2["labeled_count"] == 1
                and s2["correct_count"] == 1
                and s2["accuracy_rate"] == 1.0
                and abs(s2["label_coverage"] - 1 / 3) < 1e-9,
                str({k: s2.get(k) for k in ("labeled_count", "correct_count", "accuracy_rate", "label_coverage")}),
            )
            logs_labeled = await api.list_logs(
                bot_id=bot.id, limit=20, skip=0, user=user, db=db
            )
            check(
                "调用明细回显反馈标注",
                any(x.id == log.id and x.feedback is not None and x.feedback.label == "correct" for x in logs_labeled),
            )
            fb2 = await api.set_answer_feedback(
                log_id=log.id,
                payload=AIAnswerFeedbackIn(label="incorrect"),
                user=user,
                db=db,
            )
            report3 = await api.get_knowledge_report(
                bot_id=bot.id, days=30, recent_limit=5, user=user, db=db
            )
            check(
                "重复标注覆盖原记录（改判错误后准确率 0.0）",
                fb2.label == "incorrect"
                and report3["summary"]["labeled_count"] == 1
                and report3["summary"]["correct_count"] == 0
                and report3["summary"]["accuracy_rate"] == 0.0,
                str(report3["summary"].get("accuracy_rate")),
            )
            cleared = await api.clear_answer_feedback(log_id=log.id, user=user, db=db)
            report4 = await api.get_knowledge_report(
                bot_id=bot.id, days=30, recent_limit=5, user=user, db=db
            )
            check(
                "清除标注后准确率回到 None（不是 0）",
                cleared["cleared"] is True
                and report4["summary"]["labeled_count"] == 0
                and report4["summary"]["accuracy_rate"] is None,
                str(cleared),
            )
            try:
                await api.set_answer_feedback(
                    log_id=0,
                    payload=AIAnswerFeedbackIn(label="correct"),
                    user=user,
                    db=db,
                )
                check("不存在的日志标注返回 404", False)
            except HTTPException as exc:
                check("不存在的日志标注返回 404", exc.status_code == 404, str(exc.status_code))

        finally:
            # 还原所有 monkeypatch
            ke.search_scored = real_vector_search
            knowledge_rerank.rerank = real_rerank
            ai_gateway._complete = real_complete
            ai_gateway.stream_complete = real_stream_complete
            kr.FULL_INJECT_LIMIT = real_full_limit
            kr.FALLBACK_FULL_LIMIT = real_fallback_limit
            try:
                await db.rollback()
            except Exception:
                pass
            # 清理：反馈 → 日志 → 额度流水/账户 → 知识库（文件级联分块/FAQ）→ 配置 → 机器人 → 模型 → 用户
            logs = (
                await db.execute(select(AIUsageLog.id).where(AIUsageLog.user_id == user_id))
            ).all() if user_id else []
            if logs:
                await db.execute(
                    delete(AIAnswerFeedback).where(
                        AIAnswerFeedback.log_id.in_([int(r[0]) for r in logs])
                    )
                )
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user_id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user_id))
            await db.execute(delete(AICreditAccount).where(AICreditAccount.user_id == user_id))
            bots = (
                await db.execute(select(Bot.id).where(Bot.user_id == user_id))
            ).all()
            for (bid,) in bots:
                await db.execute(delete(AIKnowledgeFAQ).where(AIKnowledgeFAQ.bot_id == bid))
                await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bid))
                await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bid))
                await db.execute(delete(Bot).where(Bot.id == bid))
            await db.execute(delete(AIModel).where(AIModel.code.in_(model_codes)))
            if user_id:
                await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


def x_has(obj: dict, key: str) -> bool:
    return key in obj


if __name__ == "__main__":
    asyncio.run(main())
