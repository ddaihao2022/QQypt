"""AI 上游共用的进程级 HTTP 连接池。

为什么需要：以前每次对话、每次查询向量化、每次 rerank 都新建一个
``httpx.AsyncClient``。一次知识库问答因此要重复三次 DNS/TCP/TLS 握手；
高频聊天每一步都重新建连，白花的连接延迟累积起来很可观。这里复用同一个
AsyncClient（keep-alive），每次请求仍各自带原来的模型超时，互不串超时。

只在热路径复用：AI 对话（含流式）、查询向量化、rerank。后台建索引/生成 FAQ
原本就是低频批处理，保持各自短连接，不增加这层耦合。

注意：httpx 的连接绑定事件循环，生产一个进程一个循环；测试里若同一进程换循环，
会丢弃旧客户端新建（不跨循环复用）。应用关闭时由 main lifespan 调用
``close_http_client`` 正常释放。
"""
from __future__ import annotations

import asyncio
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None
_loop: asyncio.AbstractEventLoop | None = None


def get_http_client() -> httpx.AsyncClient:
    """取得当前事件循环上的共享上游客户端（懒创建，不主动建连）。"""
    global _client, _loop
    loop = asyncio.get_running_loop()
    if _client is None or _client.is_closed or _loop is not loop:
        _client = httpx.AsyncClient(
            timeout=None,
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=30.0,
            ),
            trust_env=settings.HTTP_TRUST_ENV,
        )
        _loop = loop
    return _client


async def close_http_client() -> None:
    """应用关闭时释放连接池；可重复调用。"""
    global _client, _loop
    client, _client, _loop = _client, None, None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception as exc:  # noqa: BLE001 - 退出清理失败不该影响进程结束
            logger.debug("关闭上游 HTTP 连接池失败：%s", exc)


__all__ = ["close_http_client", "get_http_client"]
