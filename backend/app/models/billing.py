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


class QuotaPackageScope(str, enum.Enum):
    BOT = "bot"          # 机器人专属：只给指定的那台机器人加额度
    ACCOUNT = "account"  # 账户共享：该账户下所有机器人共用（不与专属包重复扣费）


class QuotaPackage(Base):
    """可售卖的配额包：加多少条消息额度、多少天。

    ``scope`` 决定额度加到哪：

    - ``bot``：加给下单时指定的机器人（``bots.quota``），老口径，默认值；
    - ``account``：加到账户共享池（``account_quotas``），该账户下所有机器人通用。

    两种包不叠加计费：发送时先扣机器人专属池，不够才落账户池，一笔只扣一个池
    （见 ``services/message_quota.py``）。账户包因为更灵活，同一额度下定价略高于专属包。
    """

    __tablename__ = "quota_packages"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(80), nullable=False)
    #: bot / account
    scope = Column(String(16), default=QuotaPackageScope.BOT.value, nullable=False)
    messages = Column(Integer, nullable=False, default=10000)
    price = Column(Float, nullable=False, default=0.0)
    days = Column(Integer, nullable=False, default=30)
    description = Column(String(300), nullable=True)
    enabled = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)


class AccountQuota(Base):
    """账户共享消息额度（只由配额包 / 管理员调账增减）。

    为什么单独一张表而不是往 ``users`` 上加列：

    - ``users`` 是热表，登录/鉴权每次都要读，不该为了额度把行变宽；
    - 一条 ``UPDATE ... WHERE balance >= n RETURNING`` 就能原子扣减，和
      ``ai_credit_accounts`` 是同一套做法，并发事件下不会扣成负数。

    ``balance`` 是唯一真相，``total_granted / total_used`` 只用于对账展示
    （中间可能有管理员调账，别拿它们相减反推余额）。
    """

    __tablename__ = "account_quotas"
    __table_args__ = (UniqueConstraint("user_id", name="uq_account_quota_user"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: 剩余条数
    balance = Column(BigInteger, default=0, nullable=False)
    total_granted = Column(BigInteger, default=0, nullable=False)
    total_used = Column(BigInteger, default=0, nullable=False)
    #: 到期时间：买额度包时按「订阅到期日」写，续费会顺延。
    #: 为空表示不过期（老数据 / 手工调整）。过期后额度保留但不再参与扣费。
    expires_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
