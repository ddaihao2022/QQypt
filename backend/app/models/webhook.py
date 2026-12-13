from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from app.db.base import Base


class WebhookForward(Base):
    """Webhook 转发配置"""
    __tablename__ = "webhook_forwards"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)
    
    target_url = Column(String(500), nullable=False)
    events = Column(Text)  # JSON 数组，订阅的事件类型
    enabled = Column(Boolean, default=True)
    
    # 转发统计
    success_count = Column(Integer, default=0)
    fail_count = Column(Integer, default=0)
    last_forward_at = Column(DateTime, nullable=True)
    
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    bot = relationship("Bot", back_populates="webhook_forwards")


class WebhookLog(Base):
    """Webhook 接收日志"""
    __tablename__ = "webhook_logs"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)
    
    event_type = Column(String(50), nullable=False, index=True)
    event_id = Column(String(100), index=True)
    payload = Column(Text)  # 原始 Webhook 数据（JSON）
    
    processed = Column(Boolean, default=False)
    response = Column(Text)  # 处理后的回复内容
    
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
