"""AI 对话相关的请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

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
    #: 回答是否输出参考资料（正文 [S#] 标注 + 文末脚注）。默认开，
    #: 关闭后仍会使用知识库回答，只是不把来源标注展示给用户。
    citation_enabled: bool = True
    #: AI 服务来源：默认 TokenDance（用户自己的 OAuth 授权）；platform 为历史兼容路径
    ai_source: Literal["platform", "tokendance"] = "tokendance"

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
    #: 答案引用的来源快照（文件、段落、短摘录、是否在正文中标注）
    citations: list[dict] = Field(default_factory=list)
    #: 本次试跑的知识策略与命中情况（off/full/retrieval/fallback_full/miss）
    kb_mode: str = "off"
    kb_hit: bool = False
    rerank_used: bool = False
    retrieval_ms: int = 0
    #: AI 服务来源：tokendance（默认，用户自己的 TokenDance 账户按量计费）/ platform（旧平台路径）
    provider: str = "tokendance"
    #: TokenDance 调用失败时的恢复动作：top_up_balance / reauthorize_api_key / api_key_quota
    recovery_action: str = ""
    #: 试跑是否触发人工接管（不会真的发送通知）；正式调用会通知人工并回复接管话术
    handoff_required: bool = False
    handoff_reason: str = ""
    handoff_keyword: str = ""
    handoff_draft: str = ""


class AIHandoffUpdateIn(BaseModel):
    """机器人级人工接管/通知配置更新。

    飞书 webhook 与签名密钥不会回显明文：``None`` 表示保留已存值，空字符串表示清除；
    如需明确清空可分别传 ``clear_feishu_webhook`` / ``clear_feishu_secret``。
    """

    enabled: bool = False
    feishu_webhook: str | None = None
    clear_feishu_webhook: bool = False
    feishu_secret: str | None = None
    clear_feishu_secret: bool = False
    emails: str = ""
    keywords: str = ""
    ai_detect_enabled: bool = True
    reply_text: str = ""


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


class AIAnswerFeedbackOut(BaseModel):
    label: str
    note: Optional[str] = None
    updated_at: Optional[datetime] = None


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
    #: 以下为知识库可观测字段；老日志按 off / 0 兼容
    question: str = ""
    answer: str = ""
    kb_mode: str = "off"
    kb_hit: bool = False
    kb_chunks: int = 0
    rerank_used: bool = False
    retrieval_ms: Optional[int] = None
    citations: list[dict] = Field(default_factory=list)
    feedback: Optional[AIAnswerFeedbackOut] = None

    model_config = {"from_attributes": True}


class AIAnswerFeedbackIn(BaseModel):
    """人工正确性标注：正确/错误，可附一句原因。"""

    label: Literal["correct", "incorrect"]
    note: Optional[str] = Field(None, max_length=500)


class AIKnowledgeFileUpdateIn(BaseModel):
    """文件级启停；停用后立即不再参与任何召回，重新启用恢复原有索引。"""

    enabled: bool


class AIKnowledgeGapOut(BaseModel):
    """知识盲区记录。"""

    id: int
    bot_id: int
    question: str
    source_reason: str
    kb_mode: str = "off"
    status: str = "open"
    note: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class AIKnowledgeGapUpdateIn(BaseModel):
    """更新盲区状态，可附一句处理备注。"""

    status: Literal["open", "resolved", "ignored"]
    note: Optional[str] = Field(None, max_length=500)
