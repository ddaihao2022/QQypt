from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class OpenApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="密钥备注名")
    scopes: list[str] = Field(
        default_factory=lambda: ["send"],
        description="权限范围：send 发消息 / read 读机器人列表",
    )


class OpenApiKeyUpdate(BaseModel):
    name: Optional[str] = None
    enabled: Optional[bool] = None
    scopes: Optional[list[str]] = None


class OpenApiKeyOut(BaseModel):
    id: int
    name: str
    key_masked: str = Field("", description="脱敏展示，如 sk-a1b2****9z8y")
    scopes: list[str] = Field(default_factory=list)
    enabled: bool = True
    call_count: int = 0
    review_status: str = Field("approved", description="pending / approved / rejected")
    review_note: Optional[str] = None
    last_used_at: Optional[datetime] = None
    created_at: datetime


class OpenApiKeyCreated(OpenApiKeyOut):
    key: str = Field(..., description="完整密钥，仅此一次返回")


class OpenApiKeyList(BaseModel):
    total: int
    keys: list[OpenApiKeyOut]


class OpenApiLogOut(BaseModel):
    id: int
    key_id: Optional[int] = None
    endpoint: str
    method: str
    status_code: Optional[int] = None
    payload: Optional[dict] = None
    ip_address: Optional[str] = None
    created_at: datetime


# ---------------------------------------------------------------- 对外调用入参


class SendMessageIn(BaseModel):
    """出站发消息。scene 决定 target 的含义。"""

    bot_id: int = Field(..., description="平台内的机器人 ID")
    scene: str = Field("group", pattern="^(group|c2c|channel)$")
    target: str = Field(..., description="group_openid / user_openid / channel_id")
    content: str = Field("", description="文本内容")
    markdown: Optional[dict] = Field(None, description="Markdown：{content} 或 {custom_template_id, params}")
    media: Optional[dict] = Field(None, description="富媒体：{file_info}")
    card: Optional[dict] = Field(None, description="图文卡片：{type:'tuwen', content:{...}}")
    keyboard: Optional[dict] = None
    msg_id: Optional[str] = Field(None, description="被动回复的消息 ID")
    msg_seq: int = 1
    event_id: Optional[str] = Field(None, description="响应事件时的 event_id")
    is_wakeup: bool = Field(False, description="单聊互动召回消息")
