"""套餐（包月 / 包年）与月度用量。

计费口径：**只把「发送」计入付费**。收到多少条都不影响额度，
这样用户不会因为群里聊天多就被扣费；额度按月重置（``YYYY-MM``）。

三张表：
- ``plans``         售卖中的套餐（价格、每月发送额度、机器人上限）
- ``subscriptions`` 用户的订阅记录，续费会新插一条，额度按最新一条算
- ``usage_months``  按用户按月的收发计数（``sent`` 才是计费口径）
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
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.db.base import Base


class Plan(Base):
    __tablename__ = "plans"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(32), nullable=False, unique=True, index=True)
    name = Column(String(60), nullable=False)
    tagline = Column(String(120), nullable=True)

    #: 0 表示免费套餐
    price_month = Column(Float, nullable=False, default=0.0)
    price_year = Column(Float, nullable=False, default=0.0)

    #: 每月可发送消息数（计费上限）；0 表示不限
    monthly_sent_quota = Column(BigInteger, nullable=False, default=0)
    #: 可绑定机器人数；0 表示不限
    bot_limit = Column(Integer, nullable=False, default=1)
    #: 可安装插件数；0 表示不限
    plugin_limit = Column(Integer, nullable=False, default=0)

    #: 卖点列表（JSON 数组字符串），前端直接渲染
    features_json = Column(Text, nullable=True)
    #: 是否在购买页高亮推荐
    highlight = Column(Boolean, default=False)
    enabled = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)


class Subscription(Base):
    __tablename__ = "subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("plans.id", ondelete="RESTRICT"), nullable=False)
    #: month / year
    period = Column(String(8), nullable=False, default="month")

    start_at = Column(DateTime, nullable=False)
    end_at = Column(DateTime, nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)

    #: active / expired
    status = Column(String(16), nullable=False, default="active")

    created_at = Column(DateTime, default=datetime.utcnow)


class UsageMonth(Base):
    """按用户按月的收发量。``sent`` 是计费口径，``received`` 只做展示。"""

    __tablename__ = "usage_months"
    __table_args__ = (UniqueConstraint("user_id", "month", name="uq_usage_user_month"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    #: YYYY-MM（UTC）
    month = Column(String(7), nullable=False)

    sent = Column(BigInteger, default=0)
    received = Column(BigInteger, default=0)

    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
