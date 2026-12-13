"""登录安全：极验、邮箱验证码、邮箱绑定、登录风控。

跑法（backend 目录，后端需在 8000 跑着）：
    python tests/auth_security_test.py

本地默认是宽松模式（DEBUG=true），所以这里测的是「机制正确」而不是「一律拒绝」：
- 验证码流程走真接口，SMTP 没配时后端会把码回给测试（debug_code）；
- 极验用进程内直接调用 service 的方式验证（真实校验需要外网，回归里不依赖）；
- 登录锁定直接调用 ``_login_lock_seconds`` 验证阈值逻辑。
生产（DEBUG=false）会把同样的检查变成强制项。
"""
from __future__ import annotations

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
        print(f"  [FAIL] {name}  {extra[:300]}")


def detail_code(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return ""
    detail = body.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("code") or "")
    return str(detail or "")


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("1) 安全配置下发")
    r = client.get("/api/v1/auth/security-config")
    check("配置接口 200", r.status_code == 200, r.text[:200])
    cfg = r.json() if r.status_code == 200 else {}
    check("返回关键字段",
          {"captcha_enabled", "captcha_id", "strict", "require_email_verification"} <= set(cfg),
          str(cfg))
    check("宽松模式（DEBUG）下 strict=false", cfg.get("strict") is False, str(cfg))
    check("本地没配极验 → captcha_enabled=false", cfg.get("captcha_enabled") is False, str(cfg))

    print("2) 邮箱验证码：签发")
    email = f"sec_{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/email-code", json={"email": email, "purpose": "register"})
    check("发码 200", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    code = body.get("debug_code")
    check("debug 模式回传验证码（SMTP 未配置）", bool(code) and len(str(code)) == 6, str(body))

    print("3) 发码限频")
    r = client.post("/api/v1/auth/email-code", json={"email": email, "purpose": "register"})
    check("60 秒内重发被拒（429）", r.status_code == 429, f"{r.status_code} {r.text[:120]}")

    print("4) 注册：错码 / 正确码 / 宽松模式不带码")
    username = f"sec_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/auth/register",
                    json={"username": username, "password": PASSWORD, "email": email,
                          "email_code": "000000" if code != "000000" else "111111"})
    check("错码被拒", r.status_code == 400 and detail_code(r) == "EMAIL_CODE_INVALID",
          f"{r.status_code} {r.text[:160]}")

    r = client.post("/api/v1/auth/register",
                    json={"username": username, "password": PASSWORD, "email": email,
                          "email_code": code})
    check("正确码注册成功", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    user = r.json() if r.status_code == 201 else {}
    check("邮箱已验证", user.get("email_verified") is True, str(user))

    # 宽松模式（DEBUG=true）允许不带码注册，但必须标记成「未验证」；
    # 严格模式（生产）下这条会直接 400 EMAIL_CODE_REQUIRED。
    lenient = cfg.get("strict") is False
    email2 = f"sec_{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/register",
                    json={"username": f"sec_{uuid.uuid4().hex[:8]}", "password": PASSWORD,
                          "email": email2})
    if lenient:
        check("宽松模式不带码可注册", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
        check("但标记为未验证", (r.json() or {}).get("email_verified") is False, r.text[:160])
    else:
        check("严格模式不带码被拒", r.status_code == 400 and detail_code(r) == "EMAIL_CODE_REQUIRED",
              f"{r.status_code} {r.text[:160]}")

    print("5) 验证码只能用一次、且只对同一邮箱有效")
    r = client.post("/api/v1/auth/email-code", json={"email": email2, "purpose": "register"})
    code2 = (r.json() or {}).get("debug_code")
    other_email = f"sec_{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/register",
                    json={"username": f"sec_{uuid.uuid4().hex[:8]}", "password": PASSWORD,
                          "email": other_email, "email_code": code2})
    check("别人的码用在自己邮箱 → 拒绝",
          r.status_code == 400 and detail_code(r) == "EMAIL_CODE_INVALID",
          f"{r.status_code} {r.text[:160]}")

    print("6) 邮箱不可直接改，必须走绑定")
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    check("登录成功", r.status_code == 200, f"{r.status_code} {r.text[:160]}")
    token = (r.json() or {}).get("access_token", "")
    h = {"Authorization": f"Bearer {token}"}

    r = client.put("/api/v1/auth/me", params={"email": "hijack@example.com"}, headers=h)
    check("直接改邮箱被拒", r.status_code == 400 and detail_code(r) == "EMAIL_REQUIRES_VERIFY",
          f"{r.status_code} {r.text[:160]}")
    me = client.get("/api/v1/auth/me", headers=h).json()
    check("邮箱没被改动", me.get("email") == email, str(me.get("email")))

    new_email = f"bind_{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/email-code", json={"email": new_email, "purpose": "bind"})
    bind_code = (r.json() or {}).get("debug_code")
    check("绑定用验证码已发", bool(bind_code), r.text[:120])
    r = client.post("/api/v1/auth/bind-email",
                    json={"email": new_email, "code": bind_code}, headers=h)
    check("绑定新邮箱成功", r.status_code == 200, f"{r.status_code} {r.text[:160]}")
    me = client.get("/api/v1/auth/me", headers=h).json()
    check("邮箱已换成新地址", me.get("email") == new_email, str(me.get("email")))
    check("仍标记为已验证", me.get("email_verified") is True, str(me))

    print("7) 找回密码：不泄露账号是否存在")
    r = client.post("/api/v1/auth/forgot-password", json={"account": f"nobody_{uuid.uuid4().hex[:6]}"})
    check("未知账号也回 200", r.status_code == 200, r.text[:160])
    check("提示是中性的", "如果该账号存在" in (r.json() or {}).get("message", ""), r.text[:160])

    print("8) 极验 service：未配置时放行、配置后缺参数即拒")
    from app.core.config import settings as app_settings
    from app.services import captcha as captcha_service

    saved = (app_settings.GEE_CAPTCHA_ID, app_settings.GEE_CAPTCHA_KEY)
    try:
        app_settings.GEE_CAPTCHA_ID = ""
        app_settings.GEE_CAPTCHA_KEY = ""
        check("未配置 → enabled=false", captcha_service.enabled() is False)
        out = run_db(captcha_service.verify(None))
        check("未配置 → 直接放行", out == (True, "disabled"), str(out))

        app_settings.GEE_CAPTCHA_ID = "test-id"
        app_settings.GEE_CAPTCHA_KEY = "test-key"
        check("配置后 → enabled=true", captcha_service.enabled() is True)
        out = run_db(captcha_service.verify(None))
        check("配置后缺 payload → 拒绝", out[0] is False, str(out))
        out = run_db(captcha_service.verify({"lot_number": "x"}))
        check("字段不全 → 拒绝并说明缺哪些", out[0] is False and "参数不完整" in out[1], str(out))
        check("sign_token 用 HMAC-SHA256 派生",
              len(captcha_service._sign_token("lot-123")) == 64,
              captcha_service._sign_token("lot-123"))
    finally:
        app_settings.GEE_CAPTCHA_ID, app_settings.GEE_CAPTCHA_KEY = saved

    print("9) 登录失败风控：达阈值就锁")
    from app.api.v1.endpoints import auth as auth_endpoint
    from app.core.config import settings

    target = f"lock_{uuid.uuid4().hex[:6]}"
    for _ in range(settings.LOGIN_MAX_FAILS):
        client.post("/api/v1/auth/login",
                    json={"username": target, "password": "definitely-wrong"})

    async def _measure():
        from app.db.base import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            return await auth_endpoint._login_lock_seconds(session, target, "127.0.0.1")

    locked = run_db(_measure())
    check(f"{settings.LOGIN_MAX_FAILS} 次失败后进入锁定", locked > 0, str(locked))
    check("锁定时间等于配置窗口", locked == settings.LOGIN_LOCK_MINUTES * 60, str(locked))

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
