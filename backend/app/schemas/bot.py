"""机器人相关数据结构。

对外字段用 ``appid`` / ``secret``（贴近用户直觉），
写库时映射到模型的 ``bot_appid`` / ``bot_secret``，两者不要混用。
"""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.bot import BotStatus


class BotCreate(BaseModel):
    appid: str = Field(..., min_length=4, description="QQ 开放平台的 AppID")
    secret: str = Field(..., min_length=8, description="QQ 开放平台的 AppSecret")
    remark: Optional[str] = Field(None, max_length=100, description="备注名，方便区分多个机器人")
    skip_verify: bool = Field(False, description="跳过在线校验（仅用于离线导入，不推荐）")
    #: 绑定时就选好接入方式：websocket=平台主动连网关（不需要公网回调），
    #: webhook=QQ 推给我们（要把回调地址填到开放平台）
    transport: Literal["webhook", "websocket"] = Field(
        "webhook", description="接入通道：webhook / websocket"
    )


class BotUpdate(BaseModel):
    remark: Optional[str] = Field(None, max_length=100)
    secret: Optional[str] = Field(None, min_length=8, description="换密钥时会重新校验")
    status: Optional[BotStatus] = None
    ip_whitelist: Optional[str] = None


class BotOut(BaseModel):
    id: int
    appid: str
    name: Optional[str] = None
    avatar: Optional[str] = None
    remark: Optional[str] = None
    status: BotStatus

    secret_masked: str = Field("", description="脱敏后的密钥，明文永不出库")
    callback_url: str = Field("", description="填到 QQ 开放平台后台的回调地址")
    callback_verified: bool = False

    transport: str = Field("webhook", description="webhook / websocket")
    ws_status: str = Field("offline", description="WebSocket 连接状态")
    ws_last_error: Optional[str] = None
    ws_intents: Optional[int] = None
    ws_intents_detail: list[str] = Field(default_factory=list)
    subscribed_events: list[str] = Field(
        default_factory=list, description="空列表表示订阅全部事件"
    )

    quota: int = 0
    quota_used: int = 0
    message_received: int = 0
    message_sent: int = 0
    #: 今日（UTC）收发，来自 message_quota_usage；列表里的「今日收发」用这两个
    today_received: int = 0
    today_sent: int = 0

    last_event_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None


class BotListOut(BaseModel):
    total: int
    bots: list[BotOut]


class BindResult(BaseModel):
    ok: bool
    message: str
    bot: Optional[BotOut] = None
    callback_url: Optional[str] = None
    #: 这个回调地址填到 QQ 后台能不能用（https / 端口 / 是否本机地址）
    callback_ok: bool = True
    callback_hint: str = "ok"


class BotQuotaOut(BaseModel):
    bot_id: int
    quota: int
    quota_used: int
    quota_remaining: int
    today_received: int = 0
    today_sent: int = 0
    #: 专属额度到期时间（跟着订阅到期日走；None = 不过期）
    quota_expires_at: Optional[datetime] = None
    #: 账户共享额度：这台机器人自己的额度不够时会落这里（两池一次只扣一个）
    account_quota: int = 0
    account_quota_remaining: int = 0
    account_quota_expires_at: Optional[datetime] = None


class EventOut(BaseModel):
    id: int
    event_type: str
    scene: str
    content: Optional[str] = None
    author_name: Optional[str] = None
    status: str
    source: Optional[str] = None
    reply_summary: Optional[str] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    created_at: datetime


class EventListOut(BaseModel):
    total: int
    events: list[EventOut]


class ForwardCreate(BaseModel):
    target_url: str = Field(..., description="用户自己的 HTTP 接口，收到消息时平台 POST 过去")
    events: list[str] = Field(default_factory=list, description="留空表示全部事件")
    enabled: bool = True


class ForwardOut(BaseModel):
    id: int
    bot_id: int
    target_url: str
    events: list[str] = Field(default_factory=list)
    enabled: bool
    success_count: int = 0
    fail_count: int = 0
    last_forward_at: Optional[datetime] = None


class TransportUpdate(BaseModel):
    """切换接入通道。同一个机器人在 QQ 后台只能二选一，这里要同步切。"""

    transport: str = Field(..., pattern="^(webhook|websocket)$")
    intents: Optional[list[str]] = Field(
        None, description="WS 订阅的能力名，如 ['group_and_c2c']；留空用平台默认"
    )
    auto_start: bool = Field(True, description="切换后立即建立连接")


class SubscriptionUpdate(BaseModel):
    events: list[str] = Field(
        default_factory=list, description="想处理的事件类型；空列表表示全部"
    )


class GatewayStatusOut(BaseModel):
    bot_id: int
    transport: str
    status: str = "offline"
    running: bool = False
    last_error: Optional[str] = None
    session_id: Optional[str] = None
    seq: Optional[int] = None
    intents: Optional[int] = None
    intents_detail: list[str] = Field(default_factory=list)
    callback_url: Optional[str] = None
    callback_port_ok: bool = True
    callback_port_hint: str = "ok"
