"""会话实时推送总线（进程内 pub/sub）。

为什么不再纯轮询：会话页每 3 秒拉一次线程，消息本身是秒级到达的，
轮询既慢又白烧请求。这里给「新入站消息 / 新发出消息」做一次扇出，
`/api/v1/chat/stream` 用 SSE 把它推给浏览器。

设计取舍：

- **纯内存**：和 WS 网关、插件日志缓冲一致——本平台目前是单进程（uvicorn 一个 worker），
  多副本时要换成 Redis / Postgres LISTEN/NOTIFY，这一点写在这里免得后人踩坑。
- **按 bot 分主题**：一个机器人一个 set of 队列，懒创建、空了就删，不留僵尸。
- **满了就丢**：订阅者（浏览器）比生产慢时不能反压业务，队列满直接丢弃——
  丢的只是「提醒」，客户端下一次 `GET /chat/messages` 仍能拿到全量。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

QUEUE_SIZE = 200


class ChatBus:
    def __init__(self) -> None:
        self._subs: dict[int, set[asyncio.Queue]] = {}

    # ------------------------------------------------------------ 订阅

    def subscribe(self, bot_id: int) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subs.setdefault(bot_id, set()).add(queue)
        return queue

    def unsubscribe(self, bot_id: int, queue: asyncio.Queue) -> None:
        subs = self._subs.get(bot_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subs.pop(bot_id, None)

    # ------------------------------------------------------------ 发布

    def publish(self, bot_id: int, event: dict[str, Any]) -> None:
        payload = {
            "ts": datetime.utcnow().isoformat() + "Z",
            **event,
        }
        for queue in list(self._subs.get(bot_id, ())):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # 客户端太慢：丢掉这条提醒，别阻塞消息处理
                logger.debug("会话总线丢弃一条（bot=%s，订阅队列已满）", bot_id)

    # ------------------------------------------------------------ 观测

    def stats(self) -> dict:
        return {
            "bots": len(self._subs),
            "subscribers": sum(len(v) for v in self._subs.values()),
        }


chat_bus = ChatBus()


def publish_inbound(
    bot_id: int,
    *,
    scene: str,
    target: str | None,
    event_type: str,
    content: str | None,
    author: str | None,
    event_id: int | None = None,
) -> None:
    if not target:
        return
    chat_bus.publish(
        bot_id,
        {
            "kind": "inbound",
            "scene": scene,
            "target": target,
            "event_type": event_type,
            "content": (content or "")[:200],
            "author": author,
            "event_id": event_id,
        },
    )


def publish_outbound(
    bot_id: int,
    *,
    scene: str,
    target: str | None,
    content: str | None,
    status: str,
) -> None:
    if not target:
        return
    chat_bus.publish(
        bot_id,
        {
            "kind": "outbound",
            "scene": scene,
            "target": target,
            "content": (content or "")[:200],
            "status": status,
        },
    )
