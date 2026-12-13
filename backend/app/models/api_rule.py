"""自定义 API 规则：指令/事件/定时触发 → 发 HTTP 请求 → 按模板回复。

和对标产品（zk）的「自定义 API」同构：用户不写代码，只填一条规则，
平台负责匹配指令、拼请求、解析响应、按模板回复（可引用原消息、可撤回、可判错）。

与相邻两块的区别，避免混淆：

- ``WebhookForward``（入站转发）：把整条事件 POST 给用户自己的服务，**由用户决定回什么**；
- ``UserFunction``（在线函数）：用户写 Python；
- ``CustomApiRule``（本表）：用户**只填 URL 和模板**，平台替他把「调 API + 填模板」跑完。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.db.base import Base


class CustomApiRule(Base):
    __tablename__ = "custom_api_rules"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(
        Integer,
        ForeignKey("bots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name = Column(String(120), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    # 数值越大越优先；同优先级按 id 升序，保证结果稳定
    priority = Column(Integer, default=0, nullable=False)

    #: {"kinds":["command","event","schedule"],
    #:  "commands":[{"keyword":"查询","match_type":"exact"}],
    #:  "event_types":["GROUP_ADD_ROBOT"], "cron":"*/5 * * * *"}
    triggers = Column(Text, default='{"kinds":["command"],"commands":[]}')

    #: 参数分隔符与多结果分隔符（后者用于把列表结果拆成多条消息）
    arg_separator = Column(String(8), default="#")
    result_separator = Column(String(32), default="\n")

    scene = Column(String(16), default="all")  # all / group / c2c

    # ------------------------------------------------------------ 请求
    http_method = Column(String(8), default="GET")
    url_template = Column(Text, nullable=False, default="")
    headers_json = Column(Text, default="{}")
    body_template = Column(Text, nullable=True)
    timeout_seconds = Column(Integer, default=10)
    unicode_decode = Column(Boolean, default=True)

    # ------------------------------------------------------------ 回复
    reply_kind = Column(String(16), default="text")  # text / markdown / card
    reply_template = Column(Text, default="")
    quote_reply = Column(Boolean, default=False)

    before_enabled = Column(Boolean, default=False)
    before_template = Column(Text, nullable=True)
    after_enabled = Column(Boolean, default=False)
    after_template = Column(Text, nullable=True)

    #: 主回复发出后多少秒撤回（QQ 上限 2 分钟，0 表示不撤回）
    recall_seconds = Column(Integer, default=0)

    # ------------------------------------------------------------ 错误判断
    error_enabled = Column(Boolean, default=False)
    error_reply = Column(Text, nullable=True)

    # ------------------------------------------------------------ 其他
    owner_only = Column(Boolean, default=False)
    c2c_owner_only = Column(Boolean, default=False)

    run_count = Column(Integer, default=0)
    last_error = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
