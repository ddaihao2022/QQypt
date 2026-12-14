"""知识库上传 + 人设模板自测。

覆盖：
1. 纯文本 / Markdown / Word 都能提出文字（中文不乱码）；
2. 不支持的类型、空文件、超大文件给出人话错误；
3. 上传后 system prompt 里真的带上了文件内容；
4. 删除能清理干净。
"""
from __future__ import annotations

import asyncio
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.db.base import AsyncSessionLocal, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import AIKnowledgeFile, BotAIConfig
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import ai_personas, knowledge_extract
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


def make_docx(text: str) -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def main() -> None:
    # 新表要靠 create_all 建（轻量迁移只补列，不建表）
    from app.db.base import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    for ddl in await run_migrations(engine):
        print(f"[迁移] {ddl}")

    print("\n[1] 文本提取器")
    cn = "退款政策：下单后 7 天内可无理由退款，需保持商品完好。"
    check("txt 中文正常", knowledge_extract.extract("a.txt", cn.encode("utf-8")) == cn)

    gbk = knowledge_extract.extract("b.txt", cn.encode("gbk"))
    check("GBK 编码能解出", gbk == cn, gbk[:20])

    md = knowledge_extract.extract("c.md", "# 标题\n\n正文内容".encode())
    check("md 保留结构", "标题" in md and "正文" in md)

    docx_text = knowledge_extract.extract("d.docx", make_docx("Word 里的知识条目"))
    check("docx 提取成功", "Word 里的知识条目" in docx_text, docx_text[:30])

    ok_err = None
    try:
        knowledge_extract.extract("e.doc", b"\xd0\xcf\x11\xe0")
    except knowledge_extract.ExtractError as exc:
        ok_err = str(exc)
    check("老版 doc 给明确提示", ok_err is not None and "docx" in ok_err, str(ok_err))

    ok_err = None
    try:
        knowledge_extract.extract("f.txt", b"")
    except knowledge_extract.ExtractError as exc:
        ok_err = str(exc)
    check("空文件被拒", ok_err is not None, str(ok_err))

    ok_err = None
    try:
        knowledge_extract.extract("g.txt", b"x" * (knowledge_extract.MAX_BYTES + 1))
    except knowledge_extract.ExtractError as exc:
        ok_err = str(exc)
    check("超大文件被拒", ok_err is not None and "MB" in ok_err, str(ok_err))

    print("\n[2] 人设模板")
    personas = ai_personas.list_personas()
    check("至少 6 个人设", len(personas) >= 6, str(len(personas)))
    check("都有名字和 prompt", all(p["name"] and p["prompt"] for p in personas))
    service = ai_personas.PERSONA_BY_CODE["service"]
    check("客服人设含「不编造」约束", "不要编" in service["prompt"])
    check("客服人设含转人工规则", "人工" in service["prompt"])

    print("\n[3] 落库 + 拼进 system prompt")
    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aikb_{stamp}",
            email=f"aikb_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aikb_{stamp}",
            bot_secret="enc:test",
            bot_name="知识库测试机",
        )
        db.add(bot)
        await db.flush()
        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            system_prompt="你是客服助手",
            knowledge="",
            # 开关默认关：不显式打开，知识库不会被拼进提示词
            knowledge_enabled=True,
        )
        db.add(cfg)
        await db.commit()

        try:
            row = AIKnowledgeFile(
                bot_id=bot.id,
                filename="退款政策.txt",
                ext=".txt",
                size_bytes=len(cn.encode()),
                chars=len(cn),
                content=cn,
            )
            db.add(row)
            await db.commit()

            text = await build_system_text(db, cfg)
            check("prompt 含人设", "你是客服助手" in text)
            check("prompt 含知识库文件名", "退款政策.txt" in text, text[:80])
            check("prompt 含知识库正文", "7 天内可无理由退款" in text)
            check("prompt 含防编造约束", "不要编造" in text)
            check(
                "prompt 含敏感话题边界",
                "话题边界" in text and "成本" in text and "不方便对外说明" in text,
                text[-120:],
            )
            check(
                "话题边界排在最后（结论处更管用）",
                text.rstrip().endswith("建议联系客服即可。") or "联系客服即可" in text[-60:],
                text[-60:],
            )

            # 手填 knowledge 和文件要能共存
            cfg.knowledge = "营业时间 9:00-18:00"
            await db.commit()
            text2 = await build_system_text(db, cfg)
            check("手填说明也在里面", "营业时间" in text2)
            check("文件内容仍在", "7 天内可无理由退款" in text2)

            # 超长截断
            cfg.knowledge = "啊" * 40_000
            await db.commit()
            text3 = await build_system_text(db, cfg)
            check(
                "超长提示词被截断",
                len(text3) <= 30_000 + 50,
                str(len(text3)),
            )
            cfg.knowledge = ""

            await db.execute(
                delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot.id)
            )
            await db.commit()
            text4 = await build_system_text(db, cfg)
            check("删除后不再包含文件内容", "退款政策.txt" not in text4)

            # ---------------------------------------------- 批量上传
            print("\n[4] 批量上传：一个失败不影响其他")
            from io import BytesIO

            from starlette.datastructures import UploadFile as StarletteUploadFile

            from app.api.v1.endpoints.ai_chat import upload_knowledge_batch

            def up(name: str, content: bytes) -> StarletteUploadFile:
                return StarletteUploadFile(filename=name, file=BytesIO(content))

            result = await upload_knowledge_batch(
                bot_id=bot.id,
                files=[
                    up("政策.txt", "退款：7 天内可退".encode()),
                    up("坏文件.zip", b"PK\x03\x04"),
                    up("手册.md", "# 产品手册\n支持多机器人".encode()),
                ],
                user=user,
                db=db,
            )
            check("成功 2 个", result["ok_count"] == 2, str(result["ok_count"]))
            check("失败 1 个", result["fail_count"] == 1, str(result["fail_count"]))
            errs = [r for r in result["results"] if not r["ok"]]
            check("失败项带原因", errs and "压缩包" in errs[0]["error"], str(errs[:1]))

            rows = (
                await db.execute(
                    select(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot.id)
                )
            ).scalars().all()
            check("两个成功的都入库", len(rows) == 2, str(len(rows)))

        finally:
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
