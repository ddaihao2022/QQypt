"""
Webhook 相关的 Pydantic 模式
"""
from pydantic import BaseModel, Field
from typing import Optional, Any
from datetime import datetime


class WebhookForwardCreate(BaseModel):
    """创建 Webhook 转发"""
    bot_id: int = Field(..., description="机器人 ID")
    target_url: str = Field(..., description="目标 URL")
    events: list[str] = Field(
        default_factory=lambda: ["message.create"],
        description="监听的事件类型"
    )
    enabled: bool = Field(True, description="是否启用")


class WebhookForwardUpdate(BaseModel):
    """更新 Webhook 转发"""
    target_url: Optional[str] = None
    events: Optional[list[str]] = None
    enabled: Optional[bool] = None


class WebhookForwardInDB(BaseModel):
    """Webhook 转发配置"""
    id: int
    bot_id: int
    user_id: int
    target_url: str
    events: list[str]
    enabled: bool
    success_count: int
    error_count: int
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True


class QQMessageEvent(BaseModel):
    """QQ 消息事件"""
    id: str = Field(..., description="消息 ID")
    author: dict = Field(..., description="发送者信息")
    content: str = Field(..., description="消息内容")
    timestamp: str = Field(..., description="时间戳")
    channel_id: Optional[str] = Field(None, description="频道 ID")
    guild_id: Optional[str] = Field(None, description="频道服务器 ID")
    message_type: str = Field("text", description="消息类型")
    attachments: Optional[list[dict]] = Field(default_factory=list, description="附件")


class QQWebhookPayload(BaseModel):
    """QQ Webhook 完整载荷"""
    op: int = Field(..., description="操作码")
    d: Any = Field(..., description="事件数据")
    s: Optional[int] = Field(None, description="序列号")
    t: Optional[str] = Field(None, description="事件类型")


class WebhookResponse(BaseModel):
    """Webhook 响应"""
    content: Optional[str] = Field(None, description="回复内容")
    msg_type: int = Field(0, description="消息类型：0 文本，1 图片，2 Markdown")
    markdown: Optional[dict] = Field(None, description="Markdown 内容")
    keyboard: Optional[dict] = Field(None, description="按钮")
    ark: Optional[dict] = Field(None, description="模板消息")
    message_reference: Optional[dict] = Field(None, description="引用消息")
