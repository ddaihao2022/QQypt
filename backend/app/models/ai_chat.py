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
    CheckConstraint,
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
        Index("ix_ai_usage_kb_mode_created", "kb_mode", "created_at"),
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

    # ---- 知识库可观测性 ----
    #: 本次问答的知识库策略：
    #: off=未启用/没有可用文件；full=小库全量；retrieval=大库混合检索命中；
    #: fallback_full=检索未命中但退回全量；miss=检索未命中且没有兜底。
    kb_mode = Column(String(16), default="off", nullable=False)
    #: 本次回答是否带着知识库内容（检索命中或全量成功注入）
    kb_hit = Column(Boolean, default=False, nullable=False)
    #: 带进提示词的来源数量（检索为 top-K，全量为启用的文件数）
    kb_chunks = Column(Integer, default=0, nullable=False)
    #: 答案里展示/使用的来源快照（JSON 数组，含文件、段落和摘录）。
    #: 用快照而不是每次回查文件：资料后续被修改或撤回，历史问答仍能核对当时引用了什么。
    kb_citations = Column(Text, nullable=True)
    #: 是否真正经过了 rerank 模型重排（没配重排模型或失败时保持 RRF 顺序，此列为 False）
    rerank_used = Column(Boolean, default=False, nullable=False)
    #: 混合检索总耗时（毫秒）。只覆盖召回/融合/重排，不含大模型生成。
    retrieval_ms = Column(Integer, nullable=True)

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
    #: 文件级启停。关闭后不参与全量注入、关键词召回、向量召回与 FAQ 召回；
    #: 数据、分块、向量和 FAQ 都保留，重新打开即可恢复，不用重新花成本建索引。
    enabled = Column(Boolean, default=True, nullable=False)
    #: 正文 SHA-256（摄取幂等 / 增量索引用）：同一文件重复上传相同内容直接跳过，
    #: 内容变了只替换这一个文件的分块，其它文件已有的向量与索引不动。
    content_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, nullable=True)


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
    #: 该块是否已经跑过 FAQ 自动生成（成功或失败都标记，避免一块坏数据卡死整批）
    faq_indexed_at = Column(DateTime, nullable=True)


class AIKnowledgeFAQ(Base):
    """从知识库分块自动生成的 FAQ，作为额外的一路召回来源。

    FAQ 不是独立资料：它始终挂在原始文件和分块上，引用时回指原文件的段落，
    文件被停用/删除/更新时随文件一起失效，避免答案引用一份已撤回的资料。
    """

    __tablename__ = "ai_knowledge_faqs"
    __table_args__ = (
        Index("ix_ai_kb_faq_bot_file", "bot_id", "file_id"),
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
    #: 来源分块。分块删除时置空，FAQ 本身由文件级联删除。
    source_chunk_id = Column(
        Integer,
        ForeignKey("ai_knowledge_chunks.id", ondelete="SET NULL"),
        nullable=True,
    )
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    #: 空格分隔的检索词（问题 + 答案），供关键词召回直接集合运算
    tokens = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AIAnswerFeedback(Base):
    """问答正确性的人工标注（质量报表的准确率分子/分母）。

    准确率不能靠模型自评，也不该拿「有没有引用」冒充。这里让机器人主人在
    质量报表里对成功问答标「正确 / 错误」，报表按已标注样本计算准确率和标注覆盖率。
    """

    __tablename__ = "ai_answer_feedback"
    __table_args__ = (
        UniqueConstraint("log_id", name="uq_ai_answer_feedback_log"),
        CheckConstraint(
            "label IN ('correct', 'incorrect')",
            name="ck_ai_answer_feedback_label",
        ),
        Index("ix_ai_answer_feedback_user_created", "user_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    log_id = Column(
        Integer,
        ForeignKey("ai_usage_logs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 与 ai_usage_logs.user_id 同口径（机器人主人），不加用户外键以保持日志表的高频写入特性
    user_id = Column(Integer, nullable=False)
    #: correct / incorrect
    label = Column(String(16), nullable=False)
    note = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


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
    #: AI 服务来源：tokendance（默认，用户自己的 TokenDance OAuth 授权按量计费）
    #: 或 platform（旧平台自有模型路径，仅保留给历史/内部兼容，不再在界面售卖额度）。
    ai_source = Column(String(16), default="tokendance", nullable=False)

    #: 人设 / 系统提示词
    system_prompt = Column(Text, nullable=True)
    #: 简易知识库：直接拼进 system，适合几十条以内的问答
    knowledge = Column(Text, nullable=True)

    #: 是否把「知识库文件 + 手填说明」拼进提示词。
    #: 默认关：上传资料的人往往没意识到每轮对话都要把这些内容发一遍，
    #: 成本能差 5-10 倍。前端开启时必须弹窗确认。
    knowledge_enabled = Column(Boolean, default=False, nullable=False)
    #: 回答里是否输出参考资料信息（正文 [S#] 标注 + 文末「参考资料」脚注）。
    #: 默认开，保持已有机器人的引用行为；关闭只影响给用户看的答案，
    #: 知识库检索本身照常执行，不影响命中与计费。
    citation_enabled = Column(Boolean, default=True, nullable=False)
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


class TokenDanceAuthorization(Base):
    """用户通过 OAuth 式 PKCE 授权给本产品的 TokenDance API Key。

    一个 QBot 用户一行；key 用平台主密钥 AES-GCM 加密存储，接口永远只回脱敏 hint。
    模型调用使用该用户的 TokenDance 账户余额，不再扣 QBot AI 额度。
    recovery_action 缓存最近一次上游 ``TokenDance-Recovery-Action``，
    用于在控制台引导充值/重新授权/等待周期额度。
    """

    __tablename__ = "tokendance_authorizations"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_tokendance_auth_user"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    api_key_encrypted = Column(Text, nullable=False)
    #: 仅首尾脱敏提示（如 abcd********wxyz），不存明文
    key_masked = Column(String(32), default="", nullable=False)
    #: connected / authorization_lost 等可读状态；是否需处理主要由 recovery_action 决定
    status = Column(String(24), default="connected", nullable=False)
    #: top_up_balance / reauthorize_api_key / api_key_quota / 空串（正常）
    recovery_action = Column(String(32), default="", nullable=False)
    recovery_detail = Column(String(300), default="", nullable=False)
    #: 授权时使用的应用归因 App URL（与请求头 X-App-URL 保持一致）
    app_url = Column(String(300), default="", nullable=False)
    authorized_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_used_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class TokenDanceOAuthState(Base):
    """OAuth PKCE 一次性 state 与加密的 code_verifier（10 分钟有效，用完即删）。"""

    __tablename__ = "tokendance_oauth_states"

    id = Column(Integer, primary_key=True, index=True)
    state_hash = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_verifier_encrypted = Column(Text, nullable=False)
    callback_url = Column(String(500), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AIHandoffConfig(Base):
    """机器人级人工接管与通知配置（飞书自定义机器人 webhook + 邮件）。"""

    __tablename__ = "ai_handoff_configs"
    __table_args__ = (
        UniqueConstraint("bot_id", name="uq_ai_handoff_bot"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(
        Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    enabled = Column(Boolean, default=False, nullable=False)
    #: 飞书自定义机器人 webhook 完整地址；含 access token，必须加密保存
    feishu_webhook_encrypted = Column(Text, default="", nullable=False)
    #: 可选：飞书机器人「签名校验」密钥；加密保存
    feishu_secret_encrypted = Column(Text, default="", nullable=False)
    #: 接收通知的邮箱，多个用英文/中文逗号或分号分隔
    emails = Column(String(1000), default="", nullable=False)
    #: 用户消息命中这些词直接转人工；留空用内置默认词
    keywords = Column(String(1000), default="", nullable=False)
    #: 是否让 AI 判断并在需要人工时输出标记（关闭后只按显式关键词触发）
    ai_detect_enabled = Column(Boolean, default=True, nullable=False)
    reply_text = Column(
        String(500),
        default="这个问题需要人工同事进一步处理，我已经帮您转给人工，请稍等。",
        nullable=False,
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AIKnowledgeGap(Base):
    """知识盲区雷达：AI 回答「知识库没覆盖到」或「转人工」时记录的问题。

    只记录**该机器人确实发生**的两类信号，用来回答「知识库到底漏了哪些问题」：
    - ``source_reason=miss``：知识库已启用、检索零命中且没有退回全量（大库未命中）；
    - ``source_reason=handoff_keyword`` / ``handoff_ai``：真正触发人工接管的请求。

    不记录没开知识库、没开 AI、寒暄、纯额度不足等场景 —— 那些不是知识盲区，
    把它们混进来只会稀释「该补什么资料」的判断。
    """

    __tablename__ = "ai_knowledge_gaps"
    __table_args__ = (
        CheckConstraint(
            "source_reason IN ('miss', 'handoff_keyword', 'handoff_ai')",
            name="ck_ai_knowledge_gap_source",
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'ignored')",
            name="ck_ai_knowledge_gap_status",
        ),
        Index("ix_ai_knowledge_gap_bot_created", "bot_id", "created_at"),
        Index("ix_ai_knowledge_gap_user_created", "user_id", "created_at"),
        Index("ix_ai_knowledge_gap_status_created", "status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    bot_id = Column(
        Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 用户原问题（截断到 2000 字，够回看原文）
    question = Column(Text, nullable=False)
    #: 触发来源：miss=知识库未命中；handoff_keyword=显式关键词转人工；handoff_ai=AI 判断转人工
    source_reason = Column(String(24), nullable=False)
    #: 触发时的知识库策略（off/full/retrieval/fallback_full/miss），盲区多为 miss
    kb_mode = Column(String(16), default="off", nullable=False)
    #: open（待处理）/ resolved（已补资料或已确认）/ ignored（误报，无需处理）
    status = Column(String(16), default="open", nullable=False)
    #: 处理备注：补了哪份资料、怎么确认的，给后面复盘留痕
    note = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
