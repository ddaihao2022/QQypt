from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------- 欢迎语


class WelcomeCreate(BaseModel):
    bot_id: int
    name: Optional[str] = Field(None, max_length=80)
    content: str = Field(..., min_length=1, max_length=4000)
    kind: str = Field("text", pattern="^(text|markdown|card)$")
    extra_json: str = Field("{}", description="markdown 按钮 / card 内容（JSON 字符串）")
    trigger_events: list[str] = Field(
        default_factory=lambda: ["GROUP_ADD_ROBOT"],
        description="命中哪些事件时发，默认机器人入群",
    )
    scenes: Optional[str] = Field(None, description="group,c2c；留空表示全部")
    delay_seconds: int = Field(0, ge=0, le=300)
    group_whitelist: Optional[str] = Field(None, description='限定的 group_openid，JSON 数组')
    enabled: bool = True


class WelcomeUpdate(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None
    kind: Optional[str] = Field(None, pattern="^(text|markdown|card)$")
    extra_json: Optional[str] = None
    trigger_events: Optional[list[str]] = None
    scenes: Optional[str] = None
    delay_seconds: Optional[int] = Field(None, ge=0, le=300)
    group_whitelist: Optional[str] = None
    enabled: Optional[bool] = None


class WelcomeOut(BaseModel):
    id: int
    bot_id: int
    name: Optional[str] = None
    content: str
    kind: str = "text"
    extra_json: str = "{}"
    trigger_events: list[str] = Field(default_factory=list)
    scenes: Optional[str] = None
    delay_seconds: int = 0
    group_whitelist: Optional[str] = None
    enabled: bool = True
    trigger_count: int = 0
    created_at: datetime


# ---------------------------------------------------------------- 消息尾巴


class TailIn(BaseModel):
    content: str = Field("", max_length=2000, description="留空表示关闭尾巴")
    position: str = Field("append", pattern="^(append|prepend)$")
    kinds: Optional[str] = Field(None, description="text,markdown；留空表示默认两者")
    separator: str = Field("\n\n", max_length=16)
    enabled: bool = True


class TailOut(BaseModel):
    bot_id: int
    content: str = ""
    position: str = "append"
    kinds: Optional[str] = None
    separator: str = "\n\n"
    enabled: bool = False
    updated_at: Optional[datetime] = None


# ---------------------------------------------------------------- 发送日志


class SendLogOut(BaseModel):
    id: int
    scene: str
    target: Optional[str] = None
    kind: str
    msg_type: int = 0
    content: Optional[str] = None
    passive: bool = True
    msg_seq: Optional[int] = None
    status: str
    error_code: Optional[int] = None
    error: Optional[str] = None
    qq_msg_id: Optional[str] = None
    latency_ms: Optional[int] = None
    created_at: datetime


class SendLogList(BaseModel):
    total: int
    success: int = 0
    failed: int = 0
    items: list[SendLogOut] = Field(default_factory=list)


# ---------------------------------------------------------------- 全局敏感词


class GlobalFilterCreate(BaseModel):
    word: str = Field(..., min_length=1, max_length=200)
    action: str = Field("block", pattern="^(block|replace)$")
    replacement: Optional[str] = Field(None, max_length=200)
    note: Optional[str] = Field(None, max_length=200)
    enabled: bool = True


class GlobalFilterUpdate(BaseModel):
    word: Optional[str] = None
    action: Optional[str] = Field(None, pattern="^(block|replace)$")
    replacement: Optional[str] = None
    note: Optional[str] = None
    enabled: Optional[bool] = None


class GlobalFilterOut(BaseModel):
    id: int
    word: str
    action: str
    replacement: Optional[str] = None
    note: Optional[str] = None
    enabled: bool = True
    trigger_count: int = 0
    last_hit_at: Optional[datetime] = None
    created_at: datetime
