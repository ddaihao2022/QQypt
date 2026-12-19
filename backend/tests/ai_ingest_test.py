"""摄取增强自测：表格结构保留 + FAQ 自动生成 / 批量增量 / 关键词召回。

覆盖：
1. txt/md/编码/报错等既有文本提取语义不变；
2. csv/xlsx/docx 输出 Markdown 管道表格：表头、分隔行、空单元格、列对齐、文档顺序；
3. FAQ 响应的健壮 JSON 解析（代码块、解释文字、包装对象、单对象、尾逗号、单引号、多个对象等）；
4. FAQ 上游调用（OpenAI 兼容 /chat/completions + Bearer 鉴权）与异常降级不抛出；
5. build_faq_batch 增量批次统计、失败也标记不重试、重跑替换旧 FAQ 不重复；
6. search_faqs_scored 只召回启用文件、按相关度降序、limit 生效、停用即时失效。

运行（在 backend 目录）：
    venv/Scripts/python.exe tests/ai_ingest_test.py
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
try:  # Windows 控制台默认 GBK，✓/中文直接打印会 UnicodeEncodeError
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

from sqlalchemy import delete, select

from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIModel,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import knowledge_extract, knowledge_faq, knowledge_rag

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


def _dummy_model(**overrides) -> AIModel:
    data = dict(
        code="faq-test",
        name="FAQ 测试模型",
        base_url="https://api.example.com/v1/",
        upstream_model="qwen-test",
        api_key="enc",
        timeout_seconds=9,
    )
    data.update(overrides)
    return AIModel(**data)


# --------------------------------------------------------------------------- #
# [1] 文本 / 表格提取
# --------------------------------------------------------------------------- #
def test_extract_tables() -> None:
    print("\n[1] 文本 / 表格提取")
    cn = "退款政策：下单后 7 天内可无理由退款，需保持商品完好。"
    check("txt 中文正常", knowledge_extract.extract("a.txt", cn.encode("utf-8")) == cn)
    check("GBK 文本能解出", knowledge_extract.extract("b.txt", cn.encode("gbk")) == cn)
    md = knowledge_extract.extract("c.md", "# 标题\n\n正文内容".encode())
    check("md 保留结构", "标题" in md and "正文" in md)

    # -------- 既有报错语义不变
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

    # -------- CSV：Markdown 管道表格 + 空单元格 + 列对齐
    csv_out = knowledge_extract.extract(
        "price.csv", "产品,价格,备注\n基础版,9.9,\n专业版,29.9,含发票\n".encode("utf-8")
    )
    expected_csv = "\n".join(
        [
            "| 产品 | 价格 | 备注 |",
            "| --- | --- | --- |",
            "| 基础版 | 9.9 |  |",
            "| 专业版 | 29.9 | 含发票 |",
        ]
    )
    check(
        "CSV 输出 Markdown 表格（表头/分隔行/空单元格）",
        csv_out == expected_csv,
        csv_out,
    )

    quoted = '名称,说明\nA,"含,逗号"\nB,"第一行\n第二行"\nC,"a|b"\n'
    csv_quoted = knowledge_extract.extract("q.csv", quoted.encode("utf-8"))
    check("CSV 带引号的逗号不拆列", "| A | 含,逗号 |" in csv_quoted, csv_quoted)
    check(
        "CSV 单元格内换行转 <br>",
        "| B | 第一行<br>第二行 |" in csv_quoted,
        csv_quoted,
    )
    check("CSV 竖线被转义不冲列", "| C | a\\|b |" in csv_quoted, csv_quoted)

    gbk_csv = knowledge_extract.extract("g.csv", "名称,数量\n苹果,3\n".encode("gbk"))
    check(
        "GBK CSV 正常解码并成表",
        "| 名称 | 数量 |" in gbk_csv and "| 苹果 | 3 |" in gbk_csv,
        gbk_csv,
    )

    # -------- XLSX：多工作表、表头、局部空单元格、全空行跳过、顺序保留
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "产品表"
    ws.append(["产品", "分类", "价格", "备注"])
    ws.append(["基础版", None, 9.9, None])
    ws.append([None, None, None, None])
    ws.append(["专业版", "工具", 29.9, "含发票"])
    ws2 = wb.create_sheet("售后")
    ws2.append(["问题", "答案"])
    ws2.append(["退款", "7 天"])
    buf = io.BytesIO()
    wb.save(buf)
    xlsx_out = knowledge_extract.extract("price.xlsx", buf.getvalue())
    expected_xlsx = "\n".join(
        [
            "### 产品表",
            "",
            "| 产品 | 分类 | 价格 | 备注 |",
            "| --- | --- | --- | --- |",
            "| 基础版 |  | 9.9 |  |",
            "| 专业版 | 工具 | 29.9 | 含发票 |",
            "",
            "### 售后",
            "",
            "| 问题 | 答案 |",
            "| --- | --- |",
            "| 退款 | 7 天 |",
        ]
    )
    check(
        "XLSX 多工作表 Markdown 表格/空单元格/顺序",
        xlsx_out == expected_xlsx,
        xlsx_out,
    )

    # -------- DOCX：段落 → 表格 → 段落 保持真实顺序；空单元格保留
    import docx

    d = docx.Document()
    d.add_paragraph("退款说明前文")
    table = d.add_table(rows=3, cols=3)
    for col, text in enumerate(["项目", "说明", "备注"]):
        table.cell(0, col).text = text
    table.cell(1, 0).text = "退款"
    table.cell(1, 1).text = "7 天"
    # (1, 2) 留空 → 应保留为空的备注列
    table.cell(2, 0).text = "发票"
    table.cell(2, 1).text = "含税"
    table.cell(2, 2).text = "月结"
    d.add_paragraph("表格后的补充说明")
    buf = io.BytesIO()
    d.save(buf)
    docx_out = knowledge_extract.extract("manual.docx", buf.getvalue())
    expected_block = "\n".join(
        [
            "| 项目 | 说明 | 备注 |",
            "| --- | --- | --- |",
            "| 退款 | 7 天 |  |",
            "| 发票 | 含税 | 月结 |",
        ]
    )
    check("docx 表格输出 Markdown 并保留空单元格", expected_block in docx_out, docx_out)
    pos_before = docx_out.find("退款说明前文")
    pos_table = docx_out.find("| 项目 | 说明 | 备注 |")
    pos_after = docx_out.find("表格后的补充说明")
    check(
        "docx 段落与表格保持文档真实顺序",
        0 <= pos_before < pos_table < pos_after,
        f"{pos_before}/{pos_table}/{pos_after}",
    )

    d2 = docx.Document()
    t2 = d2.add_table(rows=2, cols=3)
    t2.cell(0, 0).merge(t2.cell(0, 1))
    t2.cell(0, 0).text = "合并表头"
    t2.cell(0, 2).text = "备注"
    t2.cell(1, 0).text = "A"
    t2.cell(1, 1).text = "B"
    t2.cell(1, 2).text = "C"
    buf2 = io.BytesIO()
    d2.save(buf2)
    docx_merged = knowledge_extract.extract("merged.docx", buf2.getvalue())
    check(
        "docx 合并单元格不重复占列",
        "| 合并表头 |  | 备注 |" in docx_merged and "| A | B | C |" in docx_merged,
        docx_merged,
    )


# --------------------------------------------------------------------------- #
# [2] FAQ JSON 解析
# --------------------------------------------------------------------------- #
def test_parse_faqs() -> None:
    print("\n[2] FAQ 响应 JSON 解析（健壮性）")
    parse = knowledge_faq._parse_faqs

    out = parse('[{"question":" 怎么退款 ","answer":" 7 天内可退 "}]')
    check(
        "标准数组解析并去空白",
        out == [{"question": "怎么退款", "answer": "7 天内可退"}],
        str(out),
    )

    three = json.dumps(
        [
            {"question": "Q1", "answer": "A1"},
            {"question": "Q2", "answer": "A2"},
            {"question": "Q3", "answer": "A3"},
        ],
        ensure_ascii=False,
    )
    out = parse(three)
    check("最多保留 2 条", len(out) == 2 and [x["question"] for x in out] == ["Q1", "Q2"], str(out))

    dup = json.dumps(
        [
            {"question": "怎么退款", "answer": "A"},
            {"question": "怎么退款", "answer": "B"},
            {"question": "多久发货", "answer": "C"},
        ],
        ensure_ascii=False,
    )
    out = parse(dup)
    check(
        "重复问题去重",
        len(out) == 2 and out[0]["question"] == "怎么退款" and out[1]["question"] == "多久发货",
        str(out),
    )

    fenced = (
        "好的，以下是结果：\n```json\n"
        + json.dumps(
            [
                {"question": "怎么退款", "answer": "7 天内可退"},
                {"question": "多久发货", "answer": "48 小时内"},
            ],
            ensure_ascii=False,
        )
        + "\n```\n希望有帮助"
    )
    out = parse(fenced)
    check("代码块 + 前后解释文字可解析", len(out) == 2 and out[0]["question"] == "怎么退款", str(out))

    out = parse('{"faqs":[{"question":"Q","answer":"A"}]}')
    check("包装对象 {faqs:[...]}", out == [{"question": "Q", "answer": "A"}], str(out))

    out = parse('{"question":"Q","answer":"A"}')
    check("单个对象", out == [{"question": "Q", "answer": "A"}], str(out))

    out = parse('[{"question":"Q","answer":"A"},]')
    check("尾随逗号", out == [{"question": "Q", "answer": "A"}], str(out))

    out = parse("[{'question': 'Q', 'answer': 'A'}]")
    check("Python 风格单引号", out == [{"question": "Q", "answer": "A"}], str(out))

    out = parse("{“question”：“问题”，“answer”：“答案”}")
    check("中文引号作 JSON 定界符", out == [{"question": "问题", "answer": "答案"}], str(out))

    out = parse('{"question":"什么是“退款”","answer":"七天内可退"}')
    check(
        "中文引号在正文值里不被破坏",
        out == [{"question": "什么是“退款”", "answer": "七天内可退"}],
        str(out),
    )

    out = parse('[{"q":"问题","a":"答案"}]')
    check("q/a 别名", out == [{"question": "问题", "answer": "答案"}], str(out))

    out = parse('[{"question":"缺答案"},{"question":"Q2","answer":"A2"}]')
    check("缺字段的项被丢弃", out == [{"question": "Q2", "answer": "A2"}], str(out))

    out = parse('[{"question":"   ","answer":"答案"}]')
    check("空白问题被丢弃", out == [], str(out))

    check("合法空数组返回 []", parse("[]") == [])
    check("空文本返回 []", parse("") == [])

    multi = '{"question":"问题一","answer":"答案一"}\n{"question":"问题二","answer":"答案二"}'
    out = parse(multi)
    check(
        "多个对象换行拼接",
        len(out) == 2 and [x["question"] for x in out] == ["问题一", "问题二"],
        str(out),
    )

    raised = False
    try:
        parse("抱歉，我无法回答这个问题。")
    except ValueError:
        raised = True
    check("非 JSON 文本抛 ValueError（由上层降级）", raised)


# --------------------------------------------------------------------------- #
# [3] FAQ 网络调用 / 生成降级
# --------------------------------------------------------------------------- #
async def test_generate_and_call() -> None:
    print("\n[3] FAQ 生成：网络调用约定与异常降级")
    model = _dummy_model()

    # -------- _call：伪造 httpx.AsyncClient，验证 URL / Bearer / 请求体 / 失败返回 None
    captured: dict = {}

    class FakeResponse:
        def __init__(self, status: int = 200, content: str = "[]"):
            self.status_code = status
            self.text = '{"error":"upstream"}' if status >= 400 else ""
            self._content = content

        def json(self):
            return {"choices": [{"message": {"content": self._content}}]}

    class FakeClient:
        def __init__(self, timeout=None, trust_env=None):
            captured["timeout"] = timeout
            captured["trust_env"] = trust_env

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return FakeResponse(
                status=captured.get("status", 200),
                content='[{"question":"Q","answer":"A"}]',
            )

    real_client = knowledge_faq.httpx.AsyncClient
    real_decrypt = knowledge_faq.decrypt_secret
    knowledge_faq.decrypt_secret = lambda value: "sk-test" if value == "enc" else ""
    knowledge_faq.httpx.AsyncClient = FakeClient
    try:
        raw = await knowledge_faq._call(model, "知识内容")
        check(
            "_call 走 OpenAI 兼容 /chat/completions 并带 Bearer 鉴权",
            captured.get("url") == "https://api.example.com/v1/chat/completions"
            and (captured.get("headers") or {}).get("Authorization") == "Bearer sk-test",
            f"{captured.get('url')} / {captured.get('headers')}",
        )
        payload = captured.get("payload") or {}
        messages = payload.get("messages") or [{}]
        check(
            "_call 请求体含模型 / 内容 / 非流式参数",
            payload.get("model") == "qwen-test"
            and payload.get("stream") is False
            and payload.get("max_tokens", 0) > 0
            and "知识内容" in (messages[0].get("content") or ""),
            str(payload)[:160],
        )
        check("_call 超时取模型配置", captured.get("timeout") == 9.0, str(captured.get("timeout")))
        parsed = knowledge_faq._parse_faqs(raw or "")
        check("_call 返回 choices 内容可解析", parsed == [{"question": "Q", "answer": "A"}], str(parsed))

        captured["status"] = 502
        err_raw = await knowledge_faq._call(model, "知识内容")
        check("_call HTTP 错误返回 None 不抛出", err_raw is None, str(err_raw))

        captured["status"] = 200
        captured["url"] = None
        no_key_model = _dummy_model(api_key="")
        none_raw = await knowledge_faq._call(no_key_model, "知识内容")
        check("_call 没有可用密钥直接返回 None", none_raw is None and captured.get("url") is None)
    finally:
        knowledge_faq.httpx.AsyncClient = real_client
        knowledge_faq.decrypt_secret = real_decrypt

    # -------- generate_for_chunk：用假 _call 验证成功 / 空文本 / 异常 / 非 JSON 降级
    original_call = knowledge_faq._call
    calls: list[str] = []

    async def ok_call(m, text):
        calls.append(text)
        return (
            '```json\n[{"question":"怎么退款","answer":"7 天内可无理由退款"},'
            '{"question":"发票怎么开","answer":"支持电子发票"}]\n```'
        )

    knowledge_faq._call = ok_call
    try:
        items = await knowledge_faq.generate_for_chunk(model, "退款 7 天内可无理由退款；发票支持电子发票")
        check(
            "generate_for_chunk 返回 [{question,answer}] 且 <=2",
            len(items) == 2
            and items[0] == {"question": "怎么退款", "answer": "7 天内可无理由退款"}
            and isinstance(items[1].get("answer"), str),
            str(items),
        )
        calls.clear()
        empty_items = await knowledge_faq.generate_for_chunk(model, "   ")
        check("空正文不调模型直接返回 []", empty_items == [] and not calls, str(calls))

        async def boom_call(m, text):
            raise RuntimeError("boom")

        knowledge_faq._call = boom_call
        got = await knowledge_faq.generate_for_chunk(model, "任意内容")
        check("上游异常不抛出，返回 []", got == [], str(got))

        async def none_call(m, text):
            return None

        knowledge_faq._call = none_call
        got = await knowledge_faq.generate_for_chunk(model, "任意内容")
        check("上游 HTTP 失败返回 []", got == [], str(got))

        async def bad_json_call(m, text):
            return "抱歉，我无法输出 JSON"

        knowledge_faq._call = bad_json_call
        got = await knowledge_faq.generate_for_chunk(model, "任意内容")
        check("模型输出非 JSON 返回 []", got == [], str(got))
    finally:
        knowledge_faq._call = original_call


# --------------------------------------------------------------------------- #
# [4] 落库：批量增量生成 + 关键词召回
# --------------------------------------------------------------------------- #
async def test_faq_database() -> None:
    print("\n[4] FAQ 批量增量生成 + 关键词召回（落库）")
    stamp = int(time.time() * 1000) % 1_000_000_000
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aiing_{stamp}",
            email=f"aiing_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        bot = Bot(
            user_id=user.id,
            bot_appid=f"aiing_{stamp}",
            bot_secret="enc:test",
            bot_name="摄取增强测试机",
        )
        db.add(bot)
        await db.flush()
        await db.commit()
        user_id, bot_id = user.id, bot.id

        try:
            file_on = AIKnowledgeFile(
                bot_id=bot_id,
                filename="售后手册.md",
                ext=".md",
                size_bytes=100,
                chars=100,
                content="退款、发货、发票说明",
                enabled=True,
            )
            db.add(file_on)
            await db.flush()

            texts = [
                "退款：7 天内可无理由退款，3 个工作日到账。",
                "发货：订单在 48 小时内发货。",
                "发票：支持电子发票。",
                "欢迎语：很高兴为您服务。",
            ]
            chunks = []
            for idx, text in enumerate(texts):
                chunk = AIKnowledgeChunk(
                    bot_id=bot_id,
                    file_id=file_on.id,
                    idx=idx,
                    text=text,
                    chars=len(text),
                    tokens=knowledge_rag.tokens_to_str(text),
                )
                db.add(chunk)
                chunks.append(chunk)
            await db.flush()
            c1, c2, c3, c4 = chunks
            c1_id, c2_id, c3_id, c4_id = c1.id, c2.id, c3.id, c4.id

            disabled_file = AIKnowledgeFile(
                bot_id=bot_id,
                filename="已停用资料.md",
                ext=".md",
                size_bytes=20,
                chars=20,
                content="停用资料里的退款说明",
                enabled=False,
            )
            db.add(disabled_file)
            await db.flush()
            disabled_chunk = AIKnowledgeChunk(
                bot_id=bot_id,
                file_id=disabled_file.id,
                idx=0,
                text="退款：停用资料里的说明。",
                chars=13,
                tokens=knowledge_rag.tokens_to_str("退款：停用资料里的说明。"),
                faq_indexed_at=datetime.utcnow(),
            )
            db.add(disabled_chunk)
            await db.commit()
            disabled_file_id = disabled_file.id
            disabled_chunk_id = disabled_chunk.id

            # -------- 用假 _call 驱动真实的 generate_for_chunk / build_faq_batch
            original_call = knowledge_faq._call
            model = _dummy_model()

            async def fake_llm(m, text):
                if "退款" in text:
                    return (
                        '```json\n[{"question":"怎么退款","answer":"7 天内可无理由退款"},'
                        '{"question":"退款多久到账","answer":"3 个工作日到账"}]\n```'
                    )
                if "发货" in text:
                    return '[{"question":"多久发货","answer":"48 小时内发货"}]'
                if "发票" in text:
                    return '[{"question":"能开发票吗","answer":"支持电子发票"}]'
                return "[]"

            knowledge_faq._call = fake_llm
            try:
                r1 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=2)
                check(
                    "首批增量：limit=2 只处理前两块，remaining=1",
                    r1 == {"processed": 2, "faqs": 3, "done": 2, "failed": 0, "remaining": 1},
                    str(r1),
                )

                faq_rows = (
                    (
                        await db.execute(
                            select(AIKnowledgeFAQ)
                            .where(AIKnowledgeFAQ.bot_id == bot_id)
                            .order_by(AIKnowledgeFAQ.id.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                check("首批落库 3 条 FAQ", len(faq_rows) == 3, str(len(faq_rows)))
                by_question = {row.question: row for row in faq_rows}
                refund_faq = by_question.get("怎么退款")
                check(
                    "FAQ 正确关联 bot_id / file_id / source_chunk_id",
                    refund_faq is not None
                    and refund_faq.bot_id == bot_id
                    and refund_faq.file_id == file_on.id
                    and refund_faq.source_chunk_id == c1_id,
                    str(refund_faq and (refund_faq.file_id, refund_faq.source_chunk_id)),
                )
                check(
                    "FAQ.tokens = tokens_to_str(question + ' ' + answer)",
                    refund_faq is not None
                    and refund_faq.tokens
                    == knowledge_rag.tokens_to_str("怎么退款" + " " + "7 天内可无理由退款"),
                    str(refund_faq and refund_faq.tokens),
                )
                check(
                    "FAQ.tokens 非空且含检索词「退款」",
                    refund_faq is not None
                    and "退款" in (refund_faq.tokens or "").split(),
                    str(refund_faq and refund_faq.tokens),
                )
                check(
                    "已处理块写入 faq_indexed_at，未处理块仍为 None",
                    refund_faq is not None
                    and await _faq_stamp(db, c1_id) is not None
                    and await _faq_stamp(db, c2_id) is not None
                    and await _faq_stamp(db, c3_id) is None,
                )

                r2 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=2)
                check(
                    "第二批：1 块成功 + 1 块模型返回 [] 计 failed，remaining=0",
                    r2 == {"processed": 1, "faqs": 1, "done": 2, "failed": 1, "remaining": 0},
                    str(r2),
                )
                check(
                    "模型返回 [] 的块也写 faq_indexed_at",
                    await _faq_stamp(db, c4_id) is not None,
                )

                r3 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=2)
                check(
                    "全部处理完后再调返回全 0",
                    r3 == {"processed": 0, "faqs": 0, "done": 0, "failed": 0, "remaining": 0},
                    str(r3),
                )

                # -------- 网络失败：不抛出、标该块、下次不重复
                c4_row = await db.get(AIKnowledgeChunk, c4_id)
                c4_row.faq_indexed_at = None
                await db.commit()

                async def fail_llm(m, text):
                    raise RuntimeError("上游超时")

                knowledge_faq._call = fail_llm
                r4 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=1)
                check(
                    "上游异常：整批不抛出，failed=1 且 done=1",
                    r4 == {"processed": 0, "faqs": 0, "done": 1, "failed": 1, "remaining": 0},
                    str(r4),
                )
                check("失败的块也被标记，不会死循环", await _faq_stamp(db, c4_id) is not None)
                r5 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=1)
                check("失败块下一批不再重试（done=0）", r5["done"] == 0, str(r5))
                c4_faq_count = len(
                    (
                        await db.execute(
                            select(AIKnowledgeFAQ.id).where(
                                AIKnowledgeFAQ.source_chunk_id == c4_id
                            )
                        )
                    ).all()
                )
                check("失败块没有写入半截 FAQ", c4_faq_count == 0, str(c4_faq_count))

                # -------- 重跑某块：旧 FAQ 被替换而不是重复累加
                c1_row = await db.get(AIKnowledgeChunk, c1_id)
                c1_row.faq_indexed_at = None
                await db.commit()
                knowledge_faq._call = fake_llm
                r6 = await knowledge_faq.build_faq_batch(db, bot_id, model, limit=1)
                check(
                    "重跑单个块只处理该块",
                    r6 == {"processed": 1, "faqs": 2, "done": 1, "failed": 0, "remaining": 0},
                    str(r6),
                )
                c1_faqs = (
                    (
                        await db.execute(
                            select(AIKnowledgeFAQ).where(
                                AIKnowledgeFAQ.source_chunk_id == c1_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                all_enabled_faqs = (
                    (
                        await db.execute(
                            select(AIKnowledgeFAQ).where(AIKnowledgeFAQ.bot_id == bot_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                check(
                    "重跑替换旧 FAQ，不产生重复记录",
                    len(c1_faqs) == 2 and len(all_enabled_faqs) == 4,
                    f"c1={len(c1_faqs)} all={len(all_enabled_faqs)}",
                )
            finally:
                knowledge_faq._call = original_call

            # -------- 关键词召回：只召回启用文件的 FAQ
            disabled_faq = AIKnowledgeFAQ(
                bot_id=bot_id,
                file_id=disabled_file_id,
                source_chunk_id=disabled_chunk_id,
                question="怎么退款",
                answer="7 天内可无理由退款（停用资料）",
                tokens=knowledge_rag.tokens_to_str("怎么退款 7 天内可无理由退款（停用资料）"),
            )
            db.add(disabled_faq)
            await db.commit()
            disabled_faq_id = disabled_faq.id

            enabled_faqs = (
                (
                    await db.execute(
                        select(AIKnowledgeFAQ).where(AIKnowledgeFAQ.bot_id == bot_id)
                    )
                )
                .scalars()
                .all()
            )
            enabled_ids = {row.id for row in enabled_faqs if row.file_id != disabled_file_id}
            refund_ids = {
                row.id
                for row in enabled_faqs
                if row.file_id != disabled_file_id and "退款" in (row.question or "")
            }
            check("启用文件共有 4 条 FAQ 参与召回", len(enabled_ids) == 4, str(len(enabled_ids)))

            hits = await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=5)
            hit_ids = [fid for fid, _ in hits]
            check(
                "查询「退款」召回两条启用 FAQ，停用文件的 FAQ 被过滤",
                len(hits) == 2
                and set(hit_ids) == refund_ids
                and disabled_faq_id not in hit_ids,
                f"hits={hits} refund_ids={refund_ids} disabled={disabled_faq_id}",
            )
            check(
                "返回 (faq_id:int, score:float)、分数为正且降序",
                all(isinstance(fid, int) and isinstance(score, float) and score > 0 for fid, score in hits)
                and all(hits[i][1] >= hits[i + 1][1] for i in range(len(hits) - 1)),
                str(hits),
            )

            hits_one = await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=1)
            check(
                "limit=1 只返回最高分一条且与 limit=5 榜首一致",
                len(hits_one) == 1 and hits_one[0] == hits[0],
                f"{hits_one} vs {hits[:1]}",
            )

            ship_hits = await knowledge_faq.search_faqs_scored(db, bot_id, "发货", limit=5)
            ship_faq = next(row for row in enabled_faqs if row.question == "多久发货")
            check(
                "查询「发货」只命中发货 FAQ",
                len(ship_hits) == 1 and ship_hits[0][0] == ship_faq.id and ship_hits[0][1] > 0,
                f"{ship_hits} vs {ship_faq.id}",
            )

            invoice_hits = await knowledge_faq.search_faqs_scored(db, bot_id, "发票", limit=5)
            invoice_faq = next(row for row in enabled_faqs if row.question == "能开发票吗")
            check(
                "查询「发票」命中发票 FAQ",
                len(invoice_hits) == 1 and invoice_hits[0][0] == invoice_faq.id,
                f"{invoice_hits} vs {invoice_faq.id}",
            )

            weather_hits = await knowledge_faq.search_faqs_scored(db, bot_id, "今天天气怎么样", limit=5)
            check(
                "无关查询不因「怎么」等虚词误命中",
                weather_hits == [],
                str(weather_hits),
            )

            check(
                "空查询 / limit<=0 返回 []",
                await knowledge_faq.search_faqs_scored(db, bot_id, "  ", limit=5) == []
                and await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=0) == []
                and await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=-3) == [],
            )

            check(
                "其它 bot_id 查不到本机器人的 FAQ",
                await knowledge_faq.search_faqs_scored(db, bot_id + 9_999_999, "退款", limit=5) == [],
            )

            # 停用文件：即时失效；重新启用：无需重建即可恢复
            file_on_row = await db.get(AIKnowledgeFile, file_on.id)
            file_on_row.enabled = False
            await db.commit()
            off_hits = await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=5)
            check("文件停用后其 FAQ 即时不再被召回", off_hits == [], str(off_hits))
            file_on_row.enabled = True
            await db.commit()
            on_hits = await knowledge_faq.search_faqs_scored(db, bot_id, "退款", limit=5)
            check(
                "文件重新启用后 FAQ 恢复召回，无需重建",
                [fid for fid, _ in on_hits] == hit_ids,
                f"{on_hits} vs {hit_ids}",
            )
        finally:
            try:
                await db.rollback()
            except Exception:  # pragma: no cover
                pass
            await db.execute(delete(AIKnowledgeFAQ).where(AIKnowledgeFAQ.bot_id == bot_id))
            await db.execute(delete(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot_id))
            await db.execute(delete(AIKnowledgeFile).where(AIKnowledgeFile.bot_id == bot_id))
            await db.execute(delete(Bot).where(Bot.id == bot_id))
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            print("\n（测试数据已清理）")


async def _faq_stamp(db, chunk_id: int):
    """直接从库里读 faq_indexed_at，避免只看 ORM identity map 的旧值。"""
    row = (
        await db.execute(
            select(AIKnowledgeChunk.faq_indexed_at).where(AIKnowledgeChunk.id == chunk_id)
        )
    ).first()
    return row[0] if row else None


async def main() -> None:
    # 新表要靠 create_all 建（轻量迁移只补列，不建表）
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        print(f"[迁移] {ddl}")

    test_extract_tables()
    test_parse_faqs()
    await test_generate_and_call()
    await test_faq_database()

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
