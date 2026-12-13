"""管理后台接口测试。

覆盖目标里的验收动作：**管理员把开发者上传的插件审核上架**。

前置：后端在 127.0.0.1:8000 跑着。

用法（在 backend 目录）：
    python tests/admin_test.py
"""
from __future__ import annotations

import io
import json
import sys
import uuid
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402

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


async def promote(username: str) -> None:
    """把测试账号提成管理员。直接改库，因为注册接口不开放选角色。"""
    async with AsyncSessionLocal() as session:
        from sqlalchemy import select

        user = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if user is not None:
            user.role = UserRole.ADMIN
            await session.commit()


def build_plugin_zip(slug: str) -> bytes:
    manifest = {
        "id": slug,
        "name": "审核测试插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "description": "仅用于测试审核流程",
        "triggers": {"commands": ["/t"], "category": "tool"},
    }
    main_py = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    req = json.loads(line)\n"
        "    sys.stdout.write(json.dumps({'id': req.get('id'), 'reply': None}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", main_py)
    return buf.getvalue()


def main() -> int:
    import asyncio

    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 准备管理员与普通用户")
    admin_name = f"adm_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/auth/register", json={"username": admin_name, "password": PASSWORD})
    check("注册管理员账号", r.status_code == 201, r.text)
    run_db(promote(admin_name))
    r = client.post("/api/v1/auth/login", json={"username": admin_name, "password": PASSWORD})
    admin_token = (r.json() or {}).get("access_token", "")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    check("登录并拿到管理员令牌", bool(admin_token), r.text)

    r = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    check("管理员可访问 dashboard", r.status_code == 200, r.text[:200])

    user_name = f"usr_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": user_name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": user_name, "password": PASSWORD})
    user_token = (r.json() or {}).get("access_token", "")
    user_headers = {"Authorization": f"Bearer {user_token}"}

    r = client.get("/api/v1/admin/dashboard", headers=user_headers)
    check("普通用户被拒 403", r.status_code == 403, r.text[:200])

    print("1) 仪表盘")
    r = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    body = r.json() if r.status_code == 200 else {}
    for key in ("users", "bots", "plugins", "events", "message_trend", "event_distribution"):
        check(f"dashboard 含 {key}", key in body, list(body)[:8])
    if body:
        check("users 含 total", "total" in (body.get("users") or {}), str(body.get("users")))

    print("2) 用户管理")
    r = client.get("/api/v1/admin/users", headers=admin_headers, params={"limit": 100})
    check("用户列表 {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    uid = None
    for u in (r.json().get("items") or []):
        if u["username"] == user_name:
            uid = u["id"]
            break
    check("能搜到自己创建的用户", uid is not None)

    r = client.get("/api/v1/admin/users", headers=admin_headers, params={"q": user_name})
    check("按用户名搜索", r.status_code == 200 and len(r.json().get("items") or []) >= 1, r.text[:200])

    if uid:
        r = client.patch(
            f"/api/v1/admin/users/{uid}", json={"role": "agent"}, headers=admin_headers
        )
        check("改角色为 agent", r.status_code == 200 and r.json()["role"] == "agent", r.text)
        r = client.patch(
            f"/api/v1/admin/users/{uid}", json={"is_active": False}, headers=admin_headers
        )
        check("禁用用户", r.status_code == 200 and r.json()["is_active"] is False, r.text)
        r = client.patch(
            f"/api/v1/admin/users/{uid}", json={"is_active": True}, headers=admin_headers
        )
        check("重新启用", r.status_code == 200 and r.json()["is_active"] is True, r.text)

    # 防呆：不能把自己降级/禁用
    me = next(
        (u for u in (await_users(client, admin_headers)) if u["username"] == admin_name), None
    )
    if me:
        r = client.patch(
            f"/api/v1/admin/users/{me['id']}", json={"role": "user"}, headers=admin_headers
        )
        check("不能取消自己的管理员（400）", r.status_code == 400, r.text[:200])
        r = client.patch(
            f"/api/v1/admin/users/{me['id']}", json={"is_active": False}, headers=admin_headers
        )
        check("不能禁用自己（400）", r.status_code == 400, r.text[:200])

    print("3) 机器人总览")
    appid = f"1050{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "管理员测试"},
        headers=user_headers,
    )
    check("普通用户绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"] if r.status_code == 201 else None

    r = client.get("/api/v1/admin/bots", headers=admin_headers, params={"q": appid})
    body = r.json() if r.status_code == 200 else {}
    check("跨用户看到该机器人", r.status_code == 200 and len(body.get("items") or []) >= 1,
          r.text[:200])
    if body.get("items"):
        item = body["items"][0]
        check("机器人项含归属用户名", bool(item.get("owner")), str(item)[:200])
        check("机器人项含通道字段", "transport" in item and "ws_status" in item, str(item)[:200])

    if bot_id:
        r = client.patch(
            f"/api/v1/admin/bots/{bot_id}", json={"status": "inactive"}, headers=admin_headers
        )
        check("管理员停用机器人", r.status_code == 200 and r.json()["status"] == "inactive", r.text)
        r = client.patch(
            f"/api/v1/admin/bots/{bot_id}", json={"status": "active"}, headers=admin_headers
        )
        check("管理员重新启用", r.status_code == 200 and r.json()["status"] == "active", r.text)

    print("4) 插件审核（核心验收）")
    slug = f"review-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_plugin_zip(slug), "application/zip")},
        headers=user_headers,
    )
    check("开发者上传插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None
    check("初始状态为审核中", (r.json().get("status") == "reviewing") if plugin_id else False,
          str(r.json().get("status")))

    r = client.get("/api/v1/admin/plugins", headers=admin_headers, params={"status": "reviewing"})
    body = r.json() if r.status_code == 200 else {}
    check("待审核列表能查到", any(p["id"] == plugin_id for p in (body.get("items") or [])),
          r.text[:200])

    if plugin_id:
        # 先测拒绝，再测通过，两条路径都走一遍
        r = client.post(
            f"/api/v1/admin/plugins/{plugin_id}/reject",
            json={"reason": "描述过于简单，请补充使用说明"},
            headers=admin_headers,
        )
        check("拒绝插件", r.status_code == 200 and r.json()["status"] == "rejected", r.text)
        check("拒绝原因已记录", "描述" in (r.json().get("reject_reason") or ""), r.text)

        r = client.post(f"/api/v1/admin/plugins/{plugin_id}/reject", json={"reason": ""},
                        headers=admin_headers)
        check("空原因被拒（422）", r.status_code == 422, r.text[:200])

        r = client.post(f"/api/v1/admin/plugins/{plugin_id}/approve", headers=admin_headers)
        check("通过审核", r.status_code == 200 and r.json()["status"] == "online", r.text)
        check("通过后清空拒绝原因", not r.json().get("reject_reason"), r.text)

        # 上架后普通用户能在市场里看到
        r = client.get("/api/v1/plugins/market", headers=user_headers)
        check("市场里能看到已上架插件",
              any(p["id"] == plugin_id for p in (r.json().get("items") or [])), r.text[:200])

        r = client.patch(
            f"/api/v1/admin/plugins/{plugin_id}", json={"status": "offline"}, headers=admin_headers
        )
        check("手动下架", r.status_code == 200 and r.json()["status"] == "offline", r.text)

        r = client.get("/api/v1/plugins/market", headers=user_headers)
        check("下架后市场里看不到",
              not any(p["id"] == plugin_id for p in (r.json().get("items") or [])), r.text[:200])

    print("5) 全局事件")
    r = client.get("/api/v1/admin/events", headers=admin_headers, params={"limit": 10})
    check("事件列表结构", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get(
        "/api/v1/admin/events", headers=admin_headers, params={"status": "failed", "limit": 5}
    )
    check("按状态筛选", r.status_code == 200, r.text[:200])

    print("6) 公告与系统配置")
    r = client.post(
        "/api/v1/admin/announcements",
        json={"title": "测试公告", "content": "内容", "priority": 5, "enabled": True},
        headers=admin_headers,
    )
    check("创建公告", r.status_code == 201, r.text)
    ann_id = r.json().get("id") if r.status_code == 201 else None
    r = client.get("/api/v1/admin/announcements", headers=admin_headers)
    check("公告列表", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])
    if ann_id:
        r = client.delete(f"/api/v1/admin/announcements/{ann_id}", headers=admin_headers)
        check("删除公告", r.status_code == 204, r.text)

    r = client.get("/api/v1/admin/config", headers=admin_headers)
    check("读配置", r.status_code == 200 and "site_name" in r.json(), r.text[:200])
    r = client.patch(
        "/api/v1/admin/config", json={"site_name": "测试站", "allow_register": True},
        headers=admin_headers,
    )
    check("改配置", r.status_code == 200 and r.json()["site_name"] == "测试站", r.text)
    r = client.get("/api/v1/admin/config", headers=admin_headers)
    check("配置已持久化", r.json().get("site_name") == "测试站", r.text)

    print("7) 清理")
    if bot_id:
        r = client.delete(f"/api/v1/admin/bots/{bot_id}", headers=admin_headers)
        check("管理员删除机器人", r.status_code == 204, r.text)
    if uid:
        r = client.delete(f"/api/v1/admin/users/{uid}", headers=admin_headers)
        check("管理员删除用户", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


def await_users(client: httpx.Client, headers: dict) -> list:
    r = client.get("/api/v1/admin/users", headers=headers, params={"limit": 100})
    return (r.json() or {}).get("items", []) if r.status_code == 200 else []


if __name__ == "__main__":
    raise SystemExit(main())
