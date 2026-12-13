"""批次 C-1 测试：登录日志、审计日志、排行榜、更新日志、机器人资料历史。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/insights_test.py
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


async def promote(username: str) -> int | None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.user import User, UserRole

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if row is None:
            return None
        row.role = UserRole.ADMIN
        await session.commit()
        return row.id


def login(client: httpx.Client, username: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("0) 准备超管与运营")
    su_name = f"ins_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": su_name, "password": PASSWORD})
    su_id = run_db(promote(su_name))
    r = login(client, su_name)
    su = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    check("超管就绪", bool(su_id))

    op_name = f"op_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": op_name, "password": PASSWORD})
    op_id = run_db(promote(op_name))
    check("运营就绪", bool(op_id))

    print("1) 登录日志（含失败）")
    # 先故意失败一次
    r = login(client, su_name, "wrong-password")
    check("错误密码被拒", r.status_code == 401, r.text[:200])
    login(client, su_name)

    r = client.get("/api/v1/admin/login-logs", headers=su, params={"q": su_name, "limit": 50})
    body = r.json() if r.status_code == 200 else {}
    check("登录日志 200", r.status_code == 200, r.text[:200])
    items = body.get("items") or []
    check("记录到失败尝试", any(not i["success"] for i in items), str(len(items)))
    check("失败原因是密码错误", any(i.get("reason") == "密码错误" for i in items),
          str([i.get("reason") for i in items[:3]]))
    check("记录到成功登录", any(i["success"] for i in items), str(len(items)))
    check("汇总里有失败数", (body.get("failed") or 0) >= 1, str(body.get("failed")))

    r = client.get("/api/v1/admin/login-logs", headers=su, params={"success": "false"})
    check("按成功/失败筛选", r.status_code == 200 and all(
        not i["success"] for i in (r.json().get("items") or [])), r.text[:200])

    print("2) 审计日志")
    r = client.put(
        f"/api/v1/admin/moderators/{op_id}/permissions",
        json={"scopes": ["users.read"]},
        headers=su,
    )
    check("设置权限（产生审计）", r.status_code == 200, r.text[:200])

    r = client.get("/api/v1/admin/audit-logs", headers=su, params={"limit": 50})
    body = r.json() if r.status_code == 200 else {}
    check("审计日志 200", r.status_code == 200, r.text[:200])
    actions = [i["action"] for i in (body.get("items") or [])]
    check("记录到权限变更", any("moderator.set_permissions" == a for a in actions), str(actions[:5]))
    target = next((i for i in (body.get("items") or []) if i["action"] == "moderator.set_permissions"), None)
    check("审计带操作人", bool(target and target.get("username")), str(target)[:200])

    r = client.get("/api/v1/admin/audit-logs", headers=su, params={"action": "moderator"})
    check("按动作筛选", r.status_code == 200 and all(
        "moderator" in i["action"] for i in (r.json().get("items") or [])), r.text[:200])

    print("3) 排行榜")
    for metric in ("send", "receive", "bots"):
        r = client.get("/api/v1/admin/rankings", headers=su, params={"metric": metric})
        check(f"{metric} 排行 200", r.status_code == 200, r.text[:200])
        rows = r.json() if r.status_code == 200 else []
        check(f"{metric} 是数组", isinstance(rows, list), str(type(rows)))
        if rows:
            check(f"{metric} 带 rank", "rank" in rows[0], str(rows[0])[:150])

    r = client.get("/api/v1/admin/rankings", headers=su, params={"metric": "bad"})
    check("非法 metric 被拒（422）", r.status_code == 422, r.text[:200])

    print("4) 更新日志")
    version = f"9.{uuid.uuid4().hex[:4]}"
    r = client.post(
        "/api/v1/admin/update-logs",
        json={"version": version, "title": "测试更新", "content": "第一行\n第二行"},
        headers=su,
    )
    check("发布更新", r.status_code == 201, r.text)
    log_id = r.json().get("id") if r.status_code == 201 else None

    r = client.get("/api/v1/admin/update-logs", headers=su)
    check("管理端列表", r.status_code == 200 and any(
        x["version"] == version for x in r.json()), r.text[:200])

    r = client.get("/api/v1/insights/updates")
    check("公开接口无需登录", r.status_code == 200, r.text[:200])
    check("公开接口能看到", any(x["version"] == version for x in r.json()), r.text[:200])

    if log_id:
        r = client.delete(f"/api/v1/admin/update-logs/{log_id}", headers=su)
        check("删除更新日志", r.status_code == 204, r.text)

    print("5) 机器人资料历史")
    appid = f"1090{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "历史测试"},
        headers=su,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    r = client.get("/api/v1/insights/profile-history", headers=su, params={"bot_id": bot_id})
    check("资料历史 200", r.status_code == 200, r.text[:200])
    hist = r.json() if r.status_code == 200 else []
    check("绑定即有一条快照", len(hist) >= 1, str(len(hist)))
    if hist:
        check("快照来源是 bind", hist[-1].get("source") == "bind", str(hist[-1]))
        check("快照里有 appid", hist[-1].get("appid") == appid, str(hist[-1]))

    # 改备注不影响 name/avatar，不该新增快照
    before = len(hist)
    client.patch(f"/api/v1/bots/{bot_id}", json={"remark": "改个备注"}, headers=su)
    r = client.get("/api/v1/insights/profile-history", headers=su, params={"bot_id": bot_id})
    check("资料没变不新增快照", len(r.json()) == before, str(len(r.json())))

    print("6) 越权与权限")
    plain = f"plain_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": plain, "password": PASSWORD})
    r = login(client, plain)
    ph = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    r = client.get("/api/v1/admin/login-logs", headers=ph)
    check("普通用户看登录日志 403", r.status_code == 403, r.text[:200])
    r = client.get("/api/v1/admin/rankings", headers=ph)
    check("普通用户看排行榜 403", r.status_code == 403, r.text[:200])

    # 受限运营没有 users.read 之外的东西
    r = client.get("/api/v1/admin/login-logs", headers=ph)
    check("未登录被拒", r.status_code in (401, 403), r.text[:200])

    r = client.get("/api/v1/insights/profile-history", headers=ph, params={"bot_id": bot_id})
    check("别人看不到我的机器人历史（404）", r.status_code == 404, r.text[:200])

    print("7) 清理")
    r = client.delete(f"/api/v1/admin/moderators/{op_id}/permissions", headers=su)
    check("清理权限", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
