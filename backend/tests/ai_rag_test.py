"""知识库切块检索 + 自动切换自测。

三个关键行为：

1. 小知识库全量拼（检索反而会漏掉关键段）；
2. 大知识库只拼命中的块（全量必然被截断）；
3. **检索要真的命中相关内容**，不能随便返回前几块凑数。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.api.v1.endpoints.ai_chat import _store_chunks
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import AIKnowledgeChunk, AIKnowledgeFile, BotAIConfig
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import knowledge_rag as kr
from app.services.ai_gateway import build_system_text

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
        print(f"[迁移] {ddl}")

    print("\n[1] 切块")
    long_text = "退款政策：下单后 7 天内可无理由退款，需保持商品完好。\n\n" * 20
    chunks = kr.split_text(long_text)
    check("长文本被切成多块", len(chunks) > 1, f"{len(chunks)} 块")
    check("每块不超硬上限", all(len(c) <= 800 for c in chunks), str(max(len(c) for c in chunks)))
    check("短文本不切", len(kr.split_text("一句话")) == 1)

    print("\n[2] 分词")
    toks = kr.tokenize("退款政策怎么走")
    check("中文出 2-gram", "退款" in toks and "政策" in toks, str(toks))
    check("英文按单词", "refund" in kr.tokenize("refund policy"), str(kr.tokenize("refund")))
    check("纯标点无 token", kr.tokenize("！！！") == [])

    print("\n[3] 排序：命中相关内容，不返回不相关块")
    docs = [
        (1, kr.tokens_to_str("退款政策：7 天内可无理由退款"), 30),
        (2, kr.tokens_to_str("物流说明：全国包邮，偏远地区除外"), 25),
        (3, kr.tokens_to_str("发票申请：联系客服开具电子发票"), 22),
    ]
    hits = kr.rank("退款怎么申请", docs, top_k=2)
    check("命中退款块", 1 in hits, str(hits))
    check("物流块不在结果里", 2 not in hits, str(hits))
    # 换个更精确的问法，退款块应该排第一
    precise = kr.rank("无理由退款", docs, top_k=2)
    check("精确问法时退款块排首位", precise and precise[0] == 1, str(precise))

    print("\n[4] 自动切换：小库全量 / 大库检索")
    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"airag_{stamp}",
            email=f"airag_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"airag_{stamp}",
            bot_secret="enc:test",
            bot_name="RAG 测试机",
        )
        db.add(bot)
        await db.flush()
        cfg = BotAIConfig(bot_id=bot.id, enabled=True, system_prompt="你是客服")
        db.add(cfg)
        await db.commit()

        try:
            # --- 开关关闭 ---
            small_text = "退款政策：下单后 7 天内可无理由退款。"
            f1 = AIKnowledgeFile(
                bot_id=bot.id, filename="小资料.txt", ext=".txt",
                size_bytes=len(small_text.encode()), chars=len(small_text),
                content=small_text,
            )
            db.add(f1)
            await db.flush()
            _store_chunks(db, bot.id, f1.id, small_text)
            await db.commit()

            text_off = await build_system_text(db, cfg, "退款")
            check("开关关闭时不含知识库", "小资料.txt" not in text_off, text_off[:60])

            # --- 开关打开，小知识库 → 全量 ---
            cfg.knowledge_enabled = True
            await db.commit()
            text_small = await build_system_text(db, cfg, "退款")
            check("小知识库全量拼接", "小资料.txt" in text_small)
            check("正文在里面", "7 天内可无理由退款" in text_small)

            # --- 换成大知识库 → 走检索 ---
            await db.execute(delete(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot.id))
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot.id))
            await db.commit()

            sections = {
                "退款政策.txt": "退款政策：下单后 7 天内可无理由退款。\n\n",
                "物流说明.txt": "物流说明：全国包邮，新疆西藏需补运费。\n\n",
                "发票说明.txt": "发票说明：联系客服开具电子发票，3 个工作日。\n\n",
            }
            total = 0
            for name, body in sections.items():
                # 每份约 5000 字，合计远超 8000 的全量阈值
                content = body * 200
                row = AIKnowledgeFile(
                    bot_id=bot.id, filename=name, ext=".txt",
                    size_bytes=len(content.encode()), chars=len(content),
                    content=content,
                )
                db.add(row)
                await db.flush()
                _store_chunks(db, bot.id, row.id, content)
                total += len(content)
            await db.commit()

            all_chars = await kr.total_chars(db, bot.id)
            check(
                "总字数已超全量阈值",
                all_chars > kr.FULL_INJECT_LIMIT,
                f"{all_chars} > {kr.FULL_INJECT_LIMIT}",
            )

            text_big = await build_system_text(db, cfg, "退款怎么申请")
            check("大知识库走检索（不是全量）", len(text_big) < all_chars, f"{len(text_big)} vs {all_chars}")
            check("命中了退款内容", "退款政策" in text_big or "无理由退款" in text_big, text_big[:80])
            check(
                "没把三份资料全塞进去",
                not ("物流说明" in text_big and "发票说明" in text_big),
                text_big[:200],
            )

            text_logistics = await build_system_text(db, cfg, "新疆要补运费吗")
            check(
                "换个问题命中另一份资料",
                "物流" in text_logistics or "运费" in text_logistics,
                text_logistics[:100],
            )

            text_none = await build_system_text(db, cfg, "今天天气怎么样")
            # 这是刻意的设计：检索零命中时，只要量还可控就退回全量。
            # 宁可多花 token，也不要让用户看到「文档里没查到」——
            # 词不匹配（问「定价」/ 文档写「多少钱」）和真无关，代码分不出来。
            check(
                "检索失败时退回全量（保证能答，不是答不知道）",
                "退款政策" in text_none or "物流" in text_none,
                text_none[:80],
            )

        finally:
            await db.execute(delete(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot.id))
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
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
