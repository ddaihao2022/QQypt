"""运营增强相关模型：欢迎语、消息尾巴、发送日志、全局敏感词。

这四张表都是为了补上「用户第一次上手就会撞上」的能力：
- 机器人被拉进群要能自动打招呼（WelcomeMessage）
- 每条回复要能统一追加签名（MessageTail）
- 「这条消息到底发出去没」要能查（SendLog）
- 平台级违规词兜底（GlobalFilter）
"""
from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)

from app.db.base import Base


class WelcomeMessage(Base):
    """机器人入群 / 好友添加时自动发的话。"""

    __tablename__ = "welcome_messages"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(80), nullable=True)
    enabled = Column(Boolean, default=True)

    # 由哪个事件触发，JSON 数组。默认机器人入群
    trigger_events = Column(Text, default='["GROUP_ADD_ROBOT"]')

    # text / markdown / card
    kind = Column(String(16), default="text")
    content = Column(Text, nullable=False)
    # markdown 的按钮、card 的图片等附加参数（JSON）
    extra_json = Column(Text, default="{}")

    # 适用场景：group / c2c，逗号分隔，空表示全部
    scenes = Column(String(60), nullable=True)
    # 延迟多少秒再发（给群成员一点反应时间）
    delay_seconds = Column(Integer, default=0)
    # 只对特定群生效（group_openid 列表，JSON 数组），空表示全部
    group_whitelist = Column(Text, nullable=True)

    trigger_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MessageTail(Base):
    """每条回复自动追加（或前置）的固定文案。"""

    __tablename__ = "message_tails"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True)

    enabled = Column(Boolean, default=True)
    content = Column(Text, nullable=False)
    # append 追加到末尾 / prepend 放到开头
    position = Column(String(8), default="append")
    # 只对某些消息类型生效：text,markdown 之类；空表示全部可拼接的类型
    kinds = Column(String(60), nullable=True)
    # 换行分隔符，方便 markdown 场景
    separator = Column(String(16), default="\n\n")

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SendLog(Base):
    """发送日志：每次往 QQ 发消息都记一条。

    bot_events 记录的是「收到并处理了什么」，这张表记录的是「发出去什么、成没成」，
    排查「用户说没收到」时看这张表。
    """

    __tablename__ = "send_logs"
    __table_args__ = (
        # 用户侧按机器人 + 时间翻页
        Index("ix_send_logs_bot_created", "bot_id", "created_at"),
        # 后台「发送日志」页按时间倒序翻页，需要能直接 serve ORDER BY 的 btree
        Index("ix_send_logs_created", "created_at"),
        # 清理/归档按时间范围扫，BRIN 比 btree 便宜两个数量级
        Index("ix_send_logs_created_brin", "created_at", postgresql_using="brin"),
    )

    # 主键自带索引，不再重复建
    id = Column(Integer, primary_key=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    event_id = Column(String(256), nullable=True, index=True)
    scene = Column(String(16), nullable=False)          # group / c2c / channel
    target = Column(String(256), nullable=True)         # group_openid / user_openid / channel_id

    kind = Column(String(16), nullable=False)           # text / markdown / card / ark / media
    msg_type = Column(Integer, default=0)               # 对应官方 msg_type
    content = Column(Text, nullable=True)               # 发送内容摘要（截断）

    passive = Column(Boolean, default=True)             # 被动回复还是主动推送
    msg_seq = Column(Integer, nullable=True)

    status = Column(String(16), default="success")      # success / failed
    error_code = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    qq_msg_id = Column(String(256), nullable=True)      # 发送成功时 QQ 返回的消息 ID
    latency_ms = Column(Integer, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class GlobalFilterAction(str, enum.Enum):
    BLOCK = "block"
    REPLACE = "replace"


class GlobalFilter(Base):
    """平台级敏感词：对所有机器人生效，在机器人自己的规则之前执行。"""

    __tablename__ = "global_filters"

    id = Column(Integer, primary_key=True, index=True)
    word = Column(String(200), nullable=False, index=True)
    action = Column(String(16), default="block")        # block / replace
    replacement = Column(String(200), nullable=True)
    enabled = Column(Boolean, default=True)
    note = Column(String(200), nullable=True)

    trigger_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
