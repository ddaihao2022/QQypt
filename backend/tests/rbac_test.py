"""管理员细粒度权限（RBAC）测试。

核心规则：admin 角色 + 无权限记录 = 超级管理员；一旦有记录就只能做记录里的事。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/rbac_test.py
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra[:300]}")


async def promote(username: str, admin: bool = True) -> int | None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.user import User, UserRole

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if row is None:
            return None
        row.role = UserRole.ADMIN if admin else UserRole.USER
        await session.commit()
        return row.id


async def clear_permissions(user_id: int) -> None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.rbac import AdminPermission

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(AdminPermission).where(AdminPermission.user_id == user_id)
            )
        ).scalars().all()
        for row in rows:
            await session.delete(row)
        await session.commit()


def login(client: httpx.Client, username: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    return {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("0) 准备两个管理员")
    su_name = f"su_{uuid.uuid4().hex[:8]}"
    op_name = f"op_{uuid.uuid4().hex[:8]}"

    client.post("/api/v1/auth/register", json={"username": su_name, "password": PASSWORD})
    su_id = run_db(promote(su_name))
    su = login(client, su_name)
    check("超级管理员就绪", bool(su_id))

    client.post("/api/v1/auth/register", json={"username": op_name, "password": PASSWORD})
    op_id = run_db(promote(op_name))
    op = login(client, op_name)
    check("运营管理员就绪", bool(op_id))

    print("1) 权限清单与我的权限")
    r = client.get("/api/v1/admin/moderators/scopes", headers=su)
    body = r.json() if r.status_code == 200 else {}
    check("scope 清单 200", r.status_code == 200, r.text[:200])
    check("清单含分组", bool(body.get("groups")), str(list(body))[:100])
    all_keys = set((body.get("scopes") or {}).keys())
    check("scope 数 >= 9", len(all_keys) >= 9, str(len(all_keys)))

    r = client.get("/api/v1/admin/moderators/my-permissions", headers=su)
    check("超管 my-permissions 标记 super", r.status_code == 200 and r.json().get("super") is True,
          r.text[:200])

    print("2) 管理员列表")
    r = client.get("/api/v1/admin/moderators", headers=su)
    rows = r.json() if r.status_code == 200 else []
    check("列表 200", r.status_code == 200, r.text[:200])
    me = next((x for x in rows if x["user_id"] == su_id), None)
    check("自己是超管", me is not None and me["super_admin"] is True, str(me))

    print("3) 把运营收窄为「只能看用户」")
    r = client.put(
        f"/api/v1/admin/moderators/{op_id}/permissions",
        json={"scopes": ["users.read"]},
        headers=su,
    )
    check("设置权限成功", r.status_code == 200, r.text[:200])
    check("返回受限状态", r.status_code == 200 and r.json()["super_admin"] is False, r.text[:200])

    r = client.get("/api/v1/admin/moderators/my-permissions", headers=op)
    check("运营自己看是受限", r.status_code == 200 and r.json()["super"] is False, r.text[:200])
    check("只拿到 users.read", r.json().get("scopes") == ["users.read"], str(r.json().get("scopes")))

    print("4) 受限后的实际约束")
    r = client.get("/api/v1/admin/users", headers=op)
    check("能读用户列表", r.status_code == 200, r.text[:200])

    # 找一个别人的用户来改
    other = f"tgt_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.get("/api/v1/admin/users", headers=op, params={"q": other})
    target_id = ((r.json().get("items") or [{}])[0]).get("id") if r.status_code == 200 else None

    if target_id:
        r = client.patch(
            f"/api/v1/admin/users/{target_id}", json={"is_active": False}, headers=op
        )
        check("改用户被拒（缺 users.write）", r.status_code == 403, r.text[:200])
        check("提示里说明了缺什么", "users.write" in r.text, r.text[:200])

    r = client.patch("/api/v1/admin/config", json={"site_name": "x"}, headers=op)
    check("改配置被拒（缺 config.write）", r.status_code == 403, r.text[:200])

    r = client.get("/api/v1/admin/plugins", headers=op, params={"limit": 1})
    plugin_id = ((r.json().get("items") or [{}])[0]).get("id") if r.status_code == 200 else None
    if plugin_id:
        r = client.post(f"/api/v1/admin/plugins/{plugin_id}/approve", headers=op)
        check("审插件被拒（缺 plugins.review）", r.status_code == 403, r.text[:200])

    r = client.post(
        "/api/v1/admin/global-filters",
        json={"word": "x", "action": "block"},
        headers=op,
    )
    check("改平台敏感词被拒", r.status_code == 403, r.text[:200])

    print("5) 受限管理员不能再分配权限")
    r = client.put(
        f"/api/v1/admin/moderators/{su_id}/permissions",
        json={"scopes": []},
        headers=op,
    )
    check("受限管理员分配权限被拒（403）", r.status_code == 403, r.text[:200])

    print("6) 超管不能改自己的权限")
    r = client.put(
        f"/api/v1/admin/moderators/{su_id}/permissions",
        json={"scopes": ["users.read"]},
        headers=su,
    )
    check("改自己权限被拒（400）", r.status_code == 400, r.text[:200])

    print("7) 放开权限后恢复")
    r = client.put(
        f"/api/v1/admin/moderators/{op_id}/permissions",
        json={"scopes": ["users.read", "users.write", "config.write"]},
        headers=su,
    )
    check("改为更宽的权限", r.status_code == 200, r.text[:200])

    if target_id:
        r = client.patch(
            f"/api/v1/admin/users/{target_id}", json={"is_active": False}, headers=op
        )
        check("现在能改用户了", r.status_code == 200, r.text[:200])
        # 还原
        client.patch(f"/api/v1/admin/users/{target_id}", json={"is_active": True}, headers=su)

    print("8) 清空记录 → 恢复超管")
    r = client.delete(f"/api/v1/admin/moderators/{op_id}/permissions", headers=su)
    check("清空权限 204", r.status_code == 204, r.text[:200])

    r = client.get("/api/v1/admin/moderators/my-permissions", headers=op)
    check("恢复为超管", r.status_code == 200 and r.json()["super"] is True, r.text[:200])

    r = client.patch("/api/v1/admin/config", json={"site_name": "恢复测试"}, headers=op)
    check("恢复后能改配置", r.status_code == 200, r.text[:200])
    # 改回去：site_name 是站点显示名，测试不能把它留在「恢复测试」上
    client.patch("/api/v1/admin/config", json={"site_name": "QQ 机器人分发平台"}, headers=su)

    print("9) 普通用户")
    plain = f"plain_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": plain, "password": PASSWORD})
    ph = login(client, plain)
    r = client.get("/api/v1/admin/moderators", headers=ph)
    check("普通用户访问被拒（403）", r.status_code == 403, r.text[:200])

    print("10) 清理")
    run_db(clear_permissions(op_id))

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
