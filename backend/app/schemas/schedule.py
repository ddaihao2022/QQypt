"""定时消息的入参 / 出参。

``daily_time`` 与 ``cron_expr`` 不在 pydantic 层做正则校验：
格式错了要回 400 + 人话，而不是 422 的字段错误，所以统一交给
接口层的 ``compute_next_run`` 去报错。
"""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ScheduleCreate(BaseModel):
    bot_id: int
    name: Optional[str] = Field(None, max_length=100)
    content: str = Field(..., min_length=1, max_length=8000)
    kind: str = Field("text", pattern="^(text|markdown|card)$")
    extra_json: str = Field("{}", description="markdown 键盘 / card 内容（JSON 字符串）")
    scene: str = Field("group", pattern="^(group|c2c)$")
    target: str = Field(..., min_length=1, max_length=120, description="group_openid 或 user_openid")

    schedule_type: str = Field("interval", pattern="^(interval|daily|cron)$")
    interval_minutes: Optional[int] = Field(None, ge=1, le=525600)
    daily_time: Optional[str] = Field(None, max_length=5, description='"09:30"')
    cron_expr: Optional[str] = Field(None, max_length=60, description="5 段：分 时 日 月 周")

    enabled: bool = True


class ScheduleUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    content: Optional[str] = Field(None, min_length=1, max_length=8000)
    kind: Optional[str] = Field(None, pattern="^(text|markdown|card)$")
    extra_json: Optional[str] = None
    scene: Optional[str] = Field(None, pattern="^(group|c2c)$")
    target: Optional[str] = Field(None, min_length=1, max_length=120)

    schedule_type: Optional[str] = Field(None, pattern="^(interval|daily|cron)$")
    interval_minutes: Optional[int] = Field(None, ge=1, le=525600)
    daily_time: Optional[str] = Field(None, max_length=5)
    cron_expr: Optional[str] = Field(None, max_length=60)

    enabled: Optional[bool] = None


class ScheduleToggle(BaseModel):
    enabled: bool


class ScheduleOut(BaseModel):
    id: int
    bot_id: int
    name: Optional[str] = None
    content: str
    kind: str = "text"
    extra_json: str = "{}"
    scene: str = "group"
    target: str
    schedule_type: str = "interval"
    interval_minutes: Optional[int] = None
    daily_time: Optional[str] = None
    cron_expr: Optional[str] = None
    enabled: bool = True
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    last_result: Optional[str] = None
    run_count: int = 0
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
