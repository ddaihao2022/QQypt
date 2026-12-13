from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class FunctionTriggers(BaseModel):
    """什么时候跑这个函数。"""

    all_messages: bool = Field(False, description="所有消息都跑（危险，谨慎）")
    commands: list[str] = Field(default_factory=list, description="命令前缀，如 ['/天气']")
    keywords: list[str] = Field(default_factory=list, description="包含任一关键词")


class FunctionCreate(BaseModel):
    bot_id: int
    name: str = Field(..., min_length=1, max_length=120)
    code: str = Field(..., description="必须定义 handle(ctx)")
    description: Optional[str] = Field(None, max_length=500)
    triggers: FunctionTriggers = Field(default_factory=FunctionTriggers)
    config: dict = Field(default_factory=dict, description="传给函数的私有配置")
    enabled: bool = True
    priority: int = 0
    timeout_ms: int = Field(5000, ge=200, le=30000)


class FunctionUpdate(BaseModel):
    name: Optional[str] = None
    code: Optional[str] = None
    description: Optional[str] = None
    triggers: Optional[FunctionTriggers] = None
    config: Optional[dict] = None
    enabled: Optional[bool] = None
    priority: Optional[int] = None
    timeout_ms: Optional[int] = Field(None, ge=200, le=30000)


class FunctionOut(BaseModel):
    id: int
    bot_id: int
    name: str
    description: Optional[str] = None
    code: str
    triggers: dict = Field(default_factory=dict)
    config: dict = Field(default_factory=dict)
    enabled: bool = True
    priority: int = 0
    timeout_ms: int = 5000
    run_count: int = 0
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


class FunctionRunIn(BaseModel):
    content: str = Field("", description="模拟用户输入")
    scene: str = Field("group", pattern="^(group|c2c|channel)$")
    author: Optional[str] = "测试用户"


class FunctionRunOut(BaseModel):
    ok: bool
    reply: Optional[dict] = None
    error: Optional[str] = None
    duration_ms: int = 0
