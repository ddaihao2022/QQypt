"""插件运行时日志缓冲。

插件跑在子进程 / 远端 HTTP 里，开发者看不到任何输出。这里维护一个
按安装实例的环形缓冲 + 订阅队列，控制台页面通过 SSE 实时看。

设计取舍：
- 纯内存，进程重启即丢（够用；要持久化应该落库或写文件）
- 每个 install 最多 ``per_install`` 条，最多跟踪 ``max_installs`` 个实例，
  超出按最久未写入的淘汰，避免长期运行内存膨胀
"""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict, deque
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

Level = str  # info / warn / error


class PluginLogBuffer:
    def __init__(self, per_install: int = 500, max_installs: int = 200) -> None:
        self.per_install = per_install
        self.max_installs = max_installs
        self._data: "OrderedDict[int, deque[dict]]" = OrderedDict()
        self._subs: dict[int, set[asyncio.Queue]] = {}

    # ------------------------------------------------------------ 写入

    def append(
        self, install_id: int, level: Level, message: str, source: str = "plugin"
    ) -> dict:
        item = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "level": level or "info",
            "source": source,
            "message": (message or "").rstrip()[:4000],
        }
        if not item["message"]:
            return item

        buf = self._data.get(install_id)
        if buf is None:
            buf = deque(maxlen=self.per_install)
            self._data[install_id] = buf
            self._evict_if_needed()
        else:
            self._data.move_to_end(install_id)

        buf.append(item)

        for queue in list(self._subs.get(install_id, ())):
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                # 订阅者太慢就丢日志，不能阻塞插件执行
                pass
        return item

    def _evict_if_needed(self) -> None:
        while len(self._data) > self.max_installs:
            oldest, _ = self._data.popitem(last=False)
            self._subs.pop(oldest, None)

    # ------------------------------------------------------------ 读取

    def snapshot(self, install_id: int, limit: int = 200) -> list[dict[str, Any]]:
        buf = self._data.get(install_id)
        if not buf:
            return []
        items = list(buf)
        return items[-limit:] if limit and len(items) > limit else items

    def clear(self, install_id: int) -> None:
        self._data.pop(install_id, None)

    def stats(self) -> dict:
        return {
            "installs": len(self._data),
            "per_install_limit": self.per_install,
            "max_installs": self.max_installs,
        }

    # ------------------------------------------------------------ 订阅

    def subscribe(self, install_id: int) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subs.setdefault(install_id, set()).add(queue)
        return queue

    def unsubscribe(self, install_id: int, queue: asyncio.Queue) -> None:
        subs = self._subs.get(install_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subs.pop(install_id, None)


log_buffer = PluginLogBuffer()
