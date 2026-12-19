from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


class Settings(BaseSettings):
    # 应用配置
    APP_NAME: str = "QQ机器人SaaS平台"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True
    # 是否打印每条 SQL（调试时才开，日志量很大）
    SQL_ECHO: bool = False
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 10080  # 7天
    
    # 数据库：只支持 PostgreSQL（asyncpg 驱动）。
    # 不再支持 SQLite —— 它是单写者模型，写入量一大就全库串行排队，
    # 也没有真正的连接池与并发控制，扛不住上线后的读写量。
    DATABASE_URL: str = "postgresql+asyncpg://ypt:ypt@127.0.0.1:5432/ypt"

    # 连接池。每个连接对应一个 PG 后端进程，池子总和不要超过 max_connections。
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800
    # 单条 SQL 超过这个毫秒数打日志（排查慢查询）
    DB_SLOW_QUERY_MS: int = 500

    # 出站请求是否走系统代理。默认 **不走**：
    # httpx 默认 trust_env=True，会读 Windows 注册表 / 环境变量里的代理，
    # 本机开了 VPN 代理时，服务端调 QQ 接口会被塞进代理里、TLS 直接失败
    # （表现为 httpx.ConnectError，而不是 QQ 的 100007）。服务器上更不该隐式走代理。
    HTTP_TRUST_ENV: bool = False

    # ---- 高频表的经济设置：压住写放大 + 自动清老数据 ----
    # 事件原始 payload 怎么存：compact=只存排障必需字段（默认，几十~几百字节）
    #                        full=整包 JSON（调试用，写放大 3-10 倍）
    #                        off=不存
    EVENT_RAW_MODE: str = "compact"
    # 消息正文最多存多少字符（长文本会撑大行、拖慢全表扫描）
    EVENT_CONTENT_MAX_CHARS: int = 4000

    # ---- 消息配额（bot.quota，0 表示不限）----
    # 是否真的拦：True → 用尽后事件只入库不处理（并在事件里写清原因）
    QUOTA_ENFORCE: bool = True
    # 用到多少百分比给机主发一封预警邮件（用尽时还会再发一封）
    QUOTA_WARN_PERCENT: int = 90

    # 是否按套餐限制机器人数 / 插件数（默认关：先只卡「发送额度」这一条计费口径）
    PLAN_ENFORCE_LIMITS: bool = False

    # 极验脚本加载不出来时，允许客户端声明 fallback，用「邮箱验证码 + 频率限制」顶替人机验证。
    # 只对本身就要邮箱验证的场景有意义（注册 / 找回密码），且会写日志。
    CAPTCHA_FALLBACK: bool = True

    # 自动清理：RETENTION_ENABLED=false 表示完全不清理
    RETENTION_ENABLED: bool = True
    RETENTION_EVENTS_DAYS: int = 30          # bot_events（消息流水，最热）
    RETENTION_SEND_LOGS_DAYS: int = 30       # send_logs（发送日志）
    RETENTION_OPENAPI_LOGS_DAYS: int = 14    # openapi_logs（开放接口调用）
    RETENTION_LOGIN_LOGS_DAYS: int = 90      # login_logs（登录审计）
    RETENTION_GLOBAL_LOGS_DAYS: int = 90     # global_logs（后台操作审计）
    RETENTION_EMAIL_CODES_DAYS: int = 7      # email_codes（验证码，过期就没用了）
    # 每批删除行数：小批量删，避免长事务与表膨胀
    RETENTION_BATCH_SIZE: int = 5000
    # 每天几点跑（本机本地时间，0-23）
    RETENTION_HOUR_LOCAL: int = 4
    
    # 凭据加密（base64 的 32 字节密钥）。留空则由 SECRET_KEY 派生，生产请显式配置。
    CREDENTIAL_ENCRYPTION_KEY: str = ""

    # QQ OpenAPI v2
    # 2026-08-10 起官方把所有接口域名统一到 api.bot.qq.com；
    # api.sgroup.qq.com 是老域名，新接口只在新区。
    QQ_API_BASE_URL: str = "https://api.bot.qq.com"
    QQ_SANDBOX_API_BASE_URL: str = "https://sandbox.api.bot.qq.com"
    # 取 access_token 的地址：官方文档给出的也是 api.bot.qq.com，不是 bots.qq.com
    QQ_TOKEN_URL: str = "https://api.bot.qq.com/app/getAppAccessToken"
    # token 有效期 7200 秒；临近过期 60 秒内刷新会拿到新值，旧值仍有 60 秒余量
    QQ_TOKEN_REFRESH_MARGIN: int = 60

    # 平台对外可访问的根地址，用于生成给用户填到 QQ 开放平台的回调 URL
    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"
    #: 平台出口 IP（填到 QQ 开放平台「IP 白名单」用；留空则页面不显示这一项）
    PUBLIC_IP: str = ""
    #: QQ 互联（网站扫码登录）的 AppID / AppKey；没配就走手动填 AppID+Secret
    QQCONNECT_APPID: str = ""
    QQCONNECT_APPKEY: str = ""
    CALLBACK_PATH: str = "/api/v1/cb"
    # 校验 QQ 推送的 Ed25519 签名（生产必须开）
    VERIFY_WEBHOOK_SIGNATURE: bool = True
    # 单条消息允许的被动回复条数上限。
    # 官方现行规则（2026-11）：单聊 4 次 / 群聊 5 次（机器人为群主或管理员时 50 次），
    # 有效期：单聊与群聊 60 分钟，频道 5 分钟。管理员场景请把这里调到 50。
    PASSIVE_REPLY_LIMIT: int = 5
    PASSIVE_REPLY_LIMIT_ADMIN: int = 50
    PASSIVE_REPLY_WINDOW_MINUTES: int = 60
    
    # 服务器配置
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    
    # CORS
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://112.124.39.180"]
    
    # 插件配置
    PLUGIN_DIR: str = "./plugins"
    PLUGIN_MAX_MEMORY_MB: int = 256
    PLUGIN_TIMEOUT_SECONDS: int = 30
    UPLOAD_DIR: str = "./uploads"
    
    # 支付配置（可选）
    ALIPAY_APP_ID: str = ""
    ALIPAY_PRIVATE_KEY: str = ""
    ALIPAY_PUBLIC_KEY: str = ""

    # 第三方易支付（epay V1，MD5 签名）。
    # 地址填商户后台给的那个站，例如 https://pay.xxx.com（别带 /submit.php）。
    # 这里是默认值；管理后台「系统配置」写了同名键就以后台为准。
    YIPAY_GATEWAY: str = ""
    YIPAY_PID: str = ""
    YIPAY_KEY: str = ""
    #: 默认通道：alipay / wxpay / qqpay
    YIPAY_CHANNEL: str = "alipay"
    #: 支付完成后跳回哪里，留空用 PUBLIC_BASE_URL + /api/v1/pay/yipay/return
    YIPAY_RETURN_URL: str = ""
    #: 收银台路径，绝大多数站是 /submit.php；个别站换过名，可在这里改
    YIPAY_SUBMIT_PATH: str = "/submit.php"
    #: V2（RSA）回调验签用的平台公钥（易支付后台「平台公钥」，裸 base64）
    YIPAY_PLATFORM_PUBLIC_KEY: str = ""
    #: 我方公钥，仅用于对账/排障留档
    YIPAY_CUSTOMER_PUBLIC_KEY: str = ""
    #: 我方**私钥**（商户后台 → API信息 → 生成商户RSA密钥对）。
    #: 有它才能签 V2 请求（/api/pay/create 站内下单）；没有就退回 V1 mapi.php。
    YIPAY_MERCHANT_PRIVATE_KEY: str = ""
    #: 站内下单（V2）与 API 下单（V1）的路径，个别站改过名可在此调整
    YIPAY_API_CREATE_PATH: str = "/api/pay/create"
    YIPAY_MAPI_PATH: str = "/mapi.php"
    #: 调网关的超时（秒）
    YIPAY_API_TIMEOUT: int = 15

    # SMTP（留空则找回密码走 debug 直返令牌）
    # 163 邮箱示例：smtp.163.com / 465 / SSL / 授权码（不是登录密码）
    SMTP_HOST: str = ""
    SMTP_PORT: int = 465
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_SSL: bool = True
    # 发件人显示名，留空用 APP_NAME
    SMTP_FROM_NAME: str = ""

    # ---------------------------------------------------------------- 登录安全
    # 极验 v4（行为验证）：填了 id + key 才会向前端下发拼图。
    GEE_CAPTCHA_ID: str = ""
    GEE_CAPTCHA_KEY: str = ""
    GEE_CAPTCHA_ENABLED: bool = True
    #: 极验服务端校验地址（一般不用改）
    GEE_CAPTCHA_API: str = "https://gcaptcha4.geetest.com/validate"

    # 严格模式：开启后「登录/注册/找回密码必须过验证码」「注册必须验证邮箱」
    # 「未绑定邮箱的账号不允许登录」才会真正生效。
    # 默认跟随 DEBUG 自动判定：本机调试不卡自己，生产（DEBUG=false）自动严格。
    # 需要在本地复现生产行为时，把 AUTH_STRICT=true 写进 .env.local。
    AUTH_STRICT: bool = False
    #: 注册/找回密码/绑定邮箱都要先验证邮箱验证码
    REQUIRE_EMAIL_VERIFICATION: bool = True
    #: 验证码有效期与重发间隔（秒）
    EMAIL_CODE_TTL_MINUTES: int = 10
    EMAIL_CODE_RESEND_SECONDS: int = 60
    #: 同一邮箱/IP 每小时最多发几封
    EMAIL_CODE_HOURLY_LIMIT: int = 10
    #: 验证码最多试错几次
    EMAIL_CODE_MAX_ATTEMPTS: int = 5

    #: 登录失败风控：窗口内失败达到阈值就锁一段时间
    LOGIN_MAX_FAILS: int = 5
    LOGIN_LOCK_MINUTES: int = 10

    # ---------------------------------------------------------------- 内置 AI 对话
    # 平台自己的上游模型（用户在机器人详情里开开关就能用，不需要自己的 Key）。
    # 这三项只用于 `tools/seed_ai.py` 初始化时写进 ai_models 表；之后以表里的值为准，
    # 管理员在后台改模型，不用重启服务。
    AI_UPSTREAM_BASE_URL: str = "https://ai.38yun.cn/v1"
    AI_UPSTREAM_API_KEY: str = ""
    AI_UPSTREAM_MODEL: str = "deepseek-flash"
    #: 输出加权系数：cost = tokens_in + tokens_out × weight
    AI_OUTPUT_WEIGHT: int = 3
    #: 单次上游超时（秒）。deepseek-flash 是推理模型，实测一次客服问答 8 秒左右；
    #: 留足余量，但别超过 QQ 侧对被动回复的耐心
    AI_TIMEOUT_SECONDS: int = 60
    #: 归还额度：上游失败时是否把预扣的额度退回去（默认开）
    AI_REFUND_ON_FAIL: bool = True
    #: 多轮上下文的总字符预算与单条上限。轮数（context_turns）只能限制「几轮」，
    #: 不能阻止一条很长回答把输入 token 撑到一万多；按字符预算裁剪后只保留最近的
    #: 完整问答对，长回答从尾部截断，既省 token 也降低长上下文带来的跑偏。
    AI_HISTORY_CHAR_BUDGET: int = 2000
    AI_HISTORY_MESSAGE_CHARS: int = 600
    #: 知识库问答结果缓存：同一机器人/模型/知识库状态下，完全相同的独立问题
    #: 在 TTL 内复用上一次成功答案，不再调用上游模型（零 token、毫秒级返回）。
    #: 只缓存「无历史上下文」的首问答案，带上下文依赖的回答不会污染其他会话；
    #: 机器人配置、文件启停/内容、索引、FAQ 变化会自动改变缓存键失效。
    AI_ANSWER_CACHE_TTL_SECONDS: int = 600
    AI_ANSWER_CACHE_MAX_ENTRIES: int = 512
    # ---- TokenDance 统一接入（替代 QBot AI 额度购买）----
    # 产品通过 OAuth 式 PKCE 授权代用户持有 TokenDance API Key，密钥只在服务端加密存储。
    TOKENDANCE_GATEWAY_BASE_URL: str = "https://tokendance.space/gateway/v1"
    TOKENDANCE_AUTH_URL: str = "https://tokendance.space/auth"
    TOKENDANCE_EXCHANGE_URL: str = "https://tokendance.space/portal/api/v1/auth/keys"
    #: TokenDance 充值会话 API（余额不足唤起充值并轮询到账）
    TOKENDANCE_PAYMENT_BASE_URL: str = "https://tokendance.space/portal/api/v1"
    TOKENDANCE_APP_URL: str = "https://qqbot.sparkmaker.online/"
    TOKENDANCE_APP_NAME: str = "QBOT"
    TOKENDANCE_APPLICATION_ID: str = "01MA6XV8AX8Z2AAK4AVARVVCFR"
    #: 空则用 PUBLIC_BASE_URL + /api/v1/ai/tokendance/callback；线上必须 HTTPS
    TOKENDANCE_CALLBACK_URL: str = ""
    TOKENDANCE_DEFAULT_MODEL: str = "deepseek-v4.1-flash"
    TOKENDANCE_TIMEOUT_SECONDS: int = 60
    TOKENDANCE_OAUTH_STATE_TTL_SECONDS: int = 600
    #: 可选：应用成员账号的 TokenDance Key，用于查询实时分润价目；
    #: 留空时价目接口使用当前已连接用户的 Key（需该账号有成员权限）
    TOKENDANCE_MEMBER_API_KEY: str = ""
    #: QBot 旧 AI 额度包购买已由 TokenDance 替代；保留历史余额/流水只读，不再售卖或扣减
    AI_CREDIT_PURCHASE_ENABLED: bool = False

    # ---- 知识库检索规模化阈值 ----
    # 现在向量存 JSON、检索时在进程内算余弦；几千个分块的耗时是毫秒级。
    # 不提前引入 pgvector 的扩展/镜像/运维复杂度，但必须有一条明确的迁移线：
    #   单台机器人「启用文件」的分块数 ≥ 20,000 → 预警并开始准备
    #   单台机器人「启用文件」的分块数 ≥ 30,000 → 必须迁移 pgvector
    # 只按启用的文件计：停用文件不参与检索，不该把迁移时间提前。
    # 真正迁移的步骤、DDL 与回滚见 docs/KNOWLEDGE-RAG.md。
    KB_PGVECTOR_WARN_CHUNKS: int = 20_000
    KB_PGVECTOR_MIGRATE_CHUNKS: int = 30_000

    # 前端站点地址，用于拼重置链接；留空则退回 PUBLIC_BASE_URL
    FRONTEND_BASE_URL: str = ""

    @property
    def strict_auth(self) -> bool:
        """是否按生产标准校验（验证码 + 邮箱绑定）。

        生产 DEBUG=false，自动严格；本机 DEBUG=true 时默认放行，
        避免每次调试都要过极验、收邮件。
        """
        return bool(self.AUTH_STRICT) or not self.DEBUG

    @property
    def captcha_enabled(self) -> bool:
        """配了 id/key 且开关打开才算启用。"""
        return bool(
            self.GEE_CAPTCHA_ENABLED
            and (self.GEE_CAPTCHA_ID or "").strip()
            and (self.GEE_CAPTCHA_KEY or "").strip()
        )
    
    model_config = SettingsConfigDict(
        # .env 放主配置（PostgreSQL）；.env.local 只用来覆盖本机差异
        # （DEBUG、PUBLIC_BASE_URL 之类），不要再在这里换数据库类型。
        env_file=(".env", ".env.local"),
        case_sensitive=True,
        extra="ignore"  # 忽略额外字段
    )

    @field_validator("DATABASE_URL")
    @classmethod
    def _require_postgres(cls, value: str) -> str:
        """只允许 PostgreSQL。

        以前为了「本机没装 PG 也能跑」留过 SQLite 分支，结果是：
        压测数字失真、外键要靠 PRAGMA 手动开、并发写直接串行。
        现在直接在启动时拒绝，宁可不启动也不要带着错误假设跑。
        """
        url = (value or "").strip()
        if not url.startswith(("postgresql+asyncpg://", "postgresql://")):
            raise ValueError(
                "DATABASE_URL 必须是 PostgreSQL，例如 "
                "postgresql+asyncpg://ypt:ypt@127.0.0.1:5432/ypt"
                f"（当前值：{url or '空'}）"
            )
        if url.startswith("postgresql://"):
            # 同步驱动在 async 引擎里用不了，顺手纠正常见笔误
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url


settings = Settings()
