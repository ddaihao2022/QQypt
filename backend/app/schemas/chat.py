from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ConversationOut(BaseModel):
    scene: str
    target: str
    target_label: str
    #: 群聊时是真实群名（向 QQ 取的），单聊时是对方昵称；取不到才回退成 openid 前缀
    label_source: str = Field("openid", description="group_name / nickname / openid")
    last_message: str = ""
    last_author: Optional[str] = None
    last_at: Optional[datetime] = None
    message_count: int = 0
    inbound_count: int = 0
    outbound_count: int = 0
    unread_count: int = 0


class ConversationList(BaseModel):
    scene: str
    items: list[ConversationOut] = Field(default_factory=list)


class TargetOut(BaseModel):
    target: str
    label: str
    last_at: Optional[datetime] = None


class ChatMessageOut(BaseModel):
    key: str
    direction: str = Field(..., description="in 用户发来 / out 机器人发出")
    kind: str = "text"
    content: str = ""
    author: Optional[str] = None
    status: Optional[str] = None
    error: Optional[str] = None
    source: Optional[str] = None
    event_type: Optional[str] = None
    msg_id: Optional[str] = None
    created_at: datetime


class ChatMessagesOut(BaseModel):
    scene: str
    target: str
    items: list[ChatMessageOut] = Field(default_factory=list)
    next_before_at: Optional[str] = Field(None, description="继续往前翻时传给 before_at")


class ChatReadIn(BaseModel):
    bot_id: int
    scene: str = Field("group", pattern="^(group|c2c|channel)$")
    target: str = Field(..., min_length=1)


class ChatReadOut(BaseModel):
    scene: str
    target: str
    #: 服务端自己取的最新入站事件 id（前端不用回传，少一个算错的坑）
    last_read_event_id: int = 0


class ChatSendIn(BaseModel):
    bot_id: int
    scene: str = Field("group", pattern="^(group|c2c)$")
    target: str = Field(..., min_length=1)
    content: str = Field("", max_length=4000)
    kind: str = Field("text", pattern="^(text|markdown)$")
    #: smart（默认）：先试主动推送，被拒就自动引用该会话最近一条用户消息走被动回复；
    #: active：只主动；passive：只被动（没有可引用的消息就报错）。
    mode: str = Field("smart", pattern="^(smart|active|passive)$")
    msg_id: Optional[str] = Field(
        None,
        description="已废弃：smart/passive 会自动取该会话最近一条入站消息，无需手填",
    )


class ChatSendOut(BaseModel):
    ok: bool
    qq_msg_id: Optional[str] = None
    log_id: Optional[int] = None
    latency_ms: int = 0
    error: Optional[str] = None
    #: 最终用哪种方式发出去的：active=主动，passive=引用最近一条
    mode_used: Optional[str] = None
    passive: bool = False
    #: 依次尝试过的方式，前端可以用来提示「主动被拒，已改用引用」
    attempts: list[str] = Field(default_factory=list)
