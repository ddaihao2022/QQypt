"""工作台（大屏）返回结构。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class WorkbenchCounts(BaseModel):
    bots: int = 0
    #: 真正在线的机器人：WS 已连上，或 Webhook 已经收到过 QQ 的回调校验
    online_bots: int = 0
    keywords: int = 0
    api_rules: int = 0
    plugins: int = 0

    today_received: int = 0
    today_sent: int = 0
    today_messages: int = 0
    week_messages: int = 0

    quota: int = 0
    quota_used: int = 0
    #: 账户共享额度池（所有机器人通用，专属池不够时才落这里）
    account_quota: int = 0
    account_quota_used: int = 0
    #: 今天处理失败的事件数（响应异常、发送失败等）
    failed_today: int = 0
    #: 配额已过预警线 / 已用尽的机器人数
    quota_alerts: int = 0


class WorkbenchDay(BaseModel):
    day: str
    received: int = 0
    sent: int = 0


class WorkbenchBot(BaseModel):
    id: int
    name: str = ""
    appid: str = ""
    transport: str = "webhook"
    online: bool = False
    status: str = ""
    today_received: int = 0
    today_sent: int = 0
    quota: int = 0
    quota_used: int = 0
    last_event_at: datetime | None = None


class WorkbenchOut(BaseModel):
    username: str = ""
    role: str = "user"
    email_verified: bool = False
    counts: WorkbenchCounts = Field(default_factory=WorkbenchCounts)
    series: list[WorkbenchDay] = Field(default_factory=list)
    bots: list[WorkbenchBot] = Field(default_factory=list)
    #: 页面上那句「今天有没有在跑」的结论，后端算好，前端别自己猜
    hint: str = ""
