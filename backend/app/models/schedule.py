"""定时消息模型。

一条规则 = 发给谁（``scene`` + ``target``）+ 发什么（``kind`` + ``content`` +
``extra_json``）+ 什么时候发（``interval`` / ``daily`` / ``cron`` 三选一）。

真正干活的是 ``app.services.scheduler``；这张表只负责存配置和运行痕迹
（``next_run_at`` / ``last_run_at`` / ``last_result`` / ``run_count``），
进程重启后靠 ``next_run_at`` 自己恢复，不需要外部调度器。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.db.base import Base


class ScheduledMessage(Base):
    """定时任务：按固定间隔 / 每天几点 / cron 表达式主动推一条消息。"""

    __tablename__ = "scheduled_messages"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(100), nullable=True)
    # 文本内容 / markdown 正文 / 卡片标题
    content = Column(Text, nullable=False)
    # text / markdown / card
    kind = Column(String(16), default="text")
    # 键盘、卡片等附加参数（JSON 字符串）
    extra_json = Column(Text, default="{}")

    # group / c2c
    scene = Column(String(16), default="group")
    # group_openid 或 user_openid
    target = Column(String(120), nullable=False)

    # ---------------- 调度：三选一 ----------------
    schedule_type = Column(String(16), default="interval")  # interval / daily / cron
    interval_minutes = Column(Integer, nullable=True)       # interval：每 N 分钟
    daily_time = Column(String(5), nullable=True)           # daily："09:30"
    cron_expr = Column(String(60), nullable=True)           # cron：5 段（分 时 日 月 周）

    enabled = Column(Boolean, default=True)
    next_run_at = Column(DateTime, nullable=True, index=True)
    last_run_at = Column(DateTime, nullable=True)
    # success / failed: 原因
    last_result = Column(String(200), nullable=True)
    run_count = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self) -> str:  # pragma: no cover - 只用于日志排查
        return f"<ScheduledMessage {self.id} {self.schedule_type} {self.scene}:{self.target}>"
