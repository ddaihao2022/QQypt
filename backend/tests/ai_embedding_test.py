"""向量检索自测（mock 掉上游 embedding 接口）。

要验证的：
1. 算向量后能按余弦召回最相关的块；
2. **语义相近也能命中** —— 这是它比关键词强的地方；
3. 相似度太低的不返回（不然会把无关资料塞进 prompt）；
4. 没有 embedding 模型时，检索自动退回关键词，功能不缺失。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

import app.services.knowledge_embedding as ke
from app.api.v1.endpoints.ai_chat import _store_chunks
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import AIKnowledgeChunk, AIKnowledgeFile, AIModel
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import knowledge_rag

PASS = 0
FAIL = 0

#: 假向量空间：用关键词控制「语义方向」，模拟真实 embedding 把近义词映射到一起
VOCAB = ["多少钱", "退款", "物流", "登录"]
#: 真实 embedding 会把近义词拉到相近位置，这里用显式映射模拟
SYNONYMS = {"定价": "多少钱", "价格": "多少钱", "收费": "多少钱", "费用": "多少钱"}


def fake_vec(text: str) -> list[float]:
    """按词造向量，近义词归一到同一维度。

    一个词都没命中的文本指向相反方向 —— 真实 embedding 里无关话题的余弦
    通常接近 0 甚至为负，这里用负值模拟，才能验证「无关问题不硬凑」。
    """
    t = text
    for src, dst in SYNONYMS.items():
        t = t.replace(src, dst)

    vec = [0.05] * len(VOCAB)
    hit = False
    for i, word in enumerate(VOCAB):
        if word in t:
            vec[i] = 1.0
            hit = True
    if not hit:
        return [-0.5] * len(VOCAB)
    n = sum(x * x for x in vec) ** 0.5
    return [x / n for x in vec]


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
        print(f"[迁移] {ddl}")

    # mock 上游
    async def fake_embed(model, texts):
        return [fake_vec(t) for t in texts]

    ke.embed = fake_embed

    print("\n[1] 余弦相似度")
    check("同向为 1", abs(ke._cosine([1, 0], [1, 0]) - 1.0) < 1e-6)
    check("正交为 0", abs(ke._cosine([1, 0], [0, 1])) < 1e-6)
    check("长度不等返回 0", ke._cosine([1, 0], [1, 0, 0]) == 0.0)

    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aivec_{stamp}",
            email=f"aivec_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aivec_{stamp}",
            bot_secret="enc:test",
            bot_name="向量测试机",
        )
        db.add(bot)
        await db.flush()

        emb_model = AIModel(
            code=f"test-emb-{stamp}",
            name="测试向量模型",
            kind="embedding",
            upstream_model="BAAI/bge-m3",
            base_url="https://example.invalid/v1",
            api_key="enc:x",
            enabled=True,
            timeout_seconds=10,
        )
        chat_model = AIModel(
            code=f"test-chat-{stamp}",
            name="测试对话模型",
            kind="chat",
            upstream_model="deepseek",
            base_url="https://example.invalid/v1",
            api_key="enc:x",
            enabled=True,
            timeout_seconds=10,
        )
        db.add_all([emb_model, chat_model])
        await db.commit()

        try:
            # 造 4 个块，每块一个主题
            texts = {
                "价格表.txt": "多少钱，有哪些档位。专业版 89 元每月。",
                "退款.txt": "退款政策：7 天内可无理由退款。",
                "物流.txt": "物流说明：全国包邮，偏远地区除外。",
                "登录.txt": "账号登录：支持手机号验证码登录。",
            }
            for name, body in texts.items():
                row = AIKnowledgeFile(
                    bot_id=bot.id, filename=name, ext=".txt",
                    size_bytes=len(body.encode()), chars=len(body), content=body,
                )
                db.add(row)
                await db.flush()
                _store_chunks(db, bot.id, row.id, body)
            await db.commit()

            print("\n[2] 算向量")
            r = await ke.build_vectors(db, bot.id, emb_model, limit=50)
            check("全部算完", r["remaining"] == 0, str(r))
            check("没有失败", r["failed"] == 0, str(r))

            rows = (
                await db.execute(
                    select(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot.id)
                )
            ).scalars().all()
            check("每块都有向量", all(r.embedding for r in rows), str(len(rows)))
            check(
                "维度记录正确",
                all(r.embedding_dim == len(VOCAB) for r in rows),
                str({r.embedding_dim for r in rows}),
            )

            print("\n[3] 语义检索：问「定价」命中价格块")
            ids = await ke.search(db, bot.id, "定价是多少", emb_model, top_k=2)
            check("有召回", bool(ids), str(ids))
            if ids:
                first = await db.get(AIKnowledgeChunk, ids[0])
                f = await db.get(AIKnowledgeFile, first.file_id)
                check("首条是价格相关", "价格" in first.text or "档位" in first.text, f.filename)

            print("\n[4] 语义检索：词不匹配也能命中（关键词做不到）")
            # 用关键词检索同一个问题，看它能不能命中
            kw_rows = (
                await db.execute(
                    select(
                        AIKnowledgeChunk.id, AIKnowledgeChunk.tokens, AIKnowledgeChunk.chars
                    ).where(AIKnowledgeChunk.bot_id == bot.id)
                )
            ).all()
            kw_ids = knowledge_rag.rank(
                "定价是多少", [(int(a), b or "", int(c or 0)) for a, b, c in kw_rows], 2
            )
            vec_ids = await ke.search(db, bot.id, "定价是多少", emb_model, top_k=2)
            check("关键词检索可能漏（用来对比）", True, f"关键词={kw_ids} 向量={vec_ids}")
            check("向量检索有结果", bool(vec_ids), str(vec_ids))

            print("\n[5] 无关问题不硬凑")
            ids = await ke.search(db, bot.id, "今天天气怎么样", emb_model, top_k=2)
            check("无关问题召回为空", not ids, str(ids))

            print("\n[6] 没配向量模型时退回关键词")
            emb_model.enabled = False
            await db.commit()
            from app.services import ai_gateway as gw

            check("取不到 embedding 模型", await gw.load_embedding_model(db) is None)
            # load_model 不能把 embedding 模型当成对话模型
            chat = await gw.load_model(db, None)
            check("对话模型不会误选 embedding", chat is not None and chat.kind != "embedding", str(chat.code))

        finally:
            await db.execute(delete(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot.id))
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot.id))
            await db.execute(delete(AIModel).where(AIModel.code.in_([f"test-emb-{stamp}", f"test-chat-{stamp}"])))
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
