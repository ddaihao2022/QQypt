"""机器人事件流水。

QQ 推送来的每一条事件都先落这张表，再去异步处理：
- 既能做去重（平台重试推送时不会重复回复），
- 也是用户侧「消息记录」和排查问题的唯一真相来源。
"""
from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.db.base import Base


class EventStatus(str, enum.Enum):
    RECEIVED = "received"      # 已入库，等待处理
    PROCESSED = "processed"    # 已处理完成
    SKIPPED = "skipped"        # 无命中，不回复
    BLOCKED = "blocked"        # 被关键词过滤拦下
    FAILED = "failed"          # 处理异常


class EventSource(str, enum.Enum):
    """命中的是哪一层，方便用户看清「为什么回这句」。"""

    QUICK_REPLY = "quick_reply"
    PLUGIN = "plugin"
    INBOUND_API = "inbound_api"
    ONLINE_FUNCTION = "online_function"
    CUSTOM_API = "custom_api"
    WELCOME = "welcome"
    SCHEDULED = "scheduled"
    AI_CHAT = "ai_chat"
    NONE = "none"


class BotEvent(Base):
    __tablename__ = "bot_events"
    __table_args__ = (
        UniqueConstraint("bot_id", "event_id", name="uq_bot_event"),
        # 会话页 / 消息记录都按 bot + 时间倒序取，这是读的主路径
        Index("ix_bot_events_bot_created", "bot_id", "created_at"),
        # 事件表是典型 append-only 时间序列：BRIN 只占几十 KB，
        # 对「按时间范围统计/归档/清理」足够，比给大表建 btree 便宜得多
        Index(
            "ix_bot_events_created_brin",
            "created_at",
            postgresql_using="brin",
        ),
        # 注意：**不要**给 event_type 建索引。48 种取值、每种占比都不小，
        # 优化器基本不会走它，却要为每条写入维护一次 btree —— 纯亏。
    )

    # 主键本身就是索引，不再加 index=True（那会多建一条重复 btree）
    id = Column(Integer, primary_key=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    event_id = Column(String(256), nullable=False)
    event_type = Column(String(64), nullable=False)
    scene = Column(String(16), nullable=False, default="group")  # group / c2c / channel

    # 被动回复要「引用最近一条用户消息」，按 msg_id 反查，保留索引
    msg_id = Column(String(256), nullable=True, index=True)
    group_openid = Column(String(256), nullable=True)
    user_openid = Column(String(256), nullable=True)
    channel_id = Column(String(256), nullable=True)

    author_name = Column(String(256), nullable=True)
    content = Column(Text, nullable=True)
    raw = Column(Text, nullable=True)

    status = Column(String(16), nullable=False, default=EventStatus.RECEIVED.value)
    source = Column(String(24), nullable=True)
    reply_summary = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    latency_ms = Column(Integer, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    processed_at = Column(DateTime, nullable=True)


class MessageQuotaUsage(Base):
    """按机器人按天累计的收发量，用于配额与看板。"""

    __tablename__ = "message_quota_usage"
    __table_args__ = (UniqueConstraint("bot_id", "day", name="uq_quota_bot_day"),)

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)
    day = Column(String(10), nullable=False)  # YYYY-MM-DD（UTC）

    received = Column(BigInteger, default=0)
    sent = Column(BigInteger, default=0)
