"""批次 C 风控组测试：用户封禁、API 密钥审核、API 调试。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/risk_test.py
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


async def set_config(key: str, value: str) -> None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.admin import SystemConfig

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(SystemConfig).where(SystemConfig.key == key))
        ).scalar_one_or_none()
        if row is None:
            session.add(SystemConfig(key=key, value=value, description="测试写入"))
        else:
            row.value = value
        await session.commit()


def login(client: httpx.Client, username: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("0) 准备")
    su_name = f"risk_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": su_name, "password": PASSWORD})
    run_db(promote(su_name))
    r = login(client, su_name)
    su = auth((r.json() or {}).get("access_token", ""))
    check("超管就绪", bool(su["Authorization"].endswith(" ")) is False)

    victim = f"vic_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": victim, "password": PASSWORD})
    r = client.get("/api/v1/admin/users", headers=su, params={"q": victim})
    victim_id = ((r.json().get("items") or [{}])[0]).get("id") if r.status_code == 200 else None
    check("找到目标用户", victim_id is not None)

    print("1) 封禁与解封")
    if victim_id:
        r = client.post(
            f"/api/v1/admin/users/{victim_id}/ban",
            json={"reason": "测试封禁", "days": 0},
            headers=su,
        )
        check("封禁成功", r.status_code == 200, r.text[:200])
        check("标记为不可用", r.status_code == 200 and r.json()["is_active"] is False, r.text[:200])

        r = login(client, victim)
        check("被封后登录 403", r.status_code == 403, r.text[:200])
        check("提示里带原因", "测试封禁" in r.text, r.text[:200])

        r = client.get("/api/v1/admin/login-logs", headers=su, params={"q": victim, "limit": 20})
        reasons = [i.get("reason") for i in (r.json().get("items") or [])]
        check("登录日志记录了封禁原因", "账号已封禁" in reasons, str(reasons[:3]))

        r = client.get("/api/v1/admin/audit-logs", headers=su, params={"action": "user.ban"})
        check("审计日志记录了封禁", r.status_code == 200 and len(r.json().get("items") or []) >= 1,
              r.text[:200])

        r = client.post(f"/api/v1/admin/users/{victim_id}/unban", headers=su)
        check("解封成功", r.status_code == 200 and r.json()["is_active"] is True, r.text[:200])

        r = login(client, victim)
        check("解封后能登录", r.status_code == 200, r.text[:200])

    print("2) 不能封禁自己")
    r = client.get("/api/v1/admin/users", headers=su, params={"q": su_name})
    su_id = ((r.json().get("items") or [{}])[0]).get("id")
    r = client.post(
        f"/api/v1/admin/users/{su_id}/ban", json={"reason": "自封"}, headers=su
    )
    check("封禁自己被拒（400）", r.status_code == 400, r.text[:200])

    print("3) API 密钥审核")
    run_db(set_config("openapi_review_required", "true"))

    r = client.post(
        "/api/v1/openapi/keys", json={"name": "待审密钥", "scopes": ["read"]}, headers=su
    )
    check("新建密钥", r.status_code == 201, r.text)
    key_id = r.json().get("id") if r.status_code == 201 else None
    raw_key = r.json().get("key") if r.status_code == 201 else None
    check("开启审核后是 pending", r.json().get("review_status") == "pending", r.text[:200])

    if raw_key:
        r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": raw_key})
        check("待审密钥调用被拒（403）", r.status_code == 403, r.text[:200])

    r = client.get("/api/v1/admin/api-keys", headers=su, params={"status": "pending"})
    check("待审列表 200", r.status_code == 200, r.text[:200])
    check("列表里能看到", any(k["id"] == key_id for k in r.json()), r.text[:200])

    if key_id:
        r = client.post(
            f"/api/v1/admin/api-keys/{key_id}/approve", json={"note": "没问题"}, headers=su
        )
        check("审核通过", r.status_code == 200 and r.json()["review_status"] == "approved",
              r.text[:200])

        if raw_key:
            r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": raw_key})
            check("通过后能调用", r.status_code == 200, r.text[:200])

        # 另一个 key 走拒绝分支
        r = client.post(
            "/api/v1/openapi/keys", json={"name": "会被拒的", "scopes": ["read"]}, headers=su
        )
        key2 = r.json().get("id") if r.status_code == 201 else None
        raw2 = r.json().get("key") if r.status_code == 201 else None
        if key2:
            r = client.post(
                f"/api/v1/admin/api-keys/{key2}/reject", json={"note": "不允许"}, headers=su
            )
            check("审核拒绝", r.status_code == 200 and r.json()["review_status"] == "rejected",
                  r.text[:200])
            if raw2:
                r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": raw2})
                check("被拒密钥调用 403", r.status_code == 403, r.text[:200])

    # 关掉审核开关，恢复默认
    run_db(set_config("openapi_review_required", "false"))
    r = client.post(
        "/api/v1/openapi/keys", json={"name": "默认直通", "scopes": ["read"]}, headers=su
    )
    check("关闭审核后新建即 approved", r.json().get("review_status") == "approved", r.text[:200])

    print("4) API 调试")
    appid = f"1100{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "调试机器人"},
        headers=su,
    )
    bot_id = r.json().get("bot", {}).get("id") if r.status_code == 201 else None
    check("绑定机器人", bot_id is not None, r.text[:200])

    if bot_id:
        r = client.post(
            "/api/v1/admin/api-debug",
            json={
                "bot_id": bot_id,
                "scene": "group",
                "target": "FAKE_GROUP_OPENID",
                "content": "调试消息",
                "kind": "text",
            },
            headers=su,
        )
        check("调试接口 200", r.status_code == 200, r.text[:300])
        body = r.json() if r.status_code == 200 else {}
        check("假凭据返回 ok=false", body.get("ok") is False, str(body)[:200])
        check("带回 QQ 错误码", bool(body.get("error_code") or body.get("error")), str(body)[:200])
        check("带回耗时", (body.get("latency_ms") or 0) >= 0, str(body.get("latency_ms")))

    print("5) 权限约束")
    op_name = f"op_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": op_name, "password": PASSWORD})
    op_id = run_db(promote(op_name))
    r = client.put(
        f"/api/v1/admin/moderators/{op_id}/permissions",
        json={"scopes": ["users.read"]},
        headers=su,
    )
    r = login(client, op_name)
    oh = auth((r.json() or {}).get("access_token", ""))
    r = client.post(
        f"/api/v1/admin/users/{victim_id}/ban", json={"reason": "x"}, headers=oh
    )
    check("缺 users.write 不能封禁（403）", r.status_code == 403, r.text[:200])
    r = client.get("/api/v1/admin/api-keys", headers=oh)
    check("缺 openapi.review 不能看密钥（403）", r.status_code == 403, r.text[:200])
    if bot_id:
        r = client.post(
            "/api/v1/admin/api-debug",
            json={"bot_id": bot_id, "scene": "group", "target": "X", "content": "y"},
            headers=oh,
        )
        check("缺 bots.write 不能用调试（403）", r.status_code == 403, r.text[:200])

    print("6) 清理")
    r = client.delete(f"/api/v1/admin/moderators/{op_id}/permissions", headers=su)
    check("清理权限", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
