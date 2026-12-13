"""管理员细粒度权限。

规则（有意保持简单、不易自锁）：
- ``role=admin`` 且**没有任何权限记录** → 视为超级管理员，拥有全部权限；
- 一旦给某个管理员配了权限记录，他就只能做记录里包含的事；
- 只有超级管理员能修改别人的权限，且不允许把 ``moderators.write`` 从自己的集合里去掉。

这样历史数据里的 admin 不用迁移，插进去一个记录就自动变成「受限运营」。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.db.base import Base


class AdminPermission(Base):
    __tablename__ = "admin_permissions"
    __table_args__ = (UniqueConstraint("user_id", "scope", name="uq_admin_scope"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    scope = Column(String(48), nullable=False)
    granted_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
