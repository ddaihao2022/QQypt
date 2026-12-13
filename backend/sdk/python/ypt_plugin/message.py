"""把平台发来的 event 包一层，省得每次都在 dict 里翻。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Message:
    """一条进来的消息/事件。

    原始字段来自平台 payload 的 ``event`` 对象：

        {"type":"message","scene":"group","event_type":"GROUP_AT_MESSAGE_CREATE",
         "content":"/ping","msg_id":"...","group_openid":"...","user_openid":null,
         "channel_id":null,"author":"昵称"}
    """

    raw: dict = field(default_factory=dict)

    #: 事件大类，目前恒为 "message"
    type: str = "message"
    #: group / c2c / channel
    scene: str = "group"
    #: QQ 的事件类型，如 GROUP_AT_MESSAGE_CREATE、C2C_MESSAGE_CREATE
    event_type: str = ""
    #: 用户发的文本（非文本消息可能为空）
    content: str = ""
    msg_id: str | None = None
    group_openid: str | None = None
    user_openid: str | None = None
    channel_id: str | None = None
    #: 发送者昵称
    author: str | None = None

    @classmethod
    def from_dict(cls, event: dict | None) -> "Message":
        event = event or {}
        return cls(
            raw=event,
            type=str(event.get("type") or "message"),
            scene=str(event.get("scene") or "group"),
            event_type=str(event.get("event_type") or ""),
            content=str(event.get("content") or ""),
            msg_id=event.get("msg_id"),
            group_openid=event.get("group_openid"),
            user_openid=event.get("user_openid"),
            channel_id=event.get("channel_id"),
            author=event.get("author"),
        )

    # ------------------------------------------------------------ 便捷判断

    @property
    def is_group(self) -> bool:
        return self.scene == "group"

    @property
    def is_c2c(self) -> bool:
        return self.scene == "c2c"

    @property
    def is_channel(self) -> bool:
        return self.scene == "channel"

    @property
    def is_test(self) -> bool:
        """平台插件控制台点「发测试消息」时会是 True。"""
        return self.event_type == "TEST"

    @property
    def text(self) -> str:
        """去掉首尾空白的正文。"""
        return (self.content or "").strip()

    @property
    def lower(self) -> str:
        return self.text.lower()

    # ------------------------------------------------------------ 命令解析

    def command(self) -> tuple[str, str]:
        """拆成 (命令, 参数)。

        ``"/echo 你好 世界"`` → ``("/echo", "你好 世界")``
        ``"复读"``（没空格）→ ``("复读", "")``
        """
        text = self.text
        if not text:
            return "", ""
        parts = text.split(None, 1)
        return parts[0], (parts[1].strip() if len(parts) > 1 else "")

    def args_after(self, prefix: str) -> str:
        """取 ``prefix`` 之后的部分（去掉前导空格）。"""
        text = self.text
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
        return ""

    def startswith(self, *prefixes: str) -> bool:
        return any(self.text.startswith(p) for p in prefixes if p)

    def contains(self, *words: str) -> bool:
        return any(w in self.text for w in words if w)

    def at_bot(self) -> bool:
        """平台在群聊里通常已经把 @ 去掉并走 AT_MESSAGE 事件。"""
        return self.event_type in ("GROUP_AT_MESSAGE_CREATE", "AT_MESSAGE_CREATE")

    def to_dict(self) -> dict[str, Any]:
        return dict(self.raw)
