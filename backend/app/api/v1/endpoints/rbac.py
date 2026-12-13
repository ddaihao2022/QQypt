"""管理员权限分配接口（挂在 /admin/moderators 下）。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.audit import record_audit
from app.core.permissions import GROUPED, SCOPES, granted_scopes, has_scope, summary
from app.db.base import get_db
from app.models.rbac import AdminPermission
from app.models.user import User, UserRole

logger = logging.getLogger(__name__)
router = APIRouter()


class ScopeIn(BaseModel):
    scopes: list[str] = Field(default_factory=list, description="空数组表示收窄为无任何权限")


class ModeratorOut(BaseModel):
    user_id: int
    username: str
    role: str
    super_admin: bool = False
    scopes: list[str] = Field(default_factory=list)


@router.get("/scopes")
async def list_scopes(current_user: User = Depends(get_current_user)):
    """所有可选权限项，按分组给出，前端直接渲染。"""
    return {
        "scopes": SCOPES,
        "groups": [
            {"name": name, "scopes": [{"key": s, "label": SCOPES[s]} for s in items]}
            for name, items in GROUPED.items()
        ],
    }


@router.get("/my-permissions")
async def my_permissions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="不是管理员")
    return await summary(db, current_user)


@router.get("", response_model=list[ModeratorOut])
async def list_moderators(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """所有管理员及其受限情况。需要 users.read 或超管。"""
    if not await has_scope(db, current_user, "users.read"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="缺少 users.read 权限")

    rows = (
        await db.execute(select(User).where(User.role == UserRole.ADMIN).order_by(User.id.asc()))
    ).scalars().all()

    out = []
    for u in rows:
        scopes = await granted_scopes(db, u)
        out.append(
            ModeratorOut(
                user_id=u.id,
                username=u.username,
                role=u.role.value if hasattr(u.role, "value") else str(u.role),
                super_admin=scopes is None,
                scopes=sorted(scopes) if scopes is not None else list(SCOPES.keys()),
            )
        )
    return out


@router.put("/{user_id}/permissions", response_model=ModeratorOut)
async def set_permissions(
    user_id: int,
    payload: ScopeIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """设置某管理员的权限。只有超级管理员能操作。"""
    mine = await granted_scopes(db, current_user)
    if mine is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="只有超级管理员能分配权限"
        )

    unknown = [s for s in payload.scopes if s not in SCOPES]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"未知权限：{', '.join(unknown)}"
        )

    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="只能给管理员分配权限，请先把角色改成 admin"
        )
    if target.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能修改自己的权限，请让另一个超管操作",
        )

    # 覆盖式写入：先删后插。必须先 flush，否则同一批语句里
    # 「旧行还没真正删掉 + 新行想插同样的 scope」会撞 (user_id, scope) 唯一约束。
    existing = (
        await db.execute(select(AdminPermission).where(AdminPermission.user_id == target.id))
    ).scalars().all()
    for row in existing:
        await db.delete(row)
    await db.flush()

    for scope in payload.scopes:
        db.add(
            AdminPermission(user_id=target.id, scope=scope, granted_by=current_user.id)
        )
    await record_audit(
        db,
        user=current_user,
        action="moderator.set_permissions",
        target=f"user:{target.id}",
        detail={"username": target.username, "scopes": payload.scopes},
    )
    await db.commit()

    scopes = await granted_scopes(db, target)
    return ModeratorOut(
        user_id=target.id,
        username=target.username,
        role=target.role.value if hasattr(target.role, "value") else str(target.role),
        super_admin=scopes is None,
        scopes=sorted(scopes) if scopes is not None else list(SCOPES.keys()),
    )


@router.delete("/{user_id}/permissions", status_code=status.HTTP_204_NO_CONTENT)
async def reset_permissions(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """清空权限记录 → 恢复成超级管理员。只有超管能操作。"""
    mine = await granted_scopes(db, current_user)
    if mine is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="只有超级管理员能操作"
        )
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="不能对自己操作")

    rows = (
        await db.execute(select(AdminPermission).where(AdminPermission.user_id == user_id))
    ).scalars().all()
    for row in rows:
        await db.delete(row)
    await record_audit(
        db,
        user=current_user,
        action="moderator.reset_permissions",
        target=f"user:{user_id}",
        detail={"note": "清空记录，恢复为超级管理员"},
    )
    await db.commit()
