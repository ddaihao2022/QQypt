"""用 LLM 给知识库分块打检索标签。

为什么是「打标签」而不是「向量」：
上游没有 embedding 模型（/v1/embeddings 返回 503），而向量检索的好处
主要是「语义相近能命中」——这件事用 LLM 补同义词也能做到，
而且是一次性的、离线算好的，每次对话不额外花钱。

做法：让模型看一遍分块内容，输出「用户可能怎么问这块」的各种说法，
合并进检索词。用户问「定价」，块里写的是「多少钱/价格/套餐」，
原本零命中，打标签后能对上。
"""
from __future__ import annotations

import json
import logging
import re

import httpx
from sqlalchemy import delete, func, select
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

#: 一次让模型处理多少字：块本身 500 字左右，超出说明切块没生效
MAX_INPUT_CHARS = 1200
#: 一次接口最多处理几块（前端按批调，避免单请求超时）
DEFAULT_BATCH = 6

PROMPT = (
    "下面是知识库的一段内容。请列出用户可能用来提问它的各种说法。\n\n"
    "要求：\n"
    "1. 覆盖同义词、近义词、口语化说法（比如内容是「价格」，要包含「定价」「多少钱」「收费」）；\n"
    "2. 只输出一行，用空格分隔，最多 15 个词；\n"
    "3. 不要编号、不要解释、不要标点；\n"
    "4. 词要短（2-6 个字），太长的不利于检索。\n\n"
    "内容：\n{content}"
)


def _clean(raw: str) -> list[str]:
    """把模型输出整理成干净的词列表。"""
    # 模型经常不听话，带回编号、标点、换行
    text = re.sub(r"^\s*[-*\d.、]+\s*", "", raw or "")
    parts = re.split(r"[\s,，、|/]+", text)
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        w = p.strip().strip("`'\"。.：:；;！!？?（）()[]【】#*")
        if not w or len(w) > 12:
            continue
        if w in seen:
            continue
        seen.add(w)
        out.append(w)
        if len(out) >= 15:
            break
    return out


async def _call(model: AIModel, content: str) -> list[str]:
    """调一次 chat 接口，返回标签列表。失败返回空列表（不阻断流程）。"""
    api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        return []

    base = (model.base_url or "").rstrip("/")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    payload = {
        "model": model.upstream_model,
        "messages": [
            {"role": "user", "content": PROMPT.format(content=content[:MAX_INPUT_CHARS])}
        ],
        "max_tokens": 200,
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
            logger.warning("打标签失败 HTTP %s：%s", resp.status_code, resp.text[:150])
            return []
        body = resp.json()
        text = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return _clean(text)
    except Exception as exc:  # noqa: BLE001 - 建索引失败不该影响上传
        logger.warning("打标签异常：%s", exc)
        return []


async def build_batch(
    session: AsyncSession, bot_id: int, model: AIModel, limit: int = DEFAULT_BATCH
) -> dict:
    """给最多 ``limit`` 个还没建索引的块打标签。

    返回 ``{processed, remaining, failed}``，前端据此循环调用直到 remaining=0。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.indexed_at.is_(None),
                AIKnowledgeFile.enabled.is_(True),
            )
            .order_by(AIKnowledgeChunk.id.asc())
            .limit(max(1, limit))
        )
    ).scalars().all()

    processed = 0
    failed = 0
    for chunk in rows:
        tags = await _call(model, chunk.text or "")
        if tags:
            # 合并进 tokens：检索逻辑不用改，直接多了一批同义词
            extra = " ".join(knowledge_rag.tokenize(" ".join(tags)))
            merged = (chunk.tokens or "") + " " + extra
            chunk.tokens = merged.strip()
            chunk.ai_index = " ".join(tags)
            processed += 1
        else:
            failed += 1
        # 无论成功失败都标记，避免某块永远失败时无限重试
        from datetime import datetime

        chunk.indexed_at = datetime.utcnow()

    await session.commit()

    remaining = (
        await session.execute(
            select(AIKnowledgeChunk.id)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.indexed_at.is_(None),
                AIKnowledgeFile.enabled.is_(True),
            )
            .limit(1)
        )
    ).first()

    return {
        "processed": processed,
        "failed": failed,
        #: 本批实际推进了几块（失败也算跳过，避免某块永远失败时卡住进度）
        "done": processed + failed,
        "remaining": 1 if remaining else 0,
    }


async def reset_index(session: AsyncSession, bot_id: int) -> int:
    """清空这台机器人的向量/标签/FAQ 索引（重建用）。

    关键词 tokens 也回到原文重新分词，避免旧 AI 标签残留叠加；
    FAQ 及其进度一起清掉，重建时才会重新生成，不会拿旧 FAQ 冒充新索引。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot_id)
        )
    ).scalars().all()
    for chunk in rows:
        chunk.tokens = knowledge_rag.tokens_to_str(chunk.text or "")
        chunk.ai_index = None
        chunk.embedding = None
        chunk.embedding_dim = None
        chunk.indexed_at = None
        chunk.faq_indexed_at = None
    await session.execute(
        delete(AIKnowledgeFAQ).where(AIKnowledgeFAQ.bot_id == bot_id)
    )
    await session.commit()
    return len(rows)


async def index_stats(session: AsyncSession, bot_id: int) -> dict:
    """知识库索引状态 + 容量评估，供前端进度条与规模化阈值提醒使用。

    ``total`` / ``indexed`` 只统计启用的文件（停用文件不参与检索，也不该让进度条卡住）：
    - 配置了 embedding 模型 → 当前模式 hybrid，已建数按「有向量」的启用分块算；
    - 没配 embedding 模型 → 当前模式 keyword，已建数按「打过 AI 标签」的启用分块算。
    FAQ 是独立增量进度：faq_total / faq_done / faq_pending，按启用文件的 FAQ 计数。
    """
    from app.services import ai_gateway, knowledge_rerank, knowledge_scale

    def _active_chunks():
        return (
            select(func.count(AIKnowledgeChunk.id))
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeFile.enabled.is_(True),
            )
        )

    active_chunks = int((await session.execute(_active_chunks())).scalar() or 0)
    all_chunks = int(
        (
            await session.execute(
                select(func.count(AIKnowledgeChunk.id)).where(
                    AIKnowledgeChunk.bot_id == bot_id
                )
            )
        ).scalar()
        or 0
    )
    vector_chunks = int(
        (
            await session.execute(
                _active_chunks().where(AIKnowledgeChunk.embedding.is_not(None))
            )
        ).scalar()
        or 0
    )
    keyword_indexed = int(
        (
            await session.execute(
                _active_chunks().where(AIKnowledgeChunk.indexed_at.is_not(None))
            )
        ).scalar()
        or 0
    )
    faq_pending = int(
        (
            await session.execute(
                _active_chunks().where(AIKnowledgeChunk.faq_indexed_at.is_(None))
            )
        ).scalar()
        or 0
    )
    faq_total = int(
        (
            await session.execute(
                select(func.count(AIKnowledgeFAQ.id))
                .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeFAQ.file_id)
                .where(
                    AIKnowledgeFAQ.bot_id == bot_id,
                    AIKnowledgeFile.enabled.is_(True),
                )
            )
        ).scalar()
        or 0
    )
    files_total = int(
        (
            await session.execute(
                select(func.count(AIKnowledgeFile.id)).where(
                    AIKnowledgeFile.bot_id == bot_id
                )
            )
        ).scalar()
        or 0
    )
    files_enabled = int(
        (
            await session.execute(
                select(func.count(AIKnowledgeFile.id)).where(
                    AIKnowledgeFile.bot_id == bot_id,
                    AIKnowledgeFile.enabled.is_(True),
                )
            )
        ).scalar()
        or 0
    )

    emb_model = await ai_gateway.load_embedding_model(session)
    chat_model = await ai_gateway.load_model(session, None)
    rerank_model = await knowledge_rerank.load_rerank_model(session)
    hybrid = emb_model is not None
    indexed = vector_chunks if hybrid else keyword_indexed
    faq_done = max(0, active_chunks - faq_pending)
    return {
        # 兼容旧前端/旧测试的总数与已建数（只算启用文件）
        "total": active_chunks,
        "indexed": indexed,
        # 明细分块与索引进度
        "active_chunks": active_chunks,
        "all_chunks": all_chunks,
        "vector_chunks": vector_chunks,
        "faq_total": faq_total,
        "faq_done": faq_done,
        "faq_pending": faq_pending,
        # 当前/可用策略
        "mode": "hybrid" if hybrid else "keyword",
        "rerank_available": rerank_model is not None,
        "faq_enabled": chat_model is not None,
        # 文件口径
        "files_total": files_total,
        "files_enabled": files_enabled,
        # 规模化：达到阈值才迁 pgvector
        "scale": knowledge_scale.assess_scale(active_chunks),
    }
