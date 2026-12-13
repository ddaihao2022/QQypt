"""Plugin：注册处理器 + 跑 stdio 协议循环。

匹配优先级（都命中的话，先注册的胜出）：

1. ``@app.on_command("/ping")``   —— 命令前缀
2. ``@app.on_keyword("天气")``    —— 关键词包含
3. ``@app.on_event("C2C_MESSAGE_CREATE")`` —— 按事件类型
4. ``@app.on_test``               —— 平台控制台的「发测试消息」
5. ``@app.on_message``            —— 兜底（所有消息）

找不到处理器、或处理器返回 ``None``，插件就回 ``reply: null``，
平台继续往下走（下一个插件 → 在线函数 → 不回复）。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import sys
import traceback
from typing import Any, Callable

from .context import Context, log
from .message import Message
from .reply import text

Handler = Callable[..., Any]


class Plugin:
    def __init__(self, name: str = "", version: str = "1.0.0"):
        self.name = name or "plugin"
        self.version = version
        self._handlers: list[tuple[str, tuple, Handler]] = []
        self._error_handler: Handler | None = None
        #: 平台控制台发测试消息时，如果没写 @on_test，是否自动回一条说明
        self.autoreply_test = True

    # ------------------------------------------------------------ 注册

    def _register(self, kind: str, patterns: tuple, fn: Handler) -> Handler:
        self._handlers.append((kind, patterns, fn))
        return fn

    def on_command(self, *commands: str) -> Callable[[Handler], Handler]:
        """``/ping`` 这种命令（按前缀匹配，大小写不敏感）。"""

        def deco(fn: Handler) -> Handler:
            return self._register("command", tuple(c.lower() for c in commands if c), fn)

        return deco

    def on_keyword(self, *words: str) -> Callable[[Handler], Handler]:
        """正文里包含这些词就触发。"""

        def deco(fn: Handler) -> Handler:
            return self._register("keyword", tuple(w for w in words if w), fn)

        return deco

    def on_event(self, *event_types: str) -> Callable[[Handler], Handler]:
        """按 QQ 事件类型触发，如 ``C2C_MESSAGE_CREATE``。"""

        def deco(fn: Handler) -> Handler:
            return self._register("event", tuple(e.upper() for e in event_types if e), fn)

        return deco

    def on_test(self, fn: Handler) -> Handler:
        """平台插件控制台点「发测试消息」时走这里。"""
        return self._register("test", (), fn)

    def on_message(self, fn: Handler) -> Handler:
        """兜底：所有消息都会进来（记得用 ``message.startswith`` 自己筛）。"""
        return self._register("message", (), fn)

    def on_error(self, fn: Handler) -> Handler:
        """处理器抛异常时调用，参数 ``(exc, message, ctx)``；返回非 None 就用它当回复。"""
        self._error_handler = fn
        return fn

    # 也允许 `@app.handler` 这种写法
    handler = on_message

    # ------------------------------------------------------------ 匹配

    def _match(self, msg: Message) -> Handler | None:
        for kind, patterns, fn in self._handlers:
            if kind == "test":
                if msg.is_test:
                    return fn
            elif kind == "command":
                if patterns and msg.lower.startswith(patterns):
                    return fn
            elif kind == "keyword":
                if patterns and any(p in msg.content for p in patterns):
                    return fn
            elif kind == "event":
                if msg.event_type.upper() in patterns:
                    return fn
            elif kind == "message":
                return fn
        return None

    # ------------------------------------------------------------ 单次处理

    def handle(self, payload: dict) -> dict | None:
        """处理一条 payload，返回 reply（或 None）。便于单测。"""
        request_id = str(payload.get("id") or "")
        ctx = Context(
            request_id=request_id,
            bot=payload.get("bot"),
            config=payload.get("config"),
        )
        msg = Message.from_dict(payload.get("event"))

        fn = self._match(msg)
        if fn is None:
            if msg.is_test and self.autoreply_test:
                return text(f"{self.name} v{self.version} 已就绪（还没写 @on_test，这是自动回复）")
            return None

        try:
            result = fn(msg, ctx)
            if inspect.iscoroutine(result):
                result = asyncio.run(result)
            return self._normalise(result)
        except Exception as exc:  # noqa: BLE001 - 插件自己的异常不能拖垮主链路
            log(f"处理器异常：{exc}", level="error")
            traceback.print_exc(file=sys.stderr)
            if self._error_handler is not None:
                try:
                    fallback = self._error_handler(exc, msg, ctx)
                    if inspect.iscoroutine(fallback):
                        fallback = asyncio.run(fallback)
                    return self._normalise(fallback)
                except Exception as exc2:  # noqa: BLE001
                    log(f"on_error 也失败了：{exc2}", level="error")
            return None

    @staticmethod
    def _normalise(result: Any) -> dict | None:
        """允许处理器返回 str / dict(reply 结构) / None。"""
        if result is None:
            return None
        if isinstance(result, str):
            return text(result)
        if isinstance(result, dict):
            # 允许直接返回 {"content": "..."} 这种简写
            if "kind" not in result and "content" in result:
                return text(str(result["content"]))
            return result
        return text(str(result))

    # ------------------------------------------------------------ 主循环

    def run(self) -> None:
        """读 stdin 的协议行 → 处理 → 往 stdout 写一行。

        只处理一行一个 JSON；空行跳过；解析失败不影响后续请求。
        """
        log(f"{self.name} v{self.version} 启动，等待请求…")
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue

            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                log(f"收到非 JSON 的请求，已忽略：{exc}", level="warn")
                continue

            reply = self.handle(payload)
            response = {"id": payload.get("id"), "reply": reply}

            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()

            event = payload.get("event") or {}
            log(
                f"{event.get('event_type') or '?'} "
                f"{'→ ' + str((reply or {}).get('kind')) if reply else '→ 不处理'}"
            )
