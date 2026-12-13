from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.models.user import UserRole


# ---------------------------------------------------------------- 用户


class AdminUserOut(BaseModel):
    id: int
    username: str
    email: Optional[str] = None
    role: str
    balance: float = 0.0
    is_active: bool = True
    bot_count: int = 0
    created_at: datetime


class AdminUserUpdate(BaseModel):
    role: Optional[UserRole] = None
    balance: Optional[float] = None
    is_active: Optional[bool] = None


class AdminUserList(BaseModel):
    total: int
    items: list[AdminUserOut]


class AdminPasswordResetIn(BaseModel):
    """管理员兜底改密：用户收不到重置邮件时用。"""

    new_password: str = Field(..., min_length=6, max_length=100)


# ---------------------------------------------------------------- 机器人


class AdminBotOut(BaseModel):
    id: int
    user_id: int
    owner: Optional[str] = None
    appid: str
    name: Optional[str] = None
    remark: Optional[str] = None
    status: str
    transport: str = "webhook"
    ws_status: str = "offline"
    callback_verified: bool = False
    message_received: int = 0
    message_sent: int = 0
    last_event_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime


class AdminBotUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern="^(active|inactive|trial|expired)$")


class AdminBotList(BaseModel):
    total: int
    items: list[AdminBotOut]


# ---------------------------------------------------------------- 插件


class AdminPluginOut(BaseModel):
    id: int
    name: str
    slug: Optional[str] = None
    author: Optional[str] = None
    author_id: Optional[int] = None
    version: str = "1.0.0"
    description: Optional[str] = None
    runtime: str = "process"
    status: str
    install_count: int = 0
    official: bool = False
    reject_reason: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime


class AdminPluginList(BaseModel):
    total: int
    items: list[AdminPluginOut]


class PluginRejectIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500, description="拒绝原因，会展示给开发者")


class AdminPluginUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern="^(online|offline|reviewing)$")


# ---------------------------------------------------------------- 事件


class AdminEventOut(BaseModel):
    id: int
    bot_id: int
    bot_appid: Optional[str] = None
    event_type: str
    scene: str
    status: str
    source: Optional[str] = None
    content: Optional[str] = None
    author_name: Optional[str] = None
    reply_summary: Optional[str] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    created_at: datetime


class AdminEventList(BaseModel):
    total: int
    items: list[AdminEventOut]


# ---------------------------------------------------------------- 仪表盘


class TrendPoint(BaseModel):
    day: str
    received: int = 0
    sent: int = 0


class EventBucket(BaseModel):
    event_type: str
    count: int


class AdminDashboardOut(BaseModel):
    users: dict
    bots: dict
    plugins: dict
    events: dict
    message_trend: list[TrendPoint] = Field(default_factory=list)
    event_distribution: list[EventBucket] = Field(default_factory=list)
    recent_events: list[AdminEventOut] = Field(default_factory=list)


# ---------------------------------------------------------------- 内容与配置


class AnnouncementCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    priority: int = Field(0, description="数值越大越靠前")
    enabled: bool = True


class AnnouncementOut(BaseModel):
    id: int
    title: str
    content: str
    priority: int = 0
    enabled: bool = True
    created_at: datetime
    updated_at: Optional[datetime] = None


class SystemConfigUpdate(BaseModel):
    """系统配置是 KV 表，这里只暴露常用的几个键。"""

    site_name: Optional[str] = None
    icp_number: Optional[str] = None
    allow_register: Optional[bool] = None
    # 易支付商户配置：留空则回落到 .env 里的 YIPAY_*
    yipay_gateway: Optional[str] = None
    yipay_pid: Optional[str] = None
    yipay_key: Optional[str] = None
    yipay_channel: Optional[str] = None
    yipay_return_url: Optional[str] = None
    yipay_submit_path: Optional[str] = None
    yipay_platform_public_key: Optional[str] = None
    yipay_customer_public_key: Optional[str] = None
    #: V2 站内下单要用的商户私钥（只写不回显，回显看 masked）
    yipay_merchant_private_key: Optional[str] = None


class SystemConfigOut(BaseModel):
    id: int = 0
    site_name: str = "QQ 机器人分发平台"
    icp_number: Optional[str] = None
    allow_register: bool = True
    #: 易支付：密钥只回显打码值，后台不展示明文商户密钥
    yipay_gateway: Optional[str] = None
    yipay_pid: Optional[str] = None
    yipay_key_masked: Optional[str] = None
    yipay_channel: Optional[str] = None
    yipay_return_url: Optional[str] = None
    yipay_submit_path: Optional[str] = None
    #: 公钥本来就是公开信息，回显完整值方便核对
    yipay_platform_public_key: Optional[str] = None
    yipay_customer_public_key: Optional[str] = None
    yipay_merchant_private_key_masked: Optional[str] = None
    updated_at: Optional[datetime] = None
