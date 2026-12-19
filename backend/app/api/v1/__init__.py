from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    agent_center,
    ai_chat,
    api_rules,
    auth,
    billing,
    bots,
    callback,
    developers,
    chat,
    events,
    functions,
    handoff,
    insights,
    knowledge_gaps,
    keywords,
    openapi,
    ops,
    pay_notify,
    plugin_console,
    plugins,
    presets,
    quickstart,
    rbac,
    risk,
    schedule,
    tokendance,
    webhook,
    workbench,
)

api_v1_router = APIRouter()

# 开放接口：QQ 平台回调，不经过登录鉴权（靠 Ed25519 签名自证）
api_v1_router.include_router(callback.router, prefix="/cb", tags=["QQ 回调"])

# 事件目录（静态元数据，前端订阅页用）
api_v1_router.include_router(events.router, prefix="/events", tags=["事件目录"])

# 用户侧
api_v1_router.include_router(quickstart.router, prefix="/quickstart", tags=["快捷添加"])
api_v1_router.include_router(developers.router, prefix="/developers", tags=["开发者中心"])
api_v1_router.include_router(workbench.router, prefix="/workbench", tags=["工作台"])
api_v1_router.include_router(auth.router, prefix="/auth", tags=["认证"])
api_v1_router.include_router(bots.router, prefix="/bots", tags=["机器人"])
api_v1_router.include_router(keywords.router, prefix="/keywords", tags=["快捷回复"])
api_v1_router.include_router(webhook.router, prefix="/webhook", tags=["入站转发"])
api_v1_router.include_router(ops.router, prefix="/ops", tags=["运营增强"])
api_v1_router.include_router(presets.router, prefix="/presets", tags=["消息预设"])
api_v1_router.include_router(schedule.router, prefix="/schedule", tags=["定时消息"])
api_v1_router.include_router(chat.router, prefix="/chat", tags=["会话"])
api_v1_router.include_router(plugins.router, prefix="/plugins", tags=["插件"])
api_v1_router.include_router(
    plugin_console.router, prefix="/plugin-console", tags=["插件控制台"]
)
api_v1_router.include_router(functions.router, prefix="/functions", tags=["在线函数"])
api_v1_router.include_router(api_rules.router, prefix="/api-rules", tags=["自定义 API 规则"])
api_v1_router.include_router(openapi.router, prefix="/openapi", tags=["自定义 API"])
api_v1_router.include_router(billing.router, prefix="/billing", tags=["资金"])
# 代理中心（邀请码 / 分成 / 统计）：和早期草稿 endpoints/agent.py 不是一回事
api_v1_router.include_router(agent_center.router, prefix="/agent", tags=["代理中心"])
# AI 对话：配置挂在 /bots/{id}/ai，额度挂在 /ai/*，所以这里不加统一前缀
api_v1_router.include_router(ai_chat.router, tags=["AI 对话"])
api_v1_router.include_router(handoff.router, tags=["AI 人工接管"])
api_v1_router.include_router(knowledge_gaps.router, tags=["知识盲区"])
api_v1_router.include_router(tokendance.router, tags=["TokenDance"])

# 支付渠道回调：不登录，靠签名自证（易支付异步通知 / 同步跳回）
api_v1_router.include_router(pay_notify.router, prefix="/pay", tags=["支付回调"])

# 管理后台
api_v1_router.include_router(admin.router, prefix="/admin", tags=["管理后台"])
api_v1_router.include_router(billing.admin_router, prefix="/admin/billing", tags=["资金管理"])
api_v1_router.include_router(ops.admin_router, prefix="/admin", tags=["平台敏感词"])
api_v1_router.include_router(rbac.router, prefix="/admin/moderators", tags=["管理员权限"])
api_v1_router.include_router(insights.admin_router, prefix="/admin", tags=["运营洞察"])
api_v1_router.include_router(risk.router, prefix="/admin", tags=["风控与调试"])
api_v1_router.include_router(agent_center.admin_router, prefix="/admin", tags=["代理管理"])
api_v1_router.include_router(insights.public_router, prefix="/insights", tags=["公开洞察"])
