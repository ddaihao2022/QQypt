from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class PluginOut(BaseModel):
    id: int
    name: str
    slug: Optional[str] = None
    author: Optional[str] = None
    version: str = "1.0.0"
    description: Optional[str] = None
    icon: Optional[str] = None
    category: Optional[str] = "general"
    tags: Optional[str] = None

    runtime: str = "process"
    entry: Optional[str] = None
    endpoint: Optional[str] = None
    permissions: list[str] = Field(default_factory=list)

    status: str = "reviewing"
    price: float = 0.0
    is_free: bool = True
    official: bool = False

    install_count: int = 0
    rating: float = 0.0
    rating_count: int = 0
    created_at: Optional[datetime] = None


class PluginDetail(PluginOut):
    #: manifest 原文，前端用来展示触发条件与作者说明
    manifest: dict = Field(default_factory=dict)
    #: 配置表单的 JSON Schema
    config_schema: dict = Field(default_factory=dict)
    #: 我是否已把它装到某个机器人上
    installed_on: list[int] = Field(default_factory=list)


class PluginListOut(BaseModel):
    total: int
    items: list[PluginOut]


class InstallCreate(BaseModel):
    bot_id: int
    plugin_id: int
    config: dict = Field(default_factory=dict)


class InstallUpdate(BaseModel):
    config: Optional[dict] = None
    enabled: Optional[bool] = None
    auto_update: Optional[bool] = None


class InstallOut(BaseModel):
    id: int
    bot_id: int
    plugin_id: int
    plugin_name: Optional[str] = None
    plugin_slug: Optional[str] = None
    runtime: str = "process"
    config: dict = Field(default_factory=dict)
    enabled: bool = True
    auto_update: bool = False
    installed_version: Optional[str] = None
    installed_at: Optional[datetime] = None
    #: 插件目录里的 manifest 是否还在（被删了要提示重装）
    manifest_ok: bool = True


class PluginOptionsIn(BaseModel):
    """请求某个配置项的候选值（例如「填完 key 之后拉模型列表」）。"""

    field: str
    #: 插件当前的配置草稿，用来渲染 `x-options` 里的 {字段} 模板
    config: dict = Field(default_factory=dict)


class PluginOptionItem(BaseModel):
    label: str
    value: str


class PluginOptionsOut(BaseModel):
    field: str
    ok: bool = False
    items: list[PluginOptionItem] = Field(default_factory=list)
    #: 命中的是 manifest 里第几个 endpoint，方便排查
    source: Optional[str] = None
    #: 全部 endpoint 都失败时的人话原因（前端显示成「可直接手填」）
    error: Optional[str] = None


# ---------------------------------------------------------------- 评分 / 反馈


class RatingIn(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    comment: str = Field("", max_length=500)


class RatingOut(BaseModel):
    id: int
    plugin_id: int
    user_id: int
    username: Optional[str] = None
    rating: int
    comment: Optional[str] = None
    created_at: datetime


class RatingSummary(BaseModel):
    average: float = 0.0
    count: int = 0
    #: {5: 3, 4: 1, ...}，1-5 星都在，没投的补 0
    distribution: dict[int, int] = Field(default_factory=dict)
    items: list[RatingOut] = Field(default_factory=list)


class MyRatingOut(RatingOut):
    plugin_name: Optional[str] = None


class FeedbackIn(BaseModel):
    plugin_id: int
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=2000)


class FeedbackReplyIn(BaseModel):
    reply: str = Field(..., min_length=1, max_length=2000)


class FeedbackOut(BaseModel):
    id: int
    plugin_id: int
    plugin_name: Optional[str] = None
    user_id: int
    username: Optional[str] = None
    title: str
    content: str
    status: str = "open"
    reply: Optional[str] = None
    replied_at: Optional[datetime] = None
    created_at: datetime
