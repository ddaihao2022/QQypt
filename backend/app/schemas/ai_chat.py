"""AI 对话相关的请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class AIBotConfigIn(BaseModel):
    """机器人 AI 配置。PUT 是全量覆盖，没传的字段取默认值。"""

    enabled: bool = False
    model_code: Optional[str] = None
    system_prompt: Optional[str] = None
    knowledge: Optional[str] = None
    greeting: Optional[str] = None
    fallback: Optional[str] = None
    error_text: Optional[str] = None
    #: 回复命中拦截词时用来替换的话术（留空用平台默认）
    blocked_text: Optional[str] = None

    #: 是否启用知识库。关闭时一个字都不拼进提示词 —— 这是成本开关，
    #: 前端开启时必须弹窗确认（每轮对话都会多花几倍 token）
    knowledge_enabled: bool = False

    #: 生效场景，逗号分隔
    scenes: str = Field("group,c2c", max_length=32)

    #: 流式输出：auto（默认）= 单聊流式 + 群聊一次性；off = 全部一次性
    stream_mode: str = Field("auto", pattern="^(off|auto|c2c)$")

    context_turns: int = Field(6, ge=0, le=20, description="保留几轮上下文，0 为不记")
    max_tokens: int = Field(800, ge=64, le=4000)
    temperature: float = Field(0.7, ge=0.0, le=2.0)

    per_user_daily: int = Field(100, ge=0, le=10000, description="单用户每天上限，0 不限")
    per_bot_minute: int = Field(20, ge=0, le=600, description="每分钟上限，0 不限")
    max_input_chars: int = Field(500, ge=10, le=4000)


class AIBotConfigOut(AIBotConfigIn):
    bot_id: int
    updated_at: Optional[datetime] = None
    #: 当前额度余额（折合 token），前端直接展示
    credit_balance: int = 0


class AITestIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class AITestOut(BaseModel):
    ok: bool
    answer: str = ""
    error: str = ""
    model: str = ""
    model_code: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_tokens: int = 0
    latency_ms: int = 0
    #: 实际拼出来的系统提示词，方便用户看清「人设 + 知识」是怎么组合的
    system_prompt: str = ""


class AIModelOut(BaseModel):
    code: str
    name: str
    vendor: str = ""


class AIPackOut(BaseModel):
    id: int
    code: str
    name: str
    tokens: int
    bonus: int
    price: float
    tagline: str = ""
    highlight: bool = False
    #: 折合每百万 token 的价格，前端算好直接显示
    price_per_million: float = 0.0


class AIAccountOut(BaseModel):
    balance: int
    total_granted: int
    total_used: int
    month: str
    month_cost: int
    month_calls: int
    month_tokens_in: int
    month_tokens_out: int


class AIPackBuyIn(BaseModel):
    quantity: int = Field(1, ge=1, le=10)
    #: 支付通道：alipay / wxpay / qqpay（由易支付决定实际可用的）
    channel: str = Field("alipay", max_length=16)


class AIPackBuyOut(BaseModel):
    ok: bool
    order_id: int
    order_no: str
    #: 本单到账多少 token
    tokens: int
    #: 当前余额（下单时点，未包含本单）
    balance: int
    #: qrcode=扫码、jump=跳转收银台、manual=通道不可用（人工确认）、free=0 元直接到账
    mode: str = "qrcode"
    qr_text: Optional[str] = None
    pay_url: Optional[str] = None
    amount: float = 0.0
    message: str = ""


class AIUsageLogOut(BaseModel):
    id: int
    bot_id: int
    scene: Optional[str] = None
    model_code: Optional[str] = None
    tokens_in: int
    tokens_out: int
    cost_tokens: int
    latency_ms: Optional[int] = None
    ok: bool
    error: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}
