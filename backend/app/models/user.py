from sqlalchemy import Column, Integer, String, Float, Enum, DateTime, Boolean
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from app.db.base import Base


class UserRole(str, enum.Enum):
    USER = "user"
    AGENT = "agent"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True)
    # 邮箱是否验证过：注册必须走验证码，未验证的账号不允许登录（严格模式）
    email_verified = Column(Boolean, default=False, nullable=False)
    email_verified_at = Column(DateTime, nullable=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), default=UserRole.USER, nullable=False)
    balance = Column(Float, default=0.0)  # 余额
    is_active = Column(Boolean, default=True)
    agent_id = Column(Integer, nullable=True)  # 代理ID（上级代理）
    agent_level_id = Column(Integer, nullable=True)  # 代理等级
    #: 自己的邀请码（代理分发用）：注册时带上就绑定上级代理。懒生成，唯一。
    invite_code = Column(String(16), unique=True, nullable=True, index=True)

    # 风控：is_active 为假表示禁止登录；这三个字段记录「谁、为什么、什么时候」
    ban_reason = Column(String(200), nullable=True)
    banned_at = Column(DateTime, nullable=True)
    banned_by = Column(Integer, nullable=True)
    ban_until = Column(DateTime, nullable=True)  # 为空表示永久

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    bots = relationship("Bot", back_populates="owner", cascade="all, delete-orphan")
    openapi_keys = relationship("OpenApiKey", back_populates="owner", cascade="all, delete-orphan")
    openapi_logs = relationship("OpenApiLog", back_populates="user", cascade="all, delete-orphan")

    @property
    def is_agent(self) -> bool:
        """是不是代理（有等级或有代理角色）。给接口直接回显用，不落库。"""
        return self.role == UserRole.AGENT or self.agent_level_id is not None
