"""TokenPay 第三项必做：余额不足唤起充值并重试（充值会话 + 到账轮询 + 恢复状态清除）。

覆盖：
1. 充值金额只接受 1–100000 整数；
2. 用当前用户的 TokenDance Key 创建充值会话（POST /portal/api/v1/payment/sessions）；
3. 轮询会话：pending 不误判到账、paid 清除 top_up_balance 恢复状态、失败状态不误清；
4. 授权失效（401/403）标记 reauthorize_api_key；未连接/需重授权时给出明确引导；
5. 网络/上游错误映射、订单号格式校验、白名单字段不回传 Key/status_url。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.v1.endpoints import tokendance as td_api
from app.core.config import settings
from app.core.crypto import encrypt_secret
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import TokenDanceAuthorization
from app.models.user import User, UserRole
from app.services import tokendance

PASS = 0
FAIL = 0
USER_KEY = "td_topup_user_key_ABC123"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "topup" in ddl.lower() or "payment" in ddl.lower():
            print(f"[迁移] {ddl}")

    real_client = tokendance.get_http_client
    real_payment_base = settings.TOKENDANCE_PAYMENT_BASE_URL
    settings.TOKENDANCE_PAYMENT_BASE_URL = "https://pay.example.test/portal/api/v1"

    requests: list[httpx.Request] = []
    state = {"create_status": 201, "query_status": 200, "session_status": "pending", "fail": False}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if state["fail"]:
            raise httpx.ConnectError("network down")
        if request.method == "POST" and request.url.path.endswith("/payment/sessions"):
            if state["create_status"] >= 400:
                return httpx.Response(state["create_status"], json={"error": "bad"})
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                201,
                json={
                    "session": {
                        "id": "sess-123",
                        "amount": body["amount"],
                        "status": "pending",
                        "payment_url": "weixin://wxpay/bizpayurl?pr=test-qr-content",
                        "alipay_url": "alipays://platformapi/startapp?appId=test",
                        "status_url": "https://pay.example.test/portal/api/v1/payment/sessions/sess-123",
                        "expired_at": int(time.time()) + 600,
                        "created_at": int(time.time()),
                        "api_key": "must-not-leak",
                    }
                },
            )
        if request.method == "GET" and request.url.path.endswith("/payment/sessions/sess-123"):
            if state["query_status"] >= 400:
                return httpx.Response(state["query_status"], json={"error": "bad"})
            return httpx.Response(
                200,
                json={
                    "session": {
                        "id": "sess-123",
                        "amount": 10,
                        "status": state["session_status"],
                        "payment_url": "weixin://wxpay/bizpayurl?pr=test-qr-content",
                        "alipay_url": "alipays://platformapi/startapp?appId=test",
                        "expired_at": int(time.time()) + 600,
                        "created_at": int(time.time()) - 20,
                        "paid_at": int(time.time()) if state["session_status"] == "paid" else None,
                    }
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    tokendance.get_http_client = lambda: client

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    async with AsyncSessionLocal() as db:
        user = User(username=f"topup_{tag}", email=f"topup_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
        user2 = User(username=f"topup2_{tag}", email=f"topup2_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
        db.add_all([user, user2])
        await db.flush()
        user_id, user2_id = user.id, user2.id
        auth = TokenDanceAuthorization(
            user_id=user.id,
            api_key_encrypted=encrypt_secret(USER_KEY),
            key_masked="td_t********C123",
            status="action_required",
            recovery_action="top_up_balance",
            recovery_detail="insufficient balance",
            app_url=settings.TOKENDANCE_APP_URL,
        )
        db.add(auth)
        await db.commit()
        await db.refresh(auth)

        try:
            print("\n[1] 充值金额/前置条件校验")
            for bad in (0, -1, 100001, 1.5, True):
                err = None
                try:
                    await tokendance.create_topup_session(USER_KEY, bad)
                except tokendance.TokenDanceError as exc:
                    err = exc
                check(f"非法充值金额 {bad!r} 被拒绝", err is not None and err.code == "invalid_amount")
            check("金额校验不发起网络请求", requests == [])
            no_auth = None
            try:
                await td_api.tokendance_topup_create(td_api.TokenDanceTopUpIn(amount=10), user=user2, db=db)
            except HTTPException as exc:
                no_auth = exc
            check("未连接 TokenDance 的用户发起充值返回 400 引导", no_auth is not None and no_auth.status_code == 400 and "连接 TokenDance" in str(no_auth.detail))

            print("\n[2] 创建充值会话：用当前用户 Key、白名单字段、不回传敏感信息")
            created = await td_api.tokendance_topup_create(td_api.TokenDanceTopUpIn(amount=10), user=user, db=db)
            req = requests[-1]
            check("POST 到 TokenDance 充值会话接口", req.method == "POST" and str(req.url) == "https://pay.example.test/portal/api/v1/payment/sessions", str(req.url))
            check("使用当前用户 TokenDance Key 鉴权", req.headers.get("authorization") == f"Bearer {USER_KEY}")
            check("请求体金额为整数元", json.loads(req.content.decode("utf-8")) == {"amount": 10})
            check("返回会话 id/金额/状态/聚合码/支付宝深链/过期时间", created["id"] == "sess-123" and created["amount"] == 10 and created["status"] == "pending" and created["payment_url"].startswith("weixin://") and created["alipay_url"].startswith("alipays://") and isinstance(created["expired_at"], int), str(created))
            check("白名单响应不泄露 Key / status_url / 上游多余字段", USER_KEY not in json.dumps(created) and "status_url" not in created and "api_key" not in created and "must-not-leak" not in json.dumps(created))

            print("\n[3] 轮询充值状态：pending 不到账、paid 清除恢复状态、失败不误清")
            pending = await td_api.tokendance_topup_status("sess-123", user=user, db=db)
            req = requests[-1]
            check("GET 到 TokenDance 订单状态地址（使用当前用户 Key）", req.method == "GET" and str(req.url) == "https://pay.example.test/portal/api/v1/payment/sessions/sess-123" and req.headers.get("authorization") == f"Bearer {USER_KEY}")
            await db.refresh(auth)
            check("pending 时返回 pending，不误清 top_up_balance", pending["status"] == "pending" and pending["recovery_cleared"] is False and auth.recovery_action == "top_up_balance")
            state["session_status"] = "failed"
            failed = await td_api.tokendance_topup_status("sess-123", user=user, db=db)
            await db.refresh(auth)
            check("支付失败状态不会清恢复动作", failed["status"] == "failed" and failed["recovery_cleared"] is False and auth.recovery_action == "top_up_balance")
            state["session_status"] = "paid"
            paid = await td_api.tokendance_topup_status("sess-123", user=user, db=db)
            await db.refresh(auth)
            check("paid 才视为到账并清除 top_up_balance/恢复 connected", paid["status"] == "paid" and paid["recovery_cleared"] is True and paid.get("paid_at") is not None and auth.recovery_action == "" and auth.status == "connected" and auth.recovery_detail == "")
            paid_again = await td_api.tokendance_topup_status("sess-123", user=user, db=db)
            check("重复查询已支付订单仍返回 paid（幂等）", paid_again["status"] == "paid" and paid_again["recovery_cleared"] is False)

            print("\n[4] 授权失效/网络异常/订单号校验")
            auth.recovery_action = "top_up_balance"
            auth.status = "action_required"
            await db.commit()
            state["create_status"] = 401
            unauth = None
            try:
                await td_api.tokendance_topup_create(td_api.TokenDanceTopUpIn(amount=50), user=user, db=db)
            except HTTPException as exc:
                unauth = exc
            await db.refresh(auth)
            check("充值接口 401 映射 409 并标记 reauthorize_api_key", unauth is not None and unauth.status_code == 409 and auth.recovery_action == "reauthorize_api_key" and auth.status == "authorization_lost", str(unauth and unauth.detail))
            blocked = None
            try:
                await td_api.tokendance_topup_create(td_api.TokenDanceTopUpIn(amount=50), user=user, db=db)
            except HTTPException as exc:
                blocked = exc
            check("需重新授权时阻止继续创建订单并引导重新连接", blocked is not None and blocked.status_code == 409 and "重新连接" in str(blocked.detail))
            # 重新连接后用另一状态场景测试服务层错误
            auth.recovery_action = ""
            auth.status = "connected"
            await db.commit()
            state["create_status"] = 500
            svc_err = None
            try:
                await tokendance.create_topup_session(USER_KEY, 50)
            except tokendance.TokenDanceError as exc:
                svc_err = exc
            check("充值接口 5xx 映射为安全错误", svc_err is not None and svc_err.code == "topup_failed" and "HTTP 500" in str(svc_err))
            state["create_status"] = 201
            state["query_status"] = 500
            status_err = None
            try:
                await tokendance.get_topup_session(USER_KEY, "sess-123")
            except tokendance.TokenDanceError as exc:
                status_err = exc
            check("状态查询 5xx 映射为安全错误", status_err is not None and status_err.code == "topup_status_failed" and "HTTP 500" in str(status_err))
            state["query_status"] = 200
            state["fail"] = True
            net_err = None
            try:
                await tokendance.create_topup_session(USER_KEY, 50)
            except tokendance.TokenDanceError as exc:
                net_err = exc
            check("网络异常映射为可重试的充值失败", net_err is not None and net_err.code == "topup_failed")
            state["fail"] = False
            bad_id = None
            try:
                await td_api.tokendance_topup_status("../other", user=user, db=db)
            except HTTPException as exc:
                bad_id = exc
            check("非法订单号被拒绝且不发起 SSRF 请求", bad_id is not None and bad_id.status_code == 400 and all("/../" not in str(r.url) for r in requests))
            state["query_status"] = 403
            reauth_query = None
            try:
                await td_api.tokendance_topup_status("sess-123", user=user, db=db)
            except HTTPException as exc:
                reauth_query = exc
            await db.refresh(auth)
            check("轮询遇到 403 标记重新授权", reauth_query is not None and reauth_query.status_code == 409 and auth.recovery_action == "reauthorize_api_key")
        finally:
            settings.TOKENDANCE_PAYMENT_BASE_URL = real_payment_base
            tokendance.get_http_client = real_client
            await client.aclose()
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(TokenDanceAuthorization).where(TokenDanceAuthorization.user_id.in_([user_id, user2_id])))
            await db.execute(delete(User).where(User.id.in_([user_id, user2_id])))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
