"""知识库向量化与语义检索。

接口是 OpenAI 兼容的 ``POST /v1/embeddings``，换供应商只改 base_url + key：
- 硅基流动 ``BAAI/bge-m3``：免费，1024 维，中文强
- 智谱 ``Embedding-3``：0.5 元/百万 token
- OpenAI ``text-embedding-3-small``：1536 维

没配 embedding 模型时，检索会自动退回关键词（``knowledge_rag``），
功能不缺失，只是「问定价、文档写多少钱」这类词不匹配的情况命中率低一些。
"""
from __future__ import annotations

import json
import logging
import math

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.models.ai_chat import AIKnowledgeChunk, AIModel

logger = logging.getLogger(__name__)

#: 一次请求最多几段：多数供应商上限 64~2048，取保守值
EMBED_BATCH = 16


async def embed(
    model: AIModel, texts: list[str]
) -> list[list[float]]:
    """把一批文本转成向量。失败抛异常，由调用方决定是否降级。"""
    api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        raise RuntimeError("embedding 模型没有配置密钥")

    base = (model.base_url or "").rstrip("/")
    url = base if base.endswith("/embeddings") else base + "/embeddings"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    out: list[list[float]] = []

    async with httpx.AsyncClient(
        timeout=float(model.timeout_seconds or 60),
        trust_env=settings.HTTP_TRUST_ENV,
    ) as client:
        for i in range(0, len(texts), EMBED_BATCH):
            batch = texts[i : i + EMBED_BATCH]
            resp = await client.post(
                url,
                json={"model": model.upstream_model, "input": batch},
                headers=headers,
            )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"embedding 上游返回 {resp.status_code}：{resp.text[:200]}"
                )
            body = resp.json()
            data = body.get("data") or []
            # 有的供应商不保证顺序，按 index 排一下
            data.sort(key=lambda d: d.get("index", 0))
            for item in data:
                vec = item.get("embedding") or []
                if not vec:
                    raise RuntimeError("embedding 返回空向量")
                out.append([float(x) for x in vec])

    if len(out) != len(texts):
        raise RuntimeError(f"向量数量不符：要 {len(texts)} 条，返回 {len(out)} 条")
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度。向量已归一化的供应商可以退化成点积，这里不假设。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


async def build_vectors(
    session: AsyncSession, bot_id: int, model: AIModel, limit: int = 40
) -> dict:
    """给还没算向量的分块算向量。

    分批是为了让前端能显示进度；一次算几十块，几十秒内能跑完一个小知识库。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_(None),
            )
            .order_by(AIKnowledgeChunk.id.asc())
            .limit(max(1, limit))
        )
    ).scalars().all()

    if not rows:
        return {"done": 0, "failed": 0, "remaining": 0}

    texts = [(r.text or "").strip()[:2000] for r in rows]
    try:
        vectors = await embed(model, texts)
    except Exception as exc:  # noqa: BLE001 - 建索引失败不该影响已有功能
        logger.warning("机器人 %s 算向量失败：%s", bot_id, exc)
        return {"done": 0, "failed": len(rows), "remaining": 1, "error": str(exc)}

    from datetime import datetime

    for row, vec in zip(rows, vectors):
        row.embedding = json.dumps(vec, separators=(",", ":"))
        row.embedding_dim = len(vec)
        row.indexed_at = datetime.utcnow()

    await session.commit()

    left = (
        await session.execute(
            select(AIKnowledgeChunk.id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_(None),
            )
            .limit(1)
        )
    ).first()

    return {"done": len(rows), "failed": 0, "remaining": 1 if left else 0}


async def search(
    session: AsyncSession, bot_id: int, query: str, model: AIModel, top_k: int = 5
) -> list[int]:
    """语义检索：把问题转成向量，和所有分块算余弦相似度。

    几千块在内存里算余弦是毫秒级的，不值得为它上 pgvector（要改镜像、加扩展）。
    真到几万块时再说。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk.id, AIKnowledgeChunk.embedding).where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_not(None),
            )
        )
    ).all()
    if not rows:
        return []

    try:
        qvec = (await embed(model, [query]))[0]
    except Exception as exc:  # noqa: BLE001
        logger.warning("查询向量化失败，退回关键词：%s", exc)
        return []

    scored: list[tuple[float, int]] = []
    for cid, blob in rows:
        try:
            vec = json.loads(blob)
        except (TypeError, ValueError):
            continue
        score = _cosine(qvec, vec)
        if score > 0:
            scored.append((score, int(cid)))

    scored.sort(key=lambda x: (-x[0], x[1]))
    # 余弦低于 0.35 基本是不相关，带上只会干扰模型
    return [cid for s, cid in scored[:top_k] if s >= 0.35]
