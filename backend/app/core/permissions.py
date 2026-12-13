"""权限范围定义与判定。

超级管理员的判定是「admin 角色 + 没有任何权限记录」，
所以老数据不用迁移，新建一条记录就自动降级成受限运营。
"""
from __future__ import annotations

from sqlalchemy import select

from app.models.rbac import AdminPermission
from app.models.user import User, UserRole

#: scope → 中文说明。前端直接拿这个渲染勾选项。
SCOPES: dict[str, str] = {
    "users.read": "查看用户列表",
    "users.write": "改用户角色 / 余额 / 启用状态 / 删除",
    "bots.read": "查看全部机器人",
    "bots.write": "启停 / 删除机器人",
    "plugins.review": "审核插件（通过 / 拒绝 / 上下架）",
    "openapi.review": "审核 API 密钥",
    "events.read": "查看全局事件",
    "config.write": "修改系统配置",
    "global_filters.write": "维护平台敏感词",
    "announcements.write": "发布 / 删除公告",
    "moderators.write": "分配管理员权限",
}

GROUPED: dict[str, list[str]] = {
    "用户": ["users.read", "users.write"],
    "机器人": ["bots.read", "bots.write"],
    "插件": ["plugins.review", "openapi.review"],
    "平台": ["events.read", "config.write", "global_filters.write", "announcements.write"],
    "管理员": ["moderators.write"],
}


async def granted_scopes(session, user: User) -> set[str] | None:
    """返回该管理员被授予的 scope 集合；``None`` 表示他是超级管理员。"""
    if user.role != UserRole.ADMIN:
        return set()

    rows = (
        await session.execute(
            select(AdminPermission.scope).where(AdminPermission.user_id == user.id)
        )
    ).scalars().all()
    if not rows:
        return None
    return set(rows)


async def has_scope(session, user: User, scope: str) -> bool:
    scopes = await granted_scopes(session, user)
    if scopes is None:
        return True
    return scope in scopes


async def summary(session, user: User) -> dict:
    """给「我的权限」接口用。"""
    scopes = await granted_scopes(session, user)
    if scopes is None:
        return {"super": True, "scopes": list(SCOPES.keys()), "labels": SCOPES}
    return {"super": False, "scopes": sorted(scopes), "labels": SCOPES}
