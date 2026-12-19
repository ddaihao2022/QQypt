"""AI 响应速度 / 知识库准确率 / Token 优化专项自测。

覆盖这轮落地的四类优化：
1. rerank 成功时自适应只取 3 条高置信证据（无精排/精排失败仍用 RRF 5 条）；
2. 多轮历史总字符预算 + 单条截断，避免一条长回答把输入 token 撑爆；
3. 纯寒暄跳过知识库检索与查询向量化，带真实问题的句子不被误伤；
4. embedding 查询向量 TTL/LRU 缓存 + 上游 HTTP 长连接复用。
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
from app.core.config import settings
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AIKnowledgeChunk,
    AIKnowledgeFile,
    AIModel,
    BotAIConfig,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import (
    ai_gateway,
    knowledge_embedding as ke,
    knowledge_rag as kr,
    knowledge_rerank as rr,
)
from app.services.http_pool import close_http_client, get_http_client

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
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "citation_enabled" in ddl:
            print(f"[迁移] {ddl}")

    old_budget = settings.AI_HISTORY_CHAR_BUDGET
    old_msg_chars = settings.AI_HISTORY_MESSAGE_CHARS
    real_embed = ke.embed
    real_vector_search = ke.search_scored
    real_retrieve = kr.retrieve_context
    real_rerank = rr.rerank
    real_full_limit = kr.FULL_INJECT_LIMIT
    real_fallback_limit = kr.FALLBACK_FULL_LIMIT
    ke.embed = real_embed
    ke.search_scored = real_vector_search
    kr.retrieve_context = real_retrieve
    rr.rerank = real_rerank
    kr.FULL_INJECT_LIMIT = real_full_limit
    kr.FALLBACK_FULL_LIMIT = real_fallback_limit

    print("\n[1] 历史预算：按总字符与单条上限裁剪，保留最新完整轮次")
    ai_gateway.reset_runtime_state()
    settings.AI_HISTORY_CHAR_BUDGET = 60
    settings.AI_HISTORY_MESSAGE_CHARS = 30
    key = "hist-budget"
    for i in range(1, 5):
        ai_gateway._remember(key, f"问{i}", f"答{i}" + "长" * 80, turns=4)
    hist = ai_gateway._history_of(key, 4)
    total_chars = sum(len(m["content"]) for m in hist)
    check("裁剪后历史仍从 user 开始且成对", len(hist) == 2 and hist[0]["role"] == "user" and hist[1]["role"] == "assistant", str(hist))
    check("保留的是最新一轮（问4/答4）", hist[0]["content"] == "问4" and hist[1]["content"].startswith("答4"), str(hist))
    check("单条长回答被截断到上限并带省略号", len(hist[1]["content"]) <= 31 and hist[1]["content"].endswith("…") and len(hist[1]["content"]) == 31, f"{len(hist[1]['content'])} {hist[1]['content'][:20]}")
    check("历史总字符不超预算", total_chars <= 60, str(total_chars))

    # 短对话在默认预算内原样保留，不影响既有上下文体验
    settings.AI_HISTORY_CHAR_BUDGET = old_budget
    settings.AI_HISTORY_MESSAGE_CHARS = old_msg_chars
    ai_gateway.reset_runtime_state()
    short_key = "hist-short"
    for i in range(1, 4):
        ai_gateway._remember(short_key, f"问题{i}", f"回答{i}", turns=3)
    short_hist = ai_gateway._history_of(short_key, 3)
    check("默认预算下 3 轮短对话全部保留", [m["content"] for m in short_hist] == ["问题1", "回答1", "问题2", "回答2", "问题3", "回答3"], str(short_hist))

    # 用真实 2000 字符预算验证：超长 6 轮不会把全部 6 轮都塞进 prompt
    settings.AI_HISTORY_CHAR_BUDGET = 2000
    settings.AI_HISTORY_MESSAGE_CHARS = 600
    ai_gateway.reset_runtime_state()
    long_key = "hist-long"
    for i in range(1, 7):
        ai_gateway._remember(long_key, f"第{i}个问题", ("很长很长的历史回答" * 150), turns=6)
    long_hist = ai_gateway._history_of(long_key, 6)
    long_chars = sum(len(m["content"]) for m in long_hist)
    check("6 条超长历史被压到 2000 字符预算内", 0 < long_chars <= 2000 and len(long_hist) < 12, f"{len(long_hist)} 条 / {long_chars} 字")
    check("裁剪后仍是最新问答且 role 成对", len(long_hist) % 2 == 0 and long_hist[0]["role"] == "user" and long_hist[-1]["role"] == "assistant" and long_hist[-2]["content"] == "第6个问题", str([(m["role"], m["content"][:10]) for m in long_hist]))

    print("\n[2] 寒暄识别：只拦纯寒暄，不误伤带问题的句子")
    for text in ("你好", "你好呀！", "谢谢你啦～", "哈哈哈哈", "好的好的", "OK!", "在吗？"):
        check(f"「{text}」识别为寒暄", kr.is_smalltalk(text) is True)
    for text in ("你好，套餐多少钱？", "谢谢，退款怎么申请", "套餐多少钱", "退款多久到账", "可以开发票吗", ""):
        check(f"「{text}」不误判为寒暄", kr.is_smalltalk(text) is False)

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    model_codes = [f"perf-emb-{tag}", f"perf-rr-{tag}"]
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aiperf_{tag}",
            email=f"aiperf_{tag}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aiperf_{tag}",
            bot_secret="enc:test",
            bot_name="性能优化测试机",
        )
        db.add(bot)
        await db.flush()
        user_db_id = user.id
        bot_db_id = bot.id
        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            system_prompt="你是客服助手",
            knowledge_enabled=True,
            citation_enabled=True,
            context_turns=6,
        )
        db.add(cfg)
        emb_model = AIModel(
            code=model_codes[0], name="测试向量模型", kind="embedding",
            upstream_model="fake-embed", base_url="https://example.invalid/v1",
            api_key="enc:x", enabled=True, timeout_seconds=5,
        )
        rr_model = AIModel(
            code=model_codes[1], name="测试重排模型", kind="rerank",
            upstream_model="fake-rerank", base_url="https://example.invalid/v1",
            api_key="enc:x", enabled=True, timeout_seconds=5,
        )
        db.add_all([emb_model, rr_model])
        await db.commit()

        try:
            body = "退款政策与套餐说明：" + "这里是用于测试的正文内容。" * 40
            file_row = AIKnowledgeFile(
                bot_id=bot.id, filename="知识.txt", ext=".txt",
                size_bytes=len(body.encode("utf-8")), chars=len(body), content=body,
                enabled=True,
            )
            db.add(file_row)
            await db.flush()
            chunks = []
            for i in range(6):
                text = f"第{i + 1}条知识：套餐退款政策说明，编号{i + 1}。"
                ch = AIKnowledgeChunk(
                    bot_id=bot.id,
                    file_id=file_row.id,
                    idx=i,
                    text=text,
                    chars=len(text),
                    tokens=kr.tokens_to_str(text),
                    embedding=json.dumps([1.0, float(i) / 10]),
                    embedding_dim=2,
                )
                db.add(ch)
                chunks.append(ch)
            await db.commit()
            chunk_ids = [c.id for c in chunks]

            print("\n[3] 精排成功只取 3 条证据；未配置/失败保留 RRF 5 条")
            kr.FULL_INJECT_LIMIT = 1
            kr.FALLBACK_FULL_LIMIT = 0
            for cid in chunk_ids:
                chunk_obj = await db.get(AIKnowledgeChunk, cid)
                chunk_obj.embedding = None  # 强制后面 cache 测试前后互不影响，重排测试走 fake vector

            async def fake_vector(session, wanted_bot, query, model, top_k=5):
                return [(cid, 0.9 - i * 0.02) for i, cid in enumerate(chunk_ids)]

            ke.search_scored = fake_vector

            seen_rerank: list[dict] = []

            async def fake_rerank(model, query, documents, top_n):
                # 候选池默认按 RRF 的 6 个块；这里按「精排分」反序挑前 3 个块
                seen_rerank.append({"docs": len(documents), "top_n": top_n})
                return [(3, 0.99), (1, 0.88), (0, 0.77), (2, 0.2), (4, 0.1), (5, 0.01)][:top_n]

            rr.rerank = fake_rerank
            ctx_re = await kr.retrieve_context(db, bot.id, "套餐退款政策", top_k=kr.TOP_K)
            check("rerank 成功时最终来源从 5 条降到 3 条", ctx_re.rerank_used is True and len(ctx_re.sources) == 3, f"rerank={ctx_re.rerank_used} chunks={len(ctx_re.sources)}")
            check("rerank 只请求 top_n=3 并按分数顺序取块", seen_rerank == [{"docs": 6, "top_n": 3}] and [s.paragraph for s in ctx_re.sources] == [4, 2, 1], f"{seen_rerank} / {[s.paragraph for s in ctx_re.sources]}")
            check("来源编号按最终 3 条重新编号 S1..S3", [s.source_id for s in ctx_re.sources] == ["S1", "S2", "S3"])

            async def broken_rerank(model, query, documents, top_n):
                return None

            rr.rerank = broken_rerank
            ctx_fallback = await kr.retrieve_context(db, bot.id, "套餐退款政策", top_k=kr.TOP_K)
            check("精排失败时降级保留 RRF 的 5 条", ctx_fallback.rerank_used is False and len(ctx_fallback.sources) == 5, f"rerank={ctx_fallback.rerank_used} chunks={len(ctx_fallback.sources)}")
            check("精排上下文比 RRF 5 条明显更短（省 token）", len(ctx_re.text) < len(ctx_fallback.text) * 0.7, f"{len(ctx_re.text)} vs {len(ctx_fallback.text)}")
            check("精排成功/失败两种情况检索延迟都有记录", ctx_re.latency_ms >= 0 and ctx_fallback.latency_ms >= 0)

            print("\n[4] 纯寒暄跳过知识库检索；真实问题仍走检索")
            calls: list[str] = []

            async def spy_retrieve(session, wanted_bot, query, top_k=5):
                calls.append(query)
                return await real_retrieve(session, wanted_bot, query, top_k=top_k)

            kr.retrieve_context = spy_retrieve
            rr.rerank = fake_rerank
            prompt_small, ctx_small = await ai_gateway.build_system_prompt(db, cfg, "你好呀！")
            check("寒暄不调用检索/精排", calls == [] and ctx_small.mode == "off" and ctx_small.hit is False, f"calls={calls} mode={ctx_small.mode}")
            check("寒暄提示词不含知识库正文与引用规则", "### 知识库" not in prompt_small and "引用规则（知识库）" not in prompt_small and "第1条知识" not in prompt_small)
            prompt_real, ctx_real = await ai_gateway.build_system_prompt(db, cfg, "套餐退款政策是什么？")
            check("带真实问题的句子仍检索命中", calls == ["套餐退款政策是什么？"] and ctx_real.mode == "retrieval" and ctx_real.hit is True and len(ctx_real.sources) == 3, f"calls={calls} mode={ctx_real.mode} chunks={len(ctx_real.sources)}")
            check("真实问题提示词含知识库与来源编号", "### 知识库" in prompt_real and "[S1] 文件：《知识.txt》" in prompt_real)

            print("\n[5] 查询向量缓存：同模型同问题只调用一次 embedding")
            ke.embed = real_embed
            ke.search_scored = real_vector_search
            ke.clear_query_cache()
            for cid, vec in zip(chunk_ids, ([1.0, 0.0], [0.9, 0.1], [0.2, 0.8], [0.1, 0.2], [0.3, 0.4], [0.0, 1.0])):
                row = await db.get(AIKnowledgeChunk, cid)
                row.embedding = json.dumps(vec)
                row.embedding_dim = 2
            await db.commit()
            embed_calls: list[str] = []

            async def fake_embed_once(model, texts):
                embed_calls.extend(texts)
                # 每条查询都给一个和所有块非正交的固定向量，确保有召回
                return [[1.0, 0.0] for _ in texts]

            ke.embed = fake_embed_once
            first = await ke.search_scored(db, bot.id, "套餐价格怎么算", emb_model, top_k=3)
            second = await ke.search_scored(db, bot.id, "套餐价格怎么算", emb_model, top_k=3)
            check("首次查询有向量召回", len(first) == 3 and all(v > 0 for _, v in first), str(first))
            check("同问题第二次命中缓存、不再调用 embedding", len(embed_calls) == 1 and second == first, f"embed_calls={embed_calls}")
            await ke.search_scored(db, bot.id, "退款多久到账", emb_model, top_k=3)
            check("不同问题仍会调用 embedding", len(embed_calls) == 2, str(embed_calls))
            ai_gateway.reset_runtime_state()
            await ke.search_scored(db, bot.id, "套餐价格怎么算", emb_model, top_k=3)
            check("重置运行时/清缓存后重新计算", len(embed_calls) == 3, str(embed_calls))

            print("\n[6] 上游 HTTP 连接池复用与关闭重建")
            c1 = get_http_client()
            c2 = get_http_client()
            check("同一事件循环复用同一个 AsyncClient", c1 is c2 and not c1.is_closed)
            await close_http_client()
            check("关闭后客户端已 release", c1.is_closed)
            c3 = get_http_client()
            check("关闭后再次获取会新建可用客户端", c3 is not c1 and not c3.is_closed)
            await close_http_client()

        finally:
            settings.AI_HISTORY_CHAR_BUDGET = old_budget
            settings.AI_HISTORY_MESSAGE_CHARS = old_msg_chars
            ke.embed = real_embed
            ke.search_scored = real_vector_search
            kr.retrieve_context = real_retrieve
            rr.rerank = real_rerank
            kr.FULL_INJECT_LIMIT = real_full_limit
            kr.FALLBACK_FULL_LIMIT = real_fallback_limit
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot_db_id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot_db_id))
            await db.execute(delete(Bot).where(Bot.id == bot_db_id))
            await db.execute(delete(AIModel).where(AIModel.code.in_(model_codes)))
            await db.execute(delete(User).where(User.id == user_db_id))
            await db.commit()
            try:
                await close_http_client()
            except Exception:
                pass
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
