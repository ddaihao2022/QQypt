"""知识库精排（rerank）适配层。

RRF 只用「两路各自排第几」融合，擅长把同时被向量和关键词召回的块顶上来，
但无法细判同一候选池里哪一段更直接回答这个问题。配置一个 rerank 模型后，
把 RRF 候选池的原文交给交叉编码器重排，取分数最高的 TOP_K。

为什么是单独的 ``kind="rerank"`` 模型，而不是拿对话模型自评：
- 交叉编码器一次看见 query+document，排序质量高、延迟低、不会生成额外文本；
- 对话模型自评既慢又额外烧 token，还会把「重排成本」藏进问答账单里；
- rerank 是可选增强：没配、超时、返回格式不对都**退回 RRF 顺序**，不影响可用性。

接口按 Cohere / Jina / 硅基流动等常见的 OpenAI 兼容风格：
``POST {base_url}/rerank``，请求 ``{model, query, documents, top_n}``，
响应 ``{"results": [{"index": 0, "relevance_score": 0.92}, ...]}``。
"""
from __future__ import annotations

import logging
from collections.abc import Hashable, Sequence
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.models.ai_chat import AIModel

logger = logging.getLogger(__name__)


async def load_rerank_model(session: AsyncSession) -> AIModel | None:
    """取平台启用的重排模型；没配返回 None（保持 RRF 顺序）。"""
    return (
        await session.execute(
            select(AIModel)
            .where(AIModel.enabled.is_(True), AIModel.kind == "rerank")
            .order_by(AIModel.sort_order.asc(), AIModel.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _parse_results(body: Any, size: int) -> list[tuple[int, float]] | None:
    """兼容 results/data 两种包裹；校验 index 不越界、不重复；分数转 float。"""
    if not isinstance(body, dict):
        return None
    raw = body.get("results")
    if raw is None:
        raw = body.get("data")
    if not isinstance(raw, list) or not raw:
        return None

    seen: set[int] = set()
    parsed: list[tuple[int, float]] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        try:
            index = int(item.get("index"))
            score = float(item.get("relevance_score"))
        except (TypeError, ValueError):
            return None
        if index < 0 or index >= size or index in seen:
            continue
        seen.add(index)
        parsed.append((index, score))
    if not parsed:
        return None
    parsed.sort(key=lambda pair: (-pair[1], pair[0]))
    return parsed


async def rerank(
    model: AIModel, query: str, documents: list[str], top_n: int
) -> list[tuple[int, float]] | None:
    """调一次重排接口，返回 ``[(原候选下标, 分数)]``（降序）。

    任何网络/协议/解析错误返回 ``None``，由调用方退回 RRF；不抛异常阻塞问答。
    """
    if not documents or top_n <= 0:
        return []
    api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        logger.warning("rerank 模型 %s 没有配置密钥，跳过重排", model.code)
        return None

    base = (model.base_url or "").rstrip("/")
    if not base:
        return None
    url = base if base.endswith("/rerank") else base + "/rerank"
    payload = {
        "model": model.upstream_model,
        "query": query,
        "documents": [doc[:4000] for doc in documents],
        "top_n": min(int(top_n), len(documents)),
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(
            timeout=float(model.timeout_seconds or 15),
            trust_env=settings.HTTP_TRUST_ENV,
        ) as client:
            resp = await client.post(url, json=payload, headers=headers)
    except Exception as exc:  # noqa: BLE001 - 重排是增强项，失败只降级
        logger.warning("rerank 调用失败（%s）：%s", model.code, exc)
        return None

    if resp.status_code >= 400:
        logger.warning(
            "rerank 上游返回 %s：%s", resp.status_code, resp.text[:200]
        )
        return None
    try:
        body = resp.json()
    except ValueError:
        logger.warning("rerank 上游返回的不是 JSON")
        return None

    parsed = _parse_results(body, len(documents))
    if parsed is None:
        logger.warning("rerank 上游返回格式无法识别，退回 RRF")
    return parsed


async def rerank_keys(
    session: AsyncSession,
    query: str,
    candidates: Sequence[tuple[Hashable, str]],
    *,
    top_k: int = 5,
) -> tuple[list[Hashable], bool]:
    """对候选 ``[(key, text)]`` 精排，返回 ``(有序 key 列表, 是否真的重排)``。

    没配 rerank 模型时返回原 RRF 前 top_k 个 key、第二项 False；
    模型调用失败或返回空/非法结果时同样退回原顺序并返回 False。
    """
    original = [key for key, _ in candidates][: max(0, top_k)]
    if not candidates:
        return [], False
    try:
        model = await load_rerank_model(session)
        if model is None:
            return original, False
        pairs = await rerank(
            model,
            query,
            [text for _, text in candidates],
            top_n=min(max(top_k, 1), len(candidates)),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("rerank 异常，退回 RRF：%s", exc)
        return original, False

    if not pairs:
        return original, False
    ordered: list[Hashable] = []
    used_indexes: set[int] = set()
    for index, _score in pairs:
        if 0 <= index < len(candidates) and index not in used_indexes:
            used_indexes.add(index)
            ordered.append(candidates[index][0])
        if len(ordered) >= top_k:
            break
    if not ordered:
        return original, False
    return ordered, True
