from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Text, Enum, BigInteger
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from app.db.base import Base


class BotStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    TRIAL = "trial"
    EXPIRED = "expired"


class Bot(Base):
    __tablename__ = "bots"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    # QQ 机器人身份信息
    bot_appid = Column(String(100), unique=True, nullable=False, index=True)
    # 密文：见 app.core.crypto，接口只回显脱敏值
    bot_secret = Column(String(512), nullable=False)
    bot_name = Column(String(100))
    bot_avatar = Column(String(500))
    remark = Column(String(100), nullable=True)

    # 回调状态：QQ 后台手填回调地址后，收到第一次 op=13 校验才算真正通了
    callback_verified = Column(Boolean, default=False)
    callback_verified_at = Column(DateTime, nullable=True)
    last_event_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)

    # 接入通道：webhook（QQ 推给我们，需公网 HTTPS 回调）
    #           websocket（平台主动连网关，内网可跑）
    # 同一个机器人在 QQ 开放平台后台只能二选一，这里跟着切。
    transport = Column(String(16), default="webhook", nullable=False)
    # WebSocket 订阅的事件位；为空时用平台默认（GUILDS | PUBLIC_GUILD_MESSAGES | GUILD_MEMBERS）
    ws_intents = Column(BigInteger, nullable=True)
    ws_status = Column(String(16), default="offline")
    ws_last_error = Column(Text, nullable=True)
    ws_connected_at = Column(DateTime, nullable=True)

    # 只把勾选的事件交给下游处理（JSON 数组字符串，空表示全部）
    subscribed_events = Column(Text, nullable=True)
    
    # IP 白名单
    ip_whitelist = Column(Text)  # JSON 数组字符串
    
    # 状态与配额
    status = Column(Enum(BotStatus), default=BotStatus.ACTIVE)
    quota = Column(Integer, default=10000)  # 消息配额
    quota_used = Column(Integer, default=0)
    #: 上面 quota 里「花钱买的」那部分（额度包 / 管理员加额）。
    #: 为什么要单独记：套餐月额度用尽时，只有买来的额度可以继续发（用户口径
    #: 「买了额度包就能继续发」），随机器人附赠的默认额度不行。
    quota_purchased = Column(BigInteger, default=0, nullable=False)
    #: 专属额度的到期时间：买额度包时按「订阅到期日」写，续费会顺延；
    #: 为空表示不过期（老数据 / 手工调整）。过期后额度保留但不再参与扣费。
    quota_expires_at = Column(DateTime, nullable=True)
    
    # 试用机器人
    is_trial = Column(Boolean, default=False)
    trial_expire_at = Column(DateTime, nullable=True)
    
    # 统计
    message_received = Column(BigInteger, default=0)
    message_sent = Column(BigInteger, default=0)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    owner = relationship("User", back_populates="bots")
    keyword_replies = relationship("KeywordReply", back_populates="bot", cascade="all, delete-orphan")
    keyword_filters = relationship("KeywordFilter", back_populates="bot", cascade="all, delete-orphan")
    plugin_installs = relationship("PluginInstall", back_populates="bot", cascade="all, delete-orphan")
    webhook_forwards = relationship("WebhookForward", back_populates="bot", cascade="all, delete-orphan")
