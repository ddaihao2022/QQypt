from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Text, Enum
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from app.db.base import Base


class MatchType(str, enum.Enum):
    EXACT = "exact"      # 完全相等
    FUZZY = "fuzzy"      # 包含
    PREFIX = "prefix"    # 前缀
    SUFFIX = "suffix"    # 后缀
    REGEX = "regex"      # 正则
    AT_ONLY = "at_only"  # 只要 @ 了机器人就回（群聊场景）


class FilterAction(str, enum.Enum):
    BLOCK = "block"        # 屏蔽整条消息
    REPLACE = "replace"    # 替换敏感词后继续


class ReplyKind(str, enum.Enum):
    TEXT = "text"          # msg_type=0
    MARKDOWN = "markdown"  # msg_type=2
    ARK = "ark"            # msg_type=3（频道场景）
    CARD = "card"          # msg_type=8 图文卡片


class KeywordReply(Base):
    """快捷回复：关键词 → 回复内容。"""

    __tablename__ = "keyword_replies"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    keyword = Column(String(500), nullable=False, index=True)
    reply = Column(Text, nullable=False)

    match_type = Column(Enum(MatchType), default=MatchType.EXACT)
    reply_kind = Column(Enum(ReplyKind), default=ReplyKind.TEXT)
    # markdown 的按钮 / ark 的模板参数都塞这里，避免为每种富文本加列
    extra_json = Column(Text, default="{}")

    priority = Column(Integer, default=0, index=True)
    enabled = Column(Boolean, default=True)
    # 仅对指定场景生效：空表示全部（group / c2c / channel 的逗号串）
    scenes = Column(String(60), nullable=True)
    note = Column(String(200), nullable=True)

    trigger_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    bot = relationship("Bot", back_populates="keyword_replies")


class KeywordFilter(Base):
    """敏感词过滤。"""

    __tablename__ = "keyword_filters"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    word = Column(String(200), nullable=False, index=True)
    action = Column(Enum(FilterAction), default=FilterAction.BLOCK)
    replacement = Column(String(200), nullable=True)
    enabled = Column(Boolean, default=True)

    trigger_count = Column(Integer, default=0)
    last_hit_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    bot = relationship("Bot", back_populates="keyword_filters")
