"""数据库模型模块。

集中导出，保证 ``Base.metadata`` 能发现全部表（建表与迁移都靠它）。
"""
from app.models.user import User, UserRole
from app.models.email_code import EmailCode
from app.models.password_reset import PasswordReset
from app.models.api_rule import CustomApiRule
from app.models.bot import Bot, BotStatus
from app.models.keyword import KeywordReply, KeywordFilter, MatchType, FilterAction
from app.models.plugin import (
    Plugin,
    PluginFeedback,
    PluginInstall,
    PluginProxy,
    PluginRating,
    PluginReview,
    PluginStatus,
)
from app.models.openapi import OpenApiKey, OpenApiLog
from app.models.agent import AgentBalanceLog, AgentCard, AgentCommission, AgentLevel
from app.models.webhook import WebhookForward, WebhookLog
from app.models.admin import Announcement, SystemConfig, UpdateLog
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AICreditPack,
    AIAnswerFeedback,
    AIHandoffConfig,
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIKnowledgeGap,
    AIModel,
    AIUsageLog,
    BotAIConfig,
    TokenDanceAuthorization,
    TokenDanceOAuthState,
)
from app.models.audit import BotProfileHistory, LoginLog
from app.models.billing import (
    AccountQuota,
    Ledger,
    Order,
    OrderKind,
    OrderStatus,
    QuotaPackage,
    QuotaPackageScope,
)
from app.models.event import BotEvent, EventSource, EventStatus, MessageQuotaUsage
from app.models.chat import ConversationRead
from app.models.function import UserFunction
from app.models.plan import Plan, Subscription, UsageMonth
from app.models.ops import GlobalFilter, MessageTail, SendLog, WelcomeMessage
from app.models.preset import MessagePreset
from app.models.rbac import AdminPermission
from app.models.schedule import ScheduledMessage

__all__ = [
    "User",
    "UserRole",
    "EmailCode",
    "PasswordReset",
    "CustomApiRule",
    "Bot",
    "BotStatus",
    "KeywordReply",
    "KeywordFilter",
    "MatchType",
    "FilterAction",
    "Plugin",
    "PluginInstall",
    "PluginReview",
    "PluginRating",
    "PluginProxy",
    "PluginFeedback",
    "PluginStatus",
    "OpenApiKey",
    "OpenApiLog",
    "AgentLevel",
    "AgentCard",
    "AgentBalanceLog",
    "AgentCommission",
    "WebhookForward",
    "WebhookLog",
    "Announcement",
    "UpdateLog",
    "SystemConfig",
    "BotEvent",
    "ConversationRead",
    "EventStatus",
    "EventSource",
    "MessageQuotaUsage",
    "UserFunction",
    "WelcomeMessage",
    "MessageTail",
    "SendLog",
    "GlobalFilter",
    "MessagePreset",
    "ScheduledMessage",
    "AdminPermission",
    "LoginLog",
    "BotProfileHistory",
    "Order",
    "OrderStatus",
    "OrderKind",
    "Ledger",
    "QuotaPackage",
    "QuotaPackageScope",
    "AccountQuota",
    # AI 对话
    "AIModel",
    "AIHandoffConfig",
    "AICreditPack",
    "AICreditAccount",
    "AICreditLog",
    "AIUsageLog",
    "BotAIConfig",
    "AIKnowledgeFile",
    "AIKnowledgeChunk",
    "AIKnowledgeFAQ",
    "AIKnowledgeGap",
    "AIAnswerFeedback",
    "TokenDanceAuthorization",
    "TokenDanceOAuthState",
]
