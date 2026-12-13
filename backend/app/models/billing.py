"""资金体系底座：订单、流水、配额包。

设计要点：
- **余额唯一真相是 ``users.balance``**，``ledger`` 只记不可变的变动流水，
  ``balance_after`` 用来对账，不作为余额来源。
- 订单从创建到履约是一个状态机：``pending → paid → fulfilled``，
  另有 ``cancelled`` / ``refunded``。只有 ``fulfilled`` 才真正交付商品。
- 支付渠道是可插拔的（见 ``core/payments.py``），默认只有一个「人工确认」实现。
"""
from __future__ import annotations

import enum
import secrets
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)

from app.db.base import Base


class OrderStatus(str, enum.Enum):
    PENDING = "pending"        # 已创建待支付
    PAID = "paid"              # 已支付，待交付
    FULFILLED = "fulfilled"    # 已交付（权益已到账）
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class OrderKind(str, enum.Enum):
    RECHARGE = "recharge"              # 充值
    PLUGIN = "plugin"                  # 购买插件
    QUOTA_PACKAGE = "quota_package"    # 配额包
    TRIAL = "trial"                    # 试用机器人
    AGENT_UPGRADE = "agent_upgrade"    # 代理升级
    PLAN = "plan"                      # 套餐（包月/包年）
    AI_PACK = "ai_pack"                # AI 额度包（内置 AI 对话的预付 token）


class LedgerKind(str, enum.Enum):
    RECHARGE = "recharge"
    CONSUME = "consume"
    COMMISSION = "commission"   # 分成收入
    REFUND = "refund"
    ADJUST = "adjust"           # 管理员调账


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_user_created", "user_id", "created_at"),
        # 运营每天要做的事：筛「待确认」订单，按时间倒序
        Index("ix_orders_status_created", "status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    order_no = Column(String(32), unique=True, nullable=False, index=True)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(24), nullable=False)
    target_id = Column(Integer, nullable=True)   # 插件 id / 配额包 id / 等级 id
    target_snapshot = Column(Text, nullable=True)  # 下单时的商品快照（JSON）

    title = Column(String(200), nullable=False)
    amount = Column(Float, nullable=False, default=0.0)          # 原价
    discount = Column(Float, nullable=False, default=1.0)       # 折扣率（1 = 不打折）
    final_amount = Column(Float, nullable=False, default=0.0)   # 实付

    status = Column(String(16), default=OrderStatus.PENDING.value, index=True)
    provider = Column(String(24), default="manual")
    provider_order_id = Column(String(120), nullable=True)
    note = Column(String(300), nullable=True)

    # 站内支付（扫码/直跳）需要记住「用哪个通道、给前端什么支付信息」，
    # 这样刷新页面还能把二维码重新拉出来，不用重新下单。
    channel = Column(String(16), nullable=True)      # alipay / wxpay / qqpay
    pay_mode = Column(String(16), nullable=True)     # qrcode / jump
    pay_info = Column(Text, nullable=True)           # 二维码内容或跳转链接
    trade_no = Column(String(120), nullable=True)    # 网关侧订单号

    paid_at = Column(DateTime, nullable=True)
    fulfilled_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @staticmethod
    def generate_no() -> str:
        stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        return f"{stamp}{secrets.token_hex(3).upper()}"


class Ledger(Base):
    """资金流水（只追加，不修改）。"""

    __tablename__ = "ledger"
    __table_args__ = (
        Index("ix_ledger_user_created", "user_id", "created_at"),
        # 对账：按订单号找到它产生的所有资金变动
        Index("ix_ledger_order", "order_id"),
        Index("ix_ledger_created_brin", "created_at", postgresql_using="brin"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True)

    kind = Column(String(24), nullable=False)
    amount = Column(Float, nullable=False)          # 正数入账，负数出账
    balance_after = Column(Float, nullable=False)   # 对账用
    description = Column(String(300), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class QuotaPackage(Base):
    """可售卖的配额包：加给机器人多少条消息额度、多少天。"""

    __tablename__ = "quota_packages"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(80), nullable=False)
    messages = Column(Integer, nullable=False, default=10000)
    price = Column(Float, nullable=False, default=0.0)
    days = Column(Integer, nullable=False, default=30)
    description = Column(String(300), nullable=True)
    enabled = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)
