from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.models.keyword import FilterAction, MatchType, ReplyKind


class KeywordReplyCreate(BaseModel):
    bot_id: int = Field(..., description="机器人 ID")
    keyword: str = Field(..., min_length=1, max_length=500, description="关键词或正则")
    reply: str = Field(..., min_length=1, max_length=4000, description="回复内容")
    match_type: MatchType = Field(default=MatchType.EXACT)
    reply_kind: ReplyKind = Field(default=ReplyKind.TEXT, description="text/markdown/ark")
    extra_json: str = Field("{}", description="markdown 按钮或 ark 模板参数（JSON 字符串）")
    priority: int = Field(default=0, description="数值越大越优先")
    enabled: bool = True
    scenes: Optional[str] = Field(None, description="group,c2c,channel；留空表示全部")
    note: Optional[str] = Field(None, max_length=200)


class KeywordReplyUpdate(BaseModel):
    keyword: Optional[str] = None
    reply: Optional[str] = None
    match_type: Optional[MatchType] = None
    reply_kind: Optional[ReplyKind] = None
    extra_json: Optional[str] = None
    priority: Optional[int] = None
    enabled: Optional[bool] = None
    scenes: Optional[str] = None
    note: Optional[str] = None


class KeywordReplyInfo(BaseModel):
    id: int
    bot_id: int
    keyword: str
    reply: str
    match_type: MatchType
    reply_kind: ReplyKind
    extra_json: Optional[str] = "{}"
    priority: int
    enabled: bool
    scenes: Optional[str] = None
    note: Optional[str] = None
    trigger_count: int = 0
    last_hit_at: Optional[datetime] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class KeywordFilterCreate(BaseModel):
    bot_id: int
    word: str = Field(..., min_length=1, max_length=200)
    action: FilterAction = Field(default=FilterAction.BLOCK)
    replacement: Optional[str] = Field(None, max_length=200, description="action=replace 时必填")
    enabled: bool = True


class KeywordFilterUpdate(BaseModel):
    word: Optional[str] = None
    action: Optional[FilterAction] = None
    replacement: Optional[str] = None
    enabled: Optional[bool] = None


class KeywordFilterInfo(BaseModel):
    id: int
    bot_id: int
    word: str
    action: FilterAction
    replacement: Optional[str] = None
    enabled: bool = True
    trigger_count: int = 0
    last_hit_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class MatchTestRequest(BaseModel):
    bot_id: int
    text: str = Field(..., description="想测试的输入内容")
    scene: str = Field("group", description="group / c2c / channel")


class MatchTestResult(BaseModel):
    blocked: bool = False
    filtered_text: str = ""
    matched: bool = False
    reply_id: Optional[int] = None
    keyword: Optional[str] = None
    reply: Optional[str] = None
    reply_kind: Optional[str] = None
    trace: list[str] = Field(default_factory=list, description="逐条规则的判定过程")
