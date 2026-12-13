"""自定义 API 规则：入参与出参。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

MATCH_TYPES = ("exact", "fuzzy", "button")
TRIGGER_KINDS = ("command", "event", "schedule")


class ApiTriggerCommand(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=120)
    match_type: Literal["exact", "fuzzy", "button"] = "exact"


class ApiTriggers(BaseModel):
    kinds: list[Literal["command", "event", "schedule"]] = Field(
        default_factory=lambda: ["command"]
    )
    commands: list[ApiTriggerCommand] = Field(default_factory=list)
    event_types: list[str] = Field(default_factory=list)
    cron: Optional[str] = None

    @model_validator(mode="after")
    def _check(self):
        if not self.kinds:
            raise ValueError("至少选择一种触发方式")
        if "command" in self.kinds and not self.commands:
            raise ValueError("指令触发至少需要一个关键词")
        if "event" in self.kinds and not self.event_types:
            raise ValueError("事件触发至少需要勾选一个事件")
        if "schedule" in self.kinds and not (self.cron or "").strip():
            raise ValueError("定时触发需要填写 5 段 cron 表达式")
        return self


class ApiRuleBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    enabled: bool = True
    priority: int = 0

    triggers: ApiTriggers = Field(default_factory=ApiTriggers)

    arg_separator: str = Field("#", min_length=1, max_length=8)
    result_separator: str = Field("\n", max_length=32)
    scene: Literal["all", "group", "c2c"] = "all"

    http_method: Literal["GET", "POST"] = "GET"
    url_template: str = Field("", max_length=2000)
    headers_json: str = "{}"
    body_template: Optional[str] = None
    timeout_seconds: int = Field(10, ge=1, le=60)
    unicode_decode: bool = True

    reply_kind: Literal["text", "markdown", "card"] = "text"
    reply_template: str = Field("", max_length=4000)
    quote_reply: bool = False

    before_enabled: bool = False
    before_template: Optional[str] = None
    after_enabled: bool = False
    after_template: Optional[str] = None

    recall_seconds: int = Field(0, ge=0, le=120)

    error_enabled: bool = False
    error_reply: Optional[str] = None

    owner_only: bool = False
    c2c_owner_only: bool = False

    @field_validator("headers_json")
    @classmethod
    def _headers_is_object(cls, value: str) -> str:
        text = (value or "").strip() or "{}"
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"请求头不是合法 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("请求头必须是 JSON 对象")
        return text

    @field_validator("url_template")
    @classmethod
    def _url_shape(cls, value: str) -> str:
        text = (value or "").strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("请求 URL 必须以 http:// 或 https:// 开头")
        return text

    @model_validator(mode="after")
    def _reply_required(self):
        if not (self.reply_template or "").strip() and not self.error_enabled:
            raise ValueError("回复内容不能为空")
        return self


class ApiRuleIn(ApiRuleBase):
    bot_id: int


class ApiRuleUpdate(BaseModel):
    """PATCH 用：所有字段可选，只改传了的。"""

    name: Optional[str] = Field(None, min_length=1, max_length=120)
    enabled: Optional[bool] = None
    priority: Optional[int] = None
    triggers: Optional[ApiTriggers] = None
    arg_separator: Optional[str] = Field(None, min_length=1, max_length=8)
    result_separator: Optional[str] = Field(None, max_length=32)
    scene: Optional[Literal["all", "group", "c2c"]] = None
    http_method: Optional[Literal["GET", "POST"]] = None
    url_template: Optional[str] = Field(None, max_length=2000)
    headers_json: Optional[str] = None
    body_template: Optional[str] = None
    timeout_seconds: Optional[int] = Field(None, ge=1, le=60)
    unicode_decode: Optional[bool] = None
    reply_kind: Optional[Literal["text", "markdown", "card"]] = None
    reply_template: Optional[str] = Field(None, max_length=4000)
    quote_reply: Optional[bool] = None
    before_enabled: Optional[bool] = None
    before_template: Optional[str] = None
    after_enabled: Optional[bool] = None
    after_template: Optional[str] = None
    recall_seconds: Optional[int] = Field(None, ge=0, le=120)
    error_enabled: Optional[bool] = None
    error_reply: Optional[str] = None
    owner_only: Optional[bool] = None
    c2c_owner_only: Optional[bool] = None

    @field_validator("headers_json")
    @classmethod
    def _headers_is_object(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        text = value.strip() or "{}"
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"请求头不是合法 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("请求头必须是 JSON 对象")
        return text

    @field_validator("url_template")
    @classmethod
    def _url_shape(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        text = value.strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("请求 URL 必须以 http:// 或 https:// 开头")
        return text


class ApiRuleOut(ApiRuleBase):
    id: int
    bot_id: int
    run_count: int = 0
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ApiRuleList(BaseModel):
    total: int
    items: list[ApiRuleOut] = Field(default_factory=list)


class ApiRuleTestIn(BaseModel):
    text: str = Field("", max_length=2000)
    scene: Literal["group", "c2c", "channel"] = "group"
    user_id: Optional[str] = None
    group_id: Optional[str] = None
    button_data: Optional[str] = None
