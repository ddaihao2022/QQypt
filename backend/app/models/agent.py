from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean, Text, ForeignKey, BigInteger
from sqlalchemy.orm import relationship
from datetime import datetime
from app.db.base import Base
import secrets


class AgentLevel(Base):
    """代理等级"""
    __tablename__ = "agent_levels"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False, unique=True)
    discount = Column(Float, nullable=False)  # 折扣率（0-1）
    price = Column(Float, nullable=False)  # 升级价格
    commission_rate = Column(Float, default=0.0)  # 分成比例
    priority = Column(Integer, default=0)  # 优先级
    enabled = Column(Boolean, default=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)


class AgentCard(Base):
    """代理卡密"""
    __tablename__ = "agent_cards"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    agent_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # 所属代理
    
    balance = Column(Float, nullable=False)  # 卡密面额（套餐卡 / AI 卡填 0）
    type = Column(String(20), default="balance")  # balance/quota/plan/ai

    #: type=plan 时用：兑换后直接开通/续期这个套餐
    plan_id = Column(Integer, ForeignKey("plans.id", ondelete="SET NULL"), nullable=True)
    #: 套餐卡的有效期单位：month / year
    period = Column(String(8), default="month")

    #: type=ai 时用：兑换后直接加多少 AI 额度（折合 token）
    tokens = Column(BigInteger, default=0, nullable=False)
    
    used = Column(Boolean, default=False)
    used_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    used_at = Column(DateTime, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    expire_at = Column(DateTime, nullable=True)

    @staticmethod
    def generate_code() -> str:
        """生成卡密"""
        return secrets.token_urlsafe(16).upper()


class AgentBalanceLog(Base):
    """代理余额变动日志"""
    __tablename__ = "agent_balance_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    amount = Column(Float, nullable=False)  # 变动金额
    balance_before = Column(Float, nullable=False)
    balance_after = Column(Float, nullable=False)
    
    type = Column(String(20), nullable=False)  # recharge/consume/commission/withdraw
    description = Column(String(500))
    
    created_at = Column(DateTime, default=datetime.utcnow)
