"""AI 对话：平台内置能力 + 按 token 计费。

和插件版（``plugins/yifayun-ai-chat``）的根本区别：

| | 插件版 | 这里 |
|---|---|---|
| 谁来出 Key | 用户自己申请，自己填 | 平台统一出，用户不知道也不需要知道 |
| 怎么收费 | 平台收不到钱 | 平台内买额度，按折合 token 扣 |
| 怎么开 | 上传 zip → 装 → 填配置 | 机器人详情里一个开关 |
| 配置在哪 | ``plugin_installs.config_json`` | ``bot_ai_configs``，和机器人同生命周期 |

计费单位是「**折合 token**」而不是原始 token：输出比输入贵，
所以 ``cost = tokens_in + tokens_out × output_weight``（默认 3）。
卖的时候只说 token 数，用户能直观理解；加权系数留在模型表里，平台侧调价不用改代码。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.db.base import Base


class AIModel(Base):
    """平台预置的对话模型。

    ``api_key`` 是平台自己的上游密钥（AES-GCM 密文，见 ``core.crypto``），
    任何接口都不回显，用户侧只看到 ``name``。
    """

    __tablename__ = "ai_models"

    id = Column(Integer, primary_key=True, index=True)
    #: 前端和配置里引用的稳定标识，如 ``deepseek-chat``
    code = Column(String(40), unique=True, nullable=False, index=True)
    #: 展示名，如「DeepSeek 快速回答」
    name = Column(String(80), nullable=False)
    vendor = Column(String(40), default="")
    #: OpenAI 兼容根地址，如 https://api.deepseek.com/v1 （不含 /chat/completions）
    base_url = Column(String(300), nullable=False)
    #: 传给上游的 model 字段
    upstream_model = Column(String(120), nullable=False)
    #: 上游密钥（密文）
    api_key = Column(String(512), nullable=True)

    #: 输出的加权系数：cost = in + out × weight
    output_weight = Column(Integer, default=3, nullable=False)
    #: 单次回复上限
    max_tokens = Column(Integer, default=800, nullable=False)
    #: 上游超时（秒）。QQ 被动回复有时效，别设太长
    timeout_seconds = Column(Integer, default=25, nullable=False)

    enabled = Column(Boolean, default=True, nullable=False)
    #: 模型用途：chat=对话；embedding=向量化（只有它才用来算分块向量）
    kind = Column(String(16), default="chat", nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AICreditPack(Base):
    """可售卖的 AI 额度包。

    用户用钱包余额买，买完直接进 ``ai_credit_accounts.balance``，
    不设过期时间 —— 预付额度过期是纯恶心人的设计，不学。
    """

    __tablename__ = "ai_credit_packs"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(80), nullable=False)
    #: 折合 token 数
    tokens = Column(BigInteger, nullable=False, default=0)
    #: 赠送额度（活动用，正常 0）
    bonus = Column(BigInteger, default=0, nullable=False)
    price = Column(Float, nullable=False, default=0.0)
    tagline = Column(String(200), default="")
    highlight = Column(Boolean, default=False, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AICreditAccount(Base):
    """账号的 AI 额度余额。

    余额是唯一真相，``total_granted / total_used`` 只用于对账展示，
    不能拿它们相减反推余额 —— 中间可能有管理员调账。
    """

    __tablename__ = "ai_credit_accounts"
    __table_args__ = (UniqueConstraint("user_id", name="uq_ai_credit_user"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    balance = Column(BigInteger, default=0, nullable=False)
    total_granted = Column(BigInteger, default=0, nullable=False)
    total_used = Column(BigInteger, default=0, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AICreditLog(Base):
    """额度流水（只追加）。"""

    __tablename__ = "ai_credit_logs"
    __table_args__ = (
        Index("ix_ai_credit_log_user", "user_id", "created_at"),
        Index("ix_ai_credit_log_order", "order_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    order_id = Column(
        Integer, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True
    )
    #: grant（充值/赠送）/ consume（调用消耗）/ refund（退还）/ adjust（管理员调账）
    kind = Column(String(16), nullable=False)
    #: 正数入账，负数出账
    delta = Column(BigInteger, nullable=False)
    balance_after = Column(BigInteger, nullable=False)
    description = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AIUsageLog(Base):
    """每次模型调用的明细。

    保留策略跟 ``bot_events`` 一致（默认 30 天），用户能自己查「这句花了多少」。
    """

    __tablename__ = "ai_usage_logs"
    __table_args__ = (
        Index("ix_ai_usage_bot_created", "bot_id", "created_at"),
        Index("ix_ai_usage_user_created", "user_id", "created_at"),
        Index("ix_ai_usage_created_brin", "created_at", postgresql_using="brin"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    bot_id = Column(Integer, nullable=False)
    event_id = Column(String(256), nullable=True)
    scene = Column(String(16), nullable=True)
    model_code = Column(String(40), nullable=True)
    #: 提问者的 openid，用于「单个用户每天上限」和按人统计
    asker = Column(String(128), nullable=True)

    tokens_in = Column(Integer, default=0, nullable=False)
    tokens_out = Column(Integer, default=0, nullable=False)
    #: 实际扣掉的折合 token
    cost_tokens = Column(BigInteger, default=0, nullable=False)

    latency_ms = Column(Integer, nullable=True)
    ok = Column(Boolean, default=True, nullable=False)
    error = Column(String(300), nullable=True)

    # ---- 内容审计 ----
    #: 用户提问（截断到 2000 字，够回看原文）
    question = Column(Text, nullable=True)
    #: AI 回复正文。**流式调用也写全文**，不然事后查不到机器人到底说了什么
    answer = Column(Text, nullable=True)
    #: 风险判定：none 正常 / warn 命中替换类词 / blocked 命中拦截词
    risk_level = Column(String(16), default="none", nullable=False)
    #: 命中的是哪个词、怎么处理的，给人看
    risk_reason = Column(String(300), nullable=True)
    #: 是否走了流式（审计时区分「一次性」和「分片」）
    streamed = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AIKnowledgeFile(Base):
    """机器人上传的知识库文件。

    正文单独存表而不是塞进 ``bot_ai_configs.knowledge``：
    配置那一行每次对话都要读，把几十 KB 的正文挂在上面会拖慢所有查询。
    """

    __tablename__ = "ai_knowledge_files"
    __table_args__ = (Index("ix_ai_kb_bot", "bot_id", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(
        Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename = Column(String(200), nullable=False)
    ext = Column(String(16), nullable=True)
    size_bytes = Column(Integer, default=0, nullable=False)
    #: 提取出的正文字符数，前端用来提示「这份文件占了多少上下文」
    chars = Column(Integer, default=0, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AIKnowledgeChunk(Base):
    """知识库分块，供大知识库做关键词检索。

    为什么存 tokens：检索时如果每次都把几十万字重新分词，一次对话要多花几百毫秒。
    上传时算好存下来，检索只做集合运算，几千块也是毫秒级。
    """

    __tablename__ = "ai_knowledge_chunks"
    __table_args__ = (
        Index("ix_ai_chunk_bot", "bot_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(
        Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_id = Column(
        Integer,
        ForeignKey("ai_knowledge_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 在文件内的序号，拼回去时按它排序
    idx = Column(Integer, default=0, nullable=False)
    text = Column(Text, nullable=False)
    chars = Column(Integer, default=0, nullable=False)
    #: 空格分隔的检索词（中文 2-gram + 英文单词），检索时直接 split
    tokens = Column(Text, nullable=True)
    #: AI 生成的检索标签（同义词、口语化说法），建索引后合并进 tokens
    ai_index = Column(Text, nullable=True)
    #: 向量（JSON 数组）。配了 embedding 模型时才有，用于语义检索
    embedding = Column(Text, nullable=True)
    #: 向量维度，换模型后维度变了对不上，靠它判断要不要重算
    embedding_dim = Column(Integer, nullable=True)
    #: 建索引的时间，前端用来显示「已建/未建」
    indexed_at = Column(DateTime, nullable=True)


class BotAIConfig(Base):
    """机器人级的 AI 对话配置。

    默认 ``enabled=False``：内置能力必须显式打开，否则会和已装的聊天插件抢消息。
    """

    __tablename__ = "bot_ai_configs"
    __table_args__ = (UniqueConstraint("bot_id", name="uq_bot_ai_config"),)

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(
        Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )

    enabled = Column(Boolean, default=False, nullable=False)
    #: 引用 ``ai_models.code``；为空时用第一台启用的模型
    model_code = Column(String(40), nullable=True)

    #: 人设 / 系统提示词
    system_prompt = Column(Text, nullable=True)
    #: 简易知识库：直接拼进 system，适合几十条以内的问答
    knowledge = Column(Text, nullable=True)

    #: 是否把「知识库文件 + 手填说明」拼进提示词。
    #: 默认关：上传资料的人往往没意识到每轮对话都要把这些内容发一遍，
    #: 成本能差 5-10 倍。前端开启时必须弹窗确认。
    knowledge_enabled = Column(Boolean, default=False, nullable=False)
    #: 群里第一次被叫到时的招呼语（可选）
    greeting = Column(Text, nullable=True)
    #: 命中每日上限时的兜底话术
    fallback = Column(Text, nullable=True)
    #: 上游报错时的兜底话术
    error_text = Column(Text, nullable=True)
    #: 回复命中平台/机器人拦截词时，用来替换的那句话
    blocked_text = Column(Text, nullable=True)

    #: 生效场景，逗号分隔：group,c2c,channel
    scenes = Column(String(32), default="group,c2c", nullable=False)
    #: 流式输出：
    #: auto（默认）= 单聊用官方 stream_messages 逐字刷新、群聊一次性发完整内容；
    #: off = 全部一次性发送。
    #: 群聊没有「流式」这个选项——官方群消息接口明确不支持流式参数。
    stream_mode = Column(String(16), default="auto", nullable=False)
    #: 上下文保留轮数（一问一答算一轮），0 = 不记上下文
    context_turns = Column(Integer, default=6, nullable=False)
    max_tokens = Column(Integer, default=800, nullable=False)
    temperature = Column(Float, default=0.7, nullable=False)

    #: 单个用户每天最多问几次（按 openid 计）
    per_user_daily = Column(Integer, default=100, nullable=False)
    #: 这台机器人每分钟最多调几次（进程内滑动窗口，防刷）
    per_bot_minute = Column(Integer, default=20, nullable=False)
    #: 用户输入超过这个长度就截断，防止一条消息烧掉几万 token
    max_input_chars = Column(Integer, default=500, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
