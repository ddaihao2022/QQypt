"""知识库 FAQ 自动生成与关键词召回。

分块适合「模型读到原文再总结」，但用户提问时常常只差一两个词对不上。
FAQ 用 LLM 预先站在用户角度把每块内容改写成「问题 + 答案」，
给检索多一路低成本、可解释的召回来源：

- 生成：每块最多产 2 条，成功失败都写 ``faq_indexed_at``，坏块不会卡死批次；
- 存储：FAQ 始终挂原始文件 / 分块，文件停用即时不再被召回，重新启用即恢复；
- 召回：和分块一样用中文 2-gram + 英文单词的简化 TF-IDF 打分，
  问题命中额外加权，只返回启用文件下的 FAQ。

网络调用是 OpenAI 兼容的 ``POST .../chat/completions``，鉴权 / 解密方式与
``knowledge_index._call`` 一致；任何网络、JSON 解析失败都只记日志并返回空，
不向调用方抛出。
"""
from __future__ import annotations

import ast
import json
import logging
import math
import re
from datetime import datetime

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.models.ai_chat import (
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIModel,
)
from app.services import knowledge_rag

logger = logging.getLogger(__name__)

#: 每块最多生成几条 FAQ
MAX_FAQS_PER_CHUNK = 2
#: 一次喂给模型的正文上限（正常分块 500 字左右，这里留足余量）
FAQ_INPUT_CHARS = 2000
#: 一次接口默认处理几块（前端分批调，避免单请求超时）
DEFAULT_BATCH = 4
#: 召回默认返回几条
TOP_K = 5
#: 问题命中的加权：FAQ 的问题就是「用户会怎么问」，命中它比只命中答案更可信
QUESTION_HIT_BOOST = 0.25

#: 问句里高频的疑问 / 虚词 bigram：问题和答案两边都会带，
#: 命中它们不代表话题相关（「今天天气怎么样」不该仅凭「怎么」命中「怎么退款」）。
#: 只在打分时忽略，不改变入库的 ``tokens``。
_STOP_TOKENS = frozenset(
    {
        "怎么", "么样", "怎样", "什么", "么是", "如何", "为何", "为什", "为什么",
        "可以", "能否", "是否", "能不", "不能", "有没", "没有", "需要", "应该",
        "多少", "多久", "几多", "哪些", "哪个", "哪里", "哪儿", "请问", "一下",
        "这个", "那个", "我们", "你们", "他们", "以及", "但是", "因为", "所以",
        "如果", "就是", "还是", "或者", "然后", "已经", "可能", "知道", "告诉",
        "关于", "具体", "一般", "通常",
    }
)

#: 单条问答的长度上限，防止模型失控输出一整篇
MAX_QUESTION_CHARS = 300
MAX_ANSWER_CHARS = 1500

FAQ_PROMPT = (
    "下面是知识库中的一段内容。请站在用户的角度，提出最多 2 个这段内容"
    "能够直接回答的问题，并给出简洁、准确的答案。\n\n"
    "要求：\n"
    "1. 只输出 JSON 数组，不要 Markdown 代码块、不要编号、不要任何解释；\n"
    "2. 每项形如 {{\"question\": \"用户会怎么问\", \"answer\": \"依据内容给出的简短回答\"}}；\n"
    "3. 问题要口语化，覆盖用户可能的叫法；答案只能使用内容里的信息，不要编造；\n"
    "4. 最多 2 项；内容没有可提炼的信息时输出 []。\n\n"
    "内容：\n{content}"
)


def _strip_fences(raw: str) -> str:
    """去掉 BOM 和 Markdown 代码围栏，模型很爱把 JSON 包在 ```json 里。"""
    text = (raw or "").replace("\ufeff", "").strip()
    if "```" in text:
        text = re.sub(r"```[a-zA-Z0-9_+.-]*", "", text).strip()
    return text


def _repair_json(text: str) -> str:
    """常见小毛病修复：尾随逗号、把中文/全角引号与冒号逗号当 JSON 语法。

    只在正常 ``json.loads`` 失败后作为兜底使用；把这些全角符号换成 ASCII
    即使落在字符串值内部也不会破坏字符串本身，只有把中文引号当值内引号时
    才可能误伤，属于可接受的最后手段。
    """
    fixed = (
        text.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("：", ":")
        .replace("，", ",")
        .replace("｛", "{")
        .replace("｝", "}")
        .replace("［", "[")
        .replace("］", "]")
    )
    return re.sub(r",\s*([}\]])", r"\1", fixed)


def _candidate_payloads(text: str) -> list[str]:
    """整段、最外层数组、最外层对象都试一遍（兼容前后带解释文字的返回）。"""
    out = [text]
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end > start:
            candidate = text[start : end + 1]
            if candidate not in out:
                out.append(candidate)
    return out


def _scan_json_values(text: str) -> list:
    """最后兜底：从混杂文本里逐个 raw_decode，兼容多个对象用换行拼接的输出。"""
    decoder = json.JSONDecoder()
    found: list = []
    for source in (text, _repair_json(text)):
        idx = 0
        size = len(source)
        while idx < size:
            if source[idx] not in "[{":
                idx += 1
                continue
            try:
                value, end = decoder.raw_decode(source, idx)
            except ValueError:
                idx += 1
                continue
            found.append(value)
            idx = end
        if found:
            return found
    return found


def _loads_any(text: str):
    """尽量从模型输出里解出 JSON 值；彻底解不出时抛 ValueError。"""
    last_error: Exception | None = None
    for candidate in _candidate_payloads(text):
        for attempt in (candidate, _repair_json(candidate)):
            try:
                return json.loads(attempt)
            except (ValueError, TypeError) as exc:
                last_error = exc
        # 有些模型会输出 Python 风格的单引号 dict，json 不行但 literal_eval 行
        try:
            value = ast.literal_eval(candidate)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError) as exc:
            last_error = exc
            continue
        if isinstance(value, (list, dict)):
            return value

    found = _scan_json_values(text)
    if found:
        items: list = []
        for value in found:
            items.extend(_unwrap_items(value))
        return items
    raise ValueError(f"FAQ 输出不是合法 JSON：{last_error}")


def _unwrap_items(value) -> list:
    """把 JSON 值展开成 FAQ 候选列表（数组 / 包一层对象 / 单个对象都接受）。"""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        lowered = {str(k).strip().lower(): v for k, v in value.items()}
        for key in (
            "faqs",
            "faq",
            "items",
            "data",
            "list",
            "results",
            "questions",
            "问答",
        ):
            inner = lowered.get(key)
            if isinstance(inner, list):
                return inner
        if _pick_text(lowered, _QUESTION_KEYS) and _pick_text(lowered, _ANSWER_KEYS):
            return [value]
        # 兜底：取第一个列表值（兼容模型自定义包装字段名）
        for inner in value.values():
            if isinstance(inner, list):
                return inner
    return []


_QUESTION_KEYS = ("question", "q", "问题", "问", "title")
_ANSWER_KEYS = ("answer", "a", "答案", "答", "content", "response")

_WS = re.compile(r"\s+")


def _pick_text(lowered: dict, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = lowered.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (int, float)):
            return str(value)
    return None


def _clean_text(value: str, limit: int) -> str:
    return _WS.sub(" ", value or "").strip()[:limit].strip()


def _normalize_faqs(items) -> list[dict[str, str]]:
    """清洗成 ``[{question, answer}]``：去空白、去重、丢弃缺字段的项，最多 2 条。"""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(items, (list, tuple)):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        lowered = {str(k).strip().lower(): v for k, v in item.items()}
        raw_q = _pick_text(lowered, _QUESTION_KEYS)
        raw_a = _pick_text(lowered, _ANSWER_KEYS)
        if not raw_q or not raw_a:
            continue
        question = _clean_text(raw_q, MAX_QUESTION_CHARS)
        answer = _clean_text(raw_a, MAX_ANSWER_CHARS)
        if not question or not answer:
            continue
        dedup_key = question.lower()
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        out.append({"question": question, "answer": answer})
        if len(out) >= MAX_FAQS_PER_CHUNK:
            break
    return out


def _parse_faqs(raw: str) -> list[dict[str, str]]:
    """把模型返回的文本解析成 FAQ 列表；合法但为空返回 ``[]``，不是 JSON 抛 ValueError。"""
    text = _strip_fences(raw)
    if not text:
        return []
    value = _loads_any(text)
    # 极少数模型会把 JSON 再包成字符串，多剥一层
    if isinstance(value, str):
        nested = _strip_fences(value)
        try:
            value = json.loads(nested)
        except (ValueError, TypeError):
            return []
    return _normalize_faqs(_unwrap_items(value))


async def _call(model: AIModel, content: str) -> str | None:
    """调一次 chat 接口，返回模型文本；失败返回 ``None``（不抛出）。"""
    api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        return None

    base = (model.base_url or "").rstrip("/")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    payload = {
        "model": model.upstream_model,
        "messages": [
            {"role": "user", "content": FAQ_PROMPT.format(content=content[:FAQ_INPUT_CHARS])}
        ],
        "max_tokens": 500,
        "temperature": 0.2,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(
            timeout=float(model.timeout_seconds or 60),
            trust_env=settings.HTTP_TRUST_ENV,
        ) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            logger.warning("生成 FAQ 失败 HTTP %s：%s", resp.status_code, resp.text[:150])
            return None
        body = resp.json()
        message = ((body.get("choices") or [{}])[0].get("message") or {})
        raw = message.get("content") or ""
        if isinstance(raw, list):
            # 少数兼容层把 content 拆成分段列表
            raw = "".join(
                str(part.get("text") or "") if isinstance(part, dict) else str(part)
                for part in raw
            )
        return raw if isinstance(raw, str) else str(raw)
    except Exception as exc:  # noqa: BLE001 - 生成失败不该影响上传/检索
        logger.warning("生成 FAQ 异常：%s", exc)
        return None


async def generate_for_chunk(model: AIModel, text: str) -> list[dict[str, str]]:
    """为一段知识库正文生成最多 2 条 FAQ。

    返回 ``[{"question": ..., "answer": ...}, ...]``；空文本、网络失败、鉴权失败、
    模型输出不是合法 JSON 都返回 ``[]``，绝不抛异常，由批量函数标记该块避免死循环。
    """
    content = (text or "").strip()
    if not content:
        return []
    try:
        raw = await _call(model, content)
        if raw is None:
            return []
        return _parse_faqs(raw)
    except Exception as exc:  # noqa: BLE001 - 解析/解密异常都降级为空
        logger.warning("生成 FAQ 失败：%s", exc)
        return []


async def build_faq_batch(
    session: AsyncSession,
    bot_id: int,
    model: AIModel,
    limit: int = DEFAULT_BATCH,
) -> dict:
    """给最多 ``limit`` 个启用文件中还没跑过 FAQ 生成的分块增量生成 FAQ。

    返回 ``{processed, faqs, done, failed, remaining}``：

    - ``processed``：本批成功产出 FAQ 的分块数；
    - ``faqs``：本批新写入的 FAQ 条数；
    - ``failed``：本批没产出 FAQ 的分块数（失败 / 模型认为无可用信息）；
    - ``done``：本批实际推进的分块数 = ``processed + failed``（失败也标记跳过）；
    - ``remaining``：还有没有待处理块，``1`` 表示还有、``0`` 表示全部完成
      （与 ``knowledge_index.build_batch`` 的口径一致，前端据此循环调用）。

    停用的文件不生成、不消耗模型调用；重新启用后未处理过的块才会进入待办。
    成功和失败都会写 ``faq_indexed_at``，一块坏数据不会让整批无限重试。
    重新生成某块（手动清空 ``faq_indexed_at`` 后重跑）会先删掉该块的旧 FAQ 再写新的。
    """
    try:
        batch_size = max(1, int(limit or DEFAULT_BATCH))
    except (TypeError, ValueError):
        batch_size = DEFAULT_BATCH

    rows = (
        (
            await session.execute(
                select(AIKnowledgeChunk)
                .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
                .where(
                    AIKnowledgeChunk.bot_id == bot_id,
                    AIKnowledgeChunk.faq_indexed_at.is_(None),
                    AIKnowledgeFile.enabled.is_(True),
                )
                .order_by(AIKnowledgeChunk.id.asc())
                .limit(batch_size)
            )
        )
        .scalars()
        .all()
    )

    processed = 0
    failed = 0
    faq_total = 0
    for chunk in rows:
        items = await generate_for_chunk(model, chunk.text or "")
        added = 0
        if items:
            # 重跑这一块时先清旧 FAQ，避免同一块出现重复问答
            await session.execute(
                delete(AIKnowledgeFAQ).where(
                    AIKnowledgeFAQ.source_chunk_id == chunk.id
                )
            )
            for item in items[:MAX_FAQS_PER_CHUNK]:
                question = (item or {}).get("question") or ""
                answer = (item or {}).get("answer") or ""
                if not question or not answer:
                    continue
                session.add(
                    AIKnowledgeFAQ(
                        bot_id=bot_id,
                        file_id=chunk.file_id,
                        source_chunk_id=chunk.id,
                        question=question,
                        answer=answer,
                        tokens=knowledge_rag.tokens_to_str(question + " " + answer),
                    )
                )
                added += 1
        if added:
            processed += 1
            faq_total += added
        else:
            failed += 1
        # 无论成功失败都标记，避免某块永远失败时无限重试
        chunk.faq_indexed_at = datetime.utcnow()

    await session.commit()

    left = (
        await session.execute(
            select(AIKnowledgeChunk.id)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.faq_indexed_at.is_(None),
                AIKnowledgeFile.enabled.is_(True),
            )
            .limit(1)
        )
    ).first()

    return {
        "processed": processed,
        "faqs": faq_total,
        "done": processed + failed,
        "failed": failed,
        "remaining": 1 if left else 0,
    }


async def search_faqs_scored(
    session: AsyncSession,
    bot_id: int,
    query: str,
    limit: int = TOP_K,
) -> list[tuple[int, float]]:
    """关键词召回 FAQ，返回按相关度降序的 ``[(faq_id, score), ...]``。

    只召回所属文件 ``enabled`` 为真的 FAQ（停用文件的 FAQ 一直保留，重新启用
    即可恢复）。打分沿用分块的简化 TF-IDF：

    - 查询与 FAQ 都按 ``knowledge_rag`` 的分词口径切成中文 2-gram + 英文单词，
      查询额外做同义词扩展；打分时忽略常见疑问 / 虚词 bigram（不改入库 tokens）；
    - 命中词的 IDF 之和作为原始分（越稀有越有价值），命中的词若出现在
      ``question`` 里再乘 ``1 + QUESTION_HIT_BOOST × 命中问题词数``；
    - 最后按问答总字数做 ``sqrt(chars / 100 + 1)`` 归一化，避免长答案占便宜。

    ``limit <= 0``、空查询、没有任何命中都返回 ``[]``；同分按 FAQ id 升序。
    """
    if not (query or "").strip():
        return []
    try:
        top_k = int(limit)
    except (TypeError, ValueError):
        top_k = TOP_K
    if top_k <= 0:
        return []

    rows = (
        await session.execute(
            select(
                AIKnowledgeFAQ.id,
                AIKnowledgeFAQ.question,
                AIKnowledgeFAQ.answer,
                AIKnowledgeFAQ.tokens,
            )
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeFAQ.file_id)
            .where(
                AIKnowledgeFAQ.bot_id == bot_id,
                AIKnowledgeFile.bot_id == bot_id,
                AIKnowledgeFile.enabled.is_(True),
            )
        )
    ).all()
    if not rows:
        return []

    q_tokens = knowledge_rag.expand_query(query) - _STOP_TOKENS
    if not q_tokens:
        return []

    total = len(rows)
    docs: list[tuple[int, set[str], set[str], str, str]] = []
    df: dict[str, int] = {}
    for faq_id, question, answer, token_blob in rows:
        question = question or ""
        answer = answer or ""
        raw_tokens = set((token_blob or "").split())
        if not raw_tokens:
            # 兼容早期 / 手工写入 tokens 为空的 FAQ：现算一次，结果与入库口径一致
            raw_tokens = set(knowledge_rag.tokenize(question + " " + answer))
        tokens = raw_tokens - _STOP_TOKENS
        if not tokens:
            continue
        hit = tokens & q_tokens
        if not hit:
            continue
        docs.append((int(faq_id), tokens, hit, question, answer))
        for token in hit:
            df[token] = df.get(token, 0) + 1
    if not docs:
        return []

    scored: list[tuple[int, float]] = []
    for faq_id, _tokens, hit, question, answer in docs:
        raw = 0.0
        for token in hit:
            raw += math.log((total + 1) / (df.get(token, 1) + 1)) + 1
        question_hits = len(hit & set(knowledge_rag.tokenize(question)))
        raw *= 1 + QUESTION_HIT_BOOST * question_hits
        chars = max(len(question) + len(answer), 1)
        score = raw / math.sqrt(chars / 100 + 1)
        scored.append((faq_id, float(score)))

    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:top_k]
