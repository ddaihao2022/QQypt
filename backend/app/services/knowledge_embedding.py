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
import time
from collections import OrderedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret
from app.models.ai_chat import AIKnowledgeChunk, AIKnowledgeFile, AIModel
from app.services.http_pool import get_http_client

logger = logging.getLogger(__name__)

#: 一次请求最多几段：多数供应商上限 64~2048，取保守值
EMBED_BATCH = 16
#: 查询向量缓存的 TTL 与容量：常见问题（价格/退款/绑定）会被反复问，
#: 同一模型同一句话在有效期内不必再次调用 embedding 接口。
QUERY_CACHE_TTL = 600.0
QUERY_CACHE_MAX = 512
_QUERY_CACHE: "OrderedDict[tuple, tuple[float, tuple[float, ...]]]" = OrderedDict()


def clear_query_cache() -> None:
    """清空查询向量缓存（测试/切换模型/释放内存用）。"""
    _QUERY_CACHE.clear()


def _query_cache_key(model: AIModel, query: str) -> tuple:
    # 带模型 id/上游名/base_url：换了供应商或模型不会误用旧向量；
    # 不带 bot_id：同一平台多个机器人共用一个 embedding 模型时可复用语义向量。
    return (
        getattr(model, "id", None),
        (model.upstream_model or "")[:120],
        (model.base_url or "")[:300],
        query,
    )


def _cached_query_vector(model: AIModel, query: str) -> tuple[float, ...] | None:
    key = _query_cache_key(model, query)
    item = _QUERY_CACHE.get(key)
    if item is None:
        return None
    expires_at, vector = item
    if time.monotonic() >= expires_at:
        _QUERY_CACHE.pop(key, None)
        return None
    _QUERY_CACHE.move_to_end(key)
    return vector


def _remember_query_vector(model: AIModel, query: str, vector: tuple[float, ...]) -> None:
    key = _query_cache_key(model, query)
    _QUERY_CACHE[key] = (time.monotonic() + QUERY_CACHE_TTL, vector)
    _QUERY_CACHE.move_to_end(key)
    while len(_QUERY_CACHE) > QUERY_CACHE_MAX:
        _QUERY_CACHE.popitem(last=False)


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

    client = get_http_client()
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        resp = await client.post(
            url,
            json={"model": model.upstream_model, "input": batch},
            headers=headers,
            timeout=float(model.timeout_seconds or 60),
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
    """给启用文件中还没算向量的分块增量补向量。

    分批是为了让前端能显示进度；一次算几十块，几十秒内能跑完一个小知识库。
    只处理启用文件：停用的资料不花 embedding 成本；已算过向量的块原样保留，
    因此增量上传 / 修改单个文件后只需要给新块补向量，不用整库重算。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_(None),
                AIKnowledgeFile.enabled.is_(True),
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
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_(None),
                AIKnowledgeFile.enabled.is_(True),
            )
            .limit(1)
        )
    ).first()

    return {"done": len(rows), "failed": 0, "remaining": 1 if left else 0}


async def search_scored(
    session: AsyncSession, bot_id: int, query: str, model: AIModel, top_k: int = 5
) -> list[tuple[int, float]]:
    """向量召回：把问题转成向量，和启用文件的分块算余弦相似度。

    返回 ``[(chunk_id, cosine)]``（按相似度降序），供 RRF 与关键词各路名次融合。
    只召回启用文件：文件停用后它已有的向量不会被查到，重新启用立即恢复。

    当前在内存里算余弦；几千块是毫秒级，不提前引入 pgvector。规模化阈值见
    ``knowledge_scale`` 与 docs/KNOWLEDGE-RAG.md。
    """
    rows = (
        await session.execute(
            select(AIKnowledgeChunk.id, AIKnowledgeChunk.embedding)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeChunk.embedding.is_not(None),
                AIKnowledgeFile.enabled.is_(True),
            )
        )
    ).all()
    if not rows:
        return []

    qvec = _cached_query_vector(model, query)
    if qvec is None:
        try:
            qvec = tuple((await embed(model, [query]))[0])
        except Exception as exc:  # noqa: BLE001
            logger.warning("查询向量化失败，退回关键词：%s", exc)
            return []
        _remember_query_vector(model, query, qvec)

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
    return [(cid, float(s)) for s, cid in scored[:top_k] if s >= 0.35]


async def search(
    session: AsyncSession, bot_id: int, query: str, model: AIModel, top_k: int = 5
) -> list[int]:
    """兼容旧调用：只返回按余弦降序的 chunk id。"""
    return [
        cid
        for cid, _score in await search_scored(session, bot_id, query, model, top_k)
    ]
