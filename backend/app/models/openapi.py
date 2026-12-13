from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Text, Boolean, Index
from sqlalchemy.orm import relationship
from datetime import datetime
from app.db.base import Base
import secrets


class OpenApiKey(Base):
    """OpenAPI 密钥"""
    __tablename__ = "openapi_keys"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    # key 列存的是明文密钥的 sha256 摘要，明文只在创建时返回一次
    key = Column(String(64), unique=True, nullable=False, index=True)
    # 展示用前缀，例如 sk-a1b2c3d4，方便用户认出是哪一把
    key_prefix = Column(String(32), nullable=True)
    name = Column(String(100), nullable=False)
    scopes = Column(Text)  # JSON 数组，权限范围
    is_active = Column(Boolean, default=True)
    # 审核状态：pending 待审 / approved 可用 / rejected 已拒
    # 默认 approved，只有平台开了「密钥需审核」才会新建为 pending
    review_status = Column(String(16), default="approved")
    review_note = Column(String(200), nullable=True)
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)
    call_count = Column(Integer, default=0)

    # 关系
    owner = relationship("User", back_populates="openapi_keys")

    @staticmethod
    def generate_key() -> str:
        """生成 API Key"""
        return f"sk-{secrets.token_urlsafe(48)}"


class OpenApiLog(Base):
    """OpenAPI 调用日志。

    索引取舍：endpoint 是长字符串且取值集中（就那么几个接口），
    给它建 btree 只增加写入成本；按用户 + 时间查才是真实路径。
    """

    __tablename__ = "openapi_logs"
    __table_args__ = (
        Index("ix_openapi_logs_user_created", "user_id", "created_at"),
        Index("ix_openapi_logs_created_brin", "created_at", postgresql_using="brin"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # 删密钥时调用日志保留（审计价值），只把外键置空
    api_key_id = Column(
        Integer, ForeignKey("openapi_keys.id", ondelete="SET NULL"), nullable=True
    )

    endpoint = Column(String(200), nullable=False)
    method = Column(String(10), nullable=False)
    payload = Column(Text)  # 请求参数（JSON）
    response = Column(Text)  # 响应内容（JSON）
    status_code = Column(Integer)

    ip_address = Column(String(50))
    user_agent = Column(String(500))

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    # 关系
    user = relationship("User", back_populates="openapi_logs")
