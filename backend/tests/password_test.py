"""找回密码全链路测试。

覆盖：注册 → 申请重置（拿到调试令牌）→ 错误令牌被拒 → 正确令牌改密 →
新密码登录 → 令牌复用被拒 → 不泄露账号是否存在 → 管理员兜底改密。

前置：后端在 127.0.0.1:8000 跑着，且 ``DEBUG=true``、没有配 SMTP
（这样 ``/forgot-password`` 才会把 reset_token 直接回给测试）。

用法（在 backend 目录）：
    python tests/password_test.py
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
NEW_PASSWORD = "NewPassw0rd!2026"
ADMIN_SET_PASSWORD = "AdminSet!2026"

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
    """把测试账号提成管理员。注册接口不开放选角色，只能直接改库。"""
    from sqlalchemy import select

    async with AsyncSessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if user is not None:
            user.role = UserRole.ADMIN
            await session.commit()


def login(client: httpx.Client, username: str, password: str) -> tuple[str, httpx.Response]:
    r = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    return (r.json() or {}).get("access_token", ""), r


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)
    tag = uuid.uuid4().hex[:8]
    username = f"pw_{tag}"
    email = f"pw_{tag}@example.com"

    print("1) 注册用户（带 email）")
    r = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": PASSWORD, "email": email},
    )
    check("注册返回 201", r.status_code == 201, r.text)
    if r.status_code != 201:
        return 1

    print("2) 用邮箱申请重置 → 拿调试令牌")
    r = client.post("/api/v1/auth/forgot-password", json={"account": email})
    check("申请返回 200", r.status_code == 200, r.text)
    body = r.json() if r.status_code == 200 else {}
    check("ok=True", body.get("ok") is True, str(body))
    check("提示语中性", "如果该账号存在" in (body.get("message") or ""), str(body))
    neutral_message = body.get("message") or ""
    reset_token = body.get("reset_token") or ""
    check("debug 下拿到 reset_token", bool(reset_token), str(body))
    check(
        "reset_url 带令牌",
        bool(body.get("reset_url")) and reset_token in (body.get("reset_url") or ""),
        str(body.get("reset_url")),
    )
    if not reset_token:
        print("  后续步骤需要 reset_token，终止")
        print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
        return 2

    print("3) 用错误令牌重置 → 400")
    r = client.post(
        "/api/v1/auth/reset-password",
        json={"token": "not-a-real-token", "new_password": NEW_PASSWORD},
    )
    check("错误令牌被拒（400）", r.status_code == 400, r.text)

    print("4) 用正确令牌重置 → 200")
    r = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": NEW_PASSWORD},
    )
    check("重置返回 200", r.status_code == 200, r.text)
    body = r.json() if r.status_code == 200 else {}
    check("ok=True", body.get("ok") is True, str(body))
    check("提示语提到新密码", "新密码" in (body.get("message") or ""), str(body))

    print("5) 用新密码登录")
    token_new, r = login(client, username, NEW_PASSWORD)
    check("新密码可登录（200）", r.status_code == 200 and bool(token_new), r.text)
    _, r_old = login(client, username, PASSWORD)
    check("旧密码已失效（401）", r_old.status_code == 401, r_old.text)

    print("6) 重复使用同一令牌 → 400")
    r = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "Another!2026"},
    )
    check("令牌已用被拒（400）", r.status_code == 400, r.text)

    print("7) 不存在的账号申请重置 → 仍然 ok=True（不泄露）")
    r = client.post(
        "/api/v1/auth/forgot-password",
        json={"account": f"nobody_{tag}@example.com"},
    )
    check("返回 200", r.status_code == 200, r.text)
    ghost = r.json() if r.status_code == 200 else {}
    check("ok=True", ghost.get("ok") is True, str(ghost))
    check(
        "提示语与真实账号完全一致",
        (ghost.get("message") or "") == neutral_message,
        f"{ghost.get('message')!r} != {neutral_message!r}",
    )
    check("不返回 reset_token", not ghost.get("reset_token"), str(ghost))

    print("8) 新令牌发放后旧令牌作废")
    r = client.post("/api/v1/auth/forgot-password", json={"account": username})
    first = (r.json() or {}).get("reset_token") or ""
    r = client.post("/api/v1/auth/forgot-password", json={"account": username})
    second = (r.json() or {}).get("reset_token") or ""
    check("两次都拿到令牌", bool(first) and bool(second), f"{first} / {second}")
    r = client.post(
        "/api/v1/auth/reset-password",
        json={"token": first, "new_password": "Stale!2026"},
    )
    check("旧令牌已作废（400）", r.status_code == 400, r.text)
    r = client.post(
        "/api/v1/auth/reset-password",
        json={"token": second, "new_password": NEW_PASSWORD},
    )
    check("新令牌有效（200）", r.status_code == 200, r.text)

    print("9) 管理员兜底改密")
    run_db(promote(username))
    admin_token, r = login(client, username, NEW_PASSWORD)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    check("提升后能登录", bool(admin_token), r.text)

    tgt_name = f"pw_tgt_{tag}"
    r = client.post(
        "/api/v1/auth/register",
        json={"username": tgt_name, "password": PASSWORD},
    )
    check("注册被改密目标用户", r.status_code == 201, r.text)
    r = client.get(
        "/api/v1/admin/users", headers=admin_headers, params={"q": tgt_name}
    )
    items = (r.json() or {}).get("items") or [] if r.status_code == 200 else []
    check("管理员能查到该用户", len(items) == 1, r.text[:200])
    if items:
        tgt_id = items[0]["id"]
        tgt_token, _ = login(client, tgt_name, PASSWORD)

        r = client.post(
            f"/api/v1/admin/users/{tgt_id}/reset-password",
            json={"new_password": ADMIN_SET_PASSWORD},
            headers={"Authorization": f"Bearer {tgt_token}"},
        )
        check("普通用户调管理接口被拒（403）", r.status_code == 403, r.text[:200])

        r = client.post(
            f"/api/v1/admin/users/{tgt_id}/reset-password",
            json={"new_password": ADMIN_SET_PASSWORD},
            headers=admin_headers,
        )
        check("管理员改密成功", r.status_code == 200 and (r.json() or {}).get("ok") is True,
              r.text[:200])

        _, r = login(client, tgt_name, ADMIN_SET_PASSWORD)
        check("被改密用户可用新密码登录（200）", r.status_code == 200, r.text[:200])

        r = client.post(
            f"/api/v1/admin/users/{tgt_id}/reset-password",
            json={"new_password": "123"},
            headers=admin_headers,
        )
        check("过短密码被拒（422）", r.status_code == 422, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
