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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.models.ai_chat import AIKnowledgeChunk, AIModel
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
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.indexed_at.is_(None),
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
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.indexed_at.is_(None),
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
    """清空这台机器人的索引（重跑用）。"""
    rows = (
        await session.execute(
            select(AIKnowledgeChunk).where(AIKnowledgeChunk.bot_id == bot_id)
        )
    ).scalars().all()
    for chunk in rows:
        chunk.ai_index = None
        chunk.indexed_at = None
    await session.commit()
    return len(rows)


async def index_stats(session: AsyncSession, bot_id: int) -> dict:
    """已建索引的块数 / 总数，前端下拉框旁边显示用。"""
    rows = (
        await session.execute(
            select(AIKnowledgeChunk.indexed_at).where(
                AIKnowledgeChunk.bot_id == bot_id
            )
        )
    ).all()
    total = len(rows)
    indexed = sum(1 for r in rows if r[0] is not None)
    return {"total": total, "indexed": indexed}
