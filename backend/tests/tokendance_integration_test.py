"""TokenDance 产品接入自测（替代 QBot 旧 AI 额度购买）。

覆盖：
1. S256 PKCE、OAuth 授权 URL（callback_url / app_url / key_name=QBOT）；
2. 一次性 state + 回调换 Key、服务端加密落库、脱敏 hint、拒绝授权与重放防护；
3. TokenDance 网关请求：X-App-URL 归因、X-Session-ID、Bearer 用户 Key、模型 ID；
4. TokenDance-Recovery-Action：余额不足/重新授权/周期额度，恢复后成功自动清除；
5. 内置 AI 默认 TokenDance 模式：用户无 QBot 额度也能回答，不扣旧额度且 cost_tokens=0；
6. 预览/流式试跑/流式回答的 TokenDance 路径；
7. 旧 AI 额度包购买接口已停用（列表为空、购买 410）；
8. 模型目录过滤与缓存、分润价目接口使用成员 Key / 已连接用户 Key。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import HTTPException, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select

from app.api.v1.endpoints import ai_chat as ai_api
from app.api.v1.endpoints import tokendance as td_api
from app.core.config import settings
from app.core.crypto import decrypt_secret, is_encrypted
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AIUsageLog,
    BotAIConfig,
    TokenDanceAuthorization,
    TokenDanceOAuthState,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.ai_chat import AIBotConfigIn, AIPackBuyIn
from app.services import ai_gateway, tokendance
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
USER_KEY = "td_user_secret_key_ABCDEF1234567890"
NEW_KEY = "td_reauth_new_key_0987654321"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def make_msg(bot_id: int, event_id: str, content: str = "套餐多少钱") -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=event_id,
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-{event_id}",
        group_openid="group-td",
        user_openid="user-td",
        author_name="tester",
        raw={},
    )


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "ai_source" in ddl:
            print(f"[迁移] {ddl}")

    real_public = settings.PUBLIC_BASE_URL
    real_front = settings.FRONTEND_BASE_URL
    real_callback = settings.TOKENDANCE_CALLBACK_URL
    real_app_url = settings.TOKENDANCE_APP_URL
    real_app_name = settings.TOKENDANCE_APP_NAME
    real_member = settings.TOKENDANCE_MEMBER_API_KEY
    real_purchase = settings.AI_CREDIT_PURCHASE_ENABLED
    real_exchange = tokendance.exchange_code
    real_gw_client = ai_gateway.get_http_client
    real_td_client = tokendance.get_http_client
    real_resolve = tokendance.resolve_chat_model
    real_ttl = settings.TOKENDANCE_OAUTH_STATE_TTL_SECONDS

    settings.PUBLIC_BASE_URL = "https://qbot.example.test"
    settings.FRONTEND_BASE_URL = ""
    settings.TOKENDANCE_CALLBACK_URL = ""
    settings.TOKENDANCE_APP_URL = "https://qbot.example.test/"
    settings.TOKENDANCE_APP_NAME = "QBOT"
    settings.TOKENDANCE_MEMBER_API_KEY = ""
    settings.AI_CREDIT_PURCHASE_ENABLED = False
    settings.TOKENDANCE_OAUTH_STATE_TTL_SECONDS = 600
    tokendance._MODELS_CACHE = None

    print("\n[1] PKCE、OAuth 授权地址与回调配置")
    verifier, challenge = tokendance.create_pkce()
    expected_challenge = tokendance._b64url(hashlib.sha256(verifier.encode()).digest())
    check("code_verifier 长度在 43~128 且字符集合法", 43 <= len(verifier) <= 128 and re.fullmatch(r"[A-Za-z0-9\-._~]+", verifier) is not None, f"len={len(verifier)}")
    check("code_challenge = base64url(SHA256(verifier))", challenge == expected_challenge and "=" not in challenge)
    auth_url = tokendance.build_authorize_url(challenge, "https://qbot.example.test/api/v1/ai/tokendance/callback")
    parsed = urlparse(auth_url)
    qs = parse_qs(parsed.query)
    check("授权地址指向 TokenDance /auth", parsed.scheme == "https" and parsed.netloc == "tokendance.space" and parsed.path == "/auth", auth_url[:70])
    check("携带 callback_url / code_challenge / S256", qs.get("callback_url") == ["https://qbot.example.test/api/v1/ai/tokendance/callback"] and qs.get("code_challenge") == [challenge] and qs.get("code_challenge_method") == ["S256"], str(qs))
    check("携带 app_url 与 key_name=QBOT 归因", qs.get("app_url") == ["https://qbot.example.test/"] and qs.get("key_name") == ["QBOT"], str(qs))
    check("默认回调地址由 PUBLIC_BASE_URL 推导", tokendance.callback_url() == "https://qbot.example.test/api/v1/ai/tokendance/callback", tokendance.callback_url())

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    async with AsyncSessionLocal() as db:
        user = User(username=f"td_{tag}", email=f"td_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
        db.add(user)
        await db.flush()
        user_id = user.id
        bot = Bot(user_id=user.id, bot_appid=f"td_{tag}", bot_secret="enc:test", bot_name="TokenDance 测试机")
        db.add(bot)
        await db.flush()
        bot_id = bot.id
        cfg = BotAIConfig(
            bot_id=bot.id, enabled=True, model_code="deepseek-v4.1-flash",
            system_prompt="你是客服助手", context_turns=0, per_bot_minute=0, per_user_daily=0,
        )
        db.add(cfg)
        await db.commit()
        await db.refresh(cfg)
        try:
            check("BotAIConfig 默认 AI 来源为 tokendance", cfg.ai_source == "tokendance", str(cfg.ai_source))
            check("接口入参默认 ai_source=tokendance", AIBotConfigIn().ai_source == "tokendance")

            print("\n[2] OAuth 授权发起、回调换 Key、加密存储、一次性 state")
            status0 = await td_api.tokendance_status(user=user, db=db)
            check("未连接时状态 disconnected", status0["connected"] is False and status0["status"] == "disconnected")
            authz_resp = Response()
            authz = await td_api.tokendance_authorize(authz_resp, user=user, db=db)
            parsed = urlparse(authz["authorize_url"])
            qs = parse_qs(parsed.query)
            callback_param = qs["callback_url"][0]
            callback_qs = parse_qs(urlparse(callback_param).query)
            state = callback_qs["state"][0]
            challenge_1 = qs["code_challenge"][0]
            check("authorize 接口返回的 callback_url 自带一次性 state", bool(state) and qs.get("key_name") == ["QBOT"] and qs.get("app_url") == ["https://qbot.example.test/"])
            check("state 不依赖 TokenDance 透传顶层未知参数", "state" not in qs and callback_param.startswith("https://qbot.example.test/api/v1/ai/tokendance/callback?state="), callback_param)
            authz_cookie = authz_resp.headers.get("set-cookie", "")
            check("authorize 同时下发 HttpOnly/Lax/Secure 短期 state Cookie 兜底", state in authz_cookie and "httponly" in authz_cookie.lower() and "samesite=lax" in authz_cookie.lower() and "secure" in authz_cookie.lower() and "path=/api/v1/ai/tokendance" in authz_cookie.lower(), authz_cookie[:120])
            st_rows = (await db.execute(select(TokenDanceOAuthState).where(TokenDanceOAuthState.user_id == user.id))).scalars().all()
            check("state 只存 SHA-256，不存原文", len(st_rows) == 1 and st_rows[0].state_hash == hashlib.sha256(state.encode()).hexdigest() and st_rows[0].state_hash != state)
            check("持久化的 callback_url 带 state 且无 API Key", st_rows[0].callback_url == callback_param and USER_KEY not in st_rows[0].callback_url)
            ver_plain = decrypt_secret(st_rows[0].code_verifier_encrypted)
            check("code_verifier 服务端加密保存且匹配 challenge", is_encrypted(st_rows[0].code_verifier_encrypted) and verifier != ver_plain and tokendance._b64url(hashlib.sha256(ver_plain.encode()).digest()) == challenge_1)

            captured_exchange: list[tuple[str, str]] = []

            async def fake_exchange(code: str, code_verifier: str) -> str:
                captured_exchange.append((code, code_verifier))
                return USER_KEY

            tokendance.exchange_code = fake_exchange
            resp = await td_api.tokendance_callback(code="oauth-code-1", state=state, error=None, db=db)
            check("回调返回 302 到前端 AI 页成功态", isinstance(resp, RedirectResponse) and resp.status_code == 302 and resp.headers["location"].endswith("/ai?tokendance=connected"), str(getattr(resp, "headers", {}).get("location")))
            check("回调用 code + 对应 verifier 交换一次", captured_exchange == [("oauth-code-1", ver_plain)], str(len(captured_exchange)))
            check("回调重定向 URL 不泄露 Key 或授权码", USER_KEY not in resp.headers["location"] and "oauth-code-1" not in resp.headers["location"])
            auth = await tokendance.get_authorization(db, user.id)
            check("授权记录落库且 Key 是 AES-GCM 密文", auth is not None and is_encrypted(auth.api_key_encrypted) and USER_KEY not in auth.api_key_encrypted and decrypt_secret(auth.api_key_encrypted) == USER_KEY)
            check("只保存脱敏提示，不含完整 Key", auth.key_masked and USER_KEY not in auth.key_masked and auth.key_masked != USER_KEY, auth.key_masked)
            check("授权记录 app_url 与默认连接状态正确", auth.app_url == "https://qbot.example.test/" and auth.status == "connected" and auth.recovery_action == "")
            check("一次性 state 回调后已删除", (await db.execute(select(TokenDanceOAuthState).where(TokenDanceOAuthState.user_id == user.id))).scalars().all() == [])
            before_n = len(captured_exchange)
            replay = await td_api.tokendance_callback(code="oauth-code-1", state=state, error=None, db=db)
            check("同一 state 重放被拒绝且不再换 Key", replay.headers["location"].endswith("/ai?tokendance_error=invalid_state") and len(captured_exchange) == before_n, replay.headers["location"])
            # 用户拒绝授权
            authz2_resp = Response()
            authz2 = await td_api.tokendance_authorize(authz2_resp, user=user, db=db)
            callback2 = parse_qs(urlparse(authz2["authorize_url"]).query)["callback_url"][0]
            state2 = parse_qs(urlparse(callback2).query)["state"][0]
            # 复现生产实际回调：TokenDance 只回传 ?code=...，不返回顶层 state；
            # 这里模拟没有 query state 时用 authorize 下发的 Cookie 取回事务。
            denied = await td_api.tokendance_callback(code=None, state=None, error="access_denied", state_cookie=state2, db=db)
            check("仅靠 Cookie 兜底也能完成回调并回前端 access_denied 消耗 state", denied.headers["location"].endswith("/ai?tokendance_error=access_denied") and len(captured_exchange) == before_n and "td_oauth_tx" in denied.headers.get("set-cookie", ""), denied.headers["location"])
            check("拒绝授权不会破坏已连接 Key", (await tokendance.get_authorization(db, user.id)).key_masked == auth.key_masked)

            print("\n[3] OAuth 换 Key 失败/异常路径")
            tokendance.exchange_code = real_exchange
            # 不实际访问外网：用假 client 覆盖运气不佳的网络分支
            class FailResponse:
                status_code = 403
                text = '{"error":"invalid_grant"}'
                def json(self):
                    return {"error": "invalid_grant"}
            class FailClient:
                async def post(self, *args, **kwargs):
                    return FailResponse()
            tokendance.get_http_client = lambda: FailClient()
            err = None
            try:
                await tokendance.exchange_code("bad-code", "v" * 43)
            except tokendance.TokenDanceError as exc:
                err = exc
            check("交换接口 403 映射为授权被拒且不外泄敏感信息", err is not None and err.code == "authorization_rejected" and "bad-code" not in str(err))
            tokendance.exchange_code = fake_exchange

            print("\n[4] TokenDance 网关请求头、归因、模型与会话标识")
            mock_requests: list[httpx.Request] = []
            mock_mode = {"chat": "ok"}

            def handler(request: httpx.Request) -> httpx.Response:
                mock_requests.append(request)
                path = request.url.path
                if path.endswith("/chat/completions"):
                    body = json.loads(request.content.decode("utf-8"))
                    if mock_mode["chat"] == "topup":
                        return httpx.Response(402, headers={"TokenDance-Recovery-Action": "top_up_balance"}, json={"error": {"message": "insufficient balance"}})
                    if mock_mode["chat"] == "reauth":
                        return httpx.Response(401, headers={"TokenDance-Recovery-Action": "reauthorize_api_key"}, json={"error": {"message": "invalid key"}})
                    if mock_mode["chat"] == "quota":
                        return httpx.Response(429, headers={"TokenDance-Recovery-Action": "api_key_quota"}, json={"error": {"message": "quota exceeded"}})
                    text = "套餐有四个档位。"
                    if body.get("stream"):
                        chunk = {"choices": [{"delta": {"content": text}}]}
                        usage = {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 18}}
                        sse = f"data: {json.dumps(chunk, ensure_ascii=False)}\n\ndata: {json.dumps(usage)}\n\ndata: [DONE]\n\n"
                        return httpx.Response(200, content=sse.encode("utf-8"), headers={"content-type": "text/event-stream"})
                    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 120, "completion_tokens": 18}})
                if path.endswith("/models"):
                    return httpx.Response(200, json={"data": [
                        {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "context_length": 128000, "supported_protocols": ["openai:chat-completions"]},
                        {"id": "glm-5", "name": "GLM 5", "context_length": 200000, "supported_protocols": ["openai:chat-completions"]},
                        {"id": "image-only", "name": "Image Only", "context_length": 0, "supported_protocols": ["openai:image-generations"]},
                    ]})
                if "profit-share/pricing" in path:
                    return httpx.Response(200, text="# 分润价目\n\n平台标准价以 TokenDance 模型页为准。")
                return httpx.Response(404, json={"error": "not found"})

            mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
            ai_gateway.get_http_client = lambda: mock_client
            tokendance.get_http_client = lambda: mock_client
            td_model = await tokendance.resolve_chat_model(db, bot, cfg)
            check("解析为 TokenDance 模型描述", tokendance.is_tokendance_model(td_model) and td_model.provider == "tokendance" and td_model.upstream_model == "deepseek-v4.1-flash" and td_model.base_url.endswith("/gateway/v1"))
            check("模型描述只持有密文 Key", is_encrypted(td_model._tokendance_key) and USER_KEY not in td_model._tokendance_key)
            td_model._session_id = "6:group:user-td"
            ok, text, tin, tout = await ai_gateway._complete(td_model, [{"role": "user", "content": "套餐多少钱"}], cfg)
            req = mock_requests[-1]
            check("非流式 TokenDance 调用成功并解析 usage", ok is True and text == "套餐有四个档位。" and tin == 120 and tout == 18, f"{ok}/{text}/{tin}/{tout}")
            check("请求使用用户 Key", req.headers.get("authorization") == f"Bearer {USER_KEY}")
            check("请求带 X-App-URL 归因且不用旧 X-Site-URL", req.headers.get("x-app-url") == "https://qbot.example.test/" and "x-site-url" not in req.headers)
            check("请求带 X-Session-ID 便于会话粘滞/缓存", req.headers.get("x-session-id") == "6:group:user-td")
            check("请求体使用 TokenDance 模型 ID 且不带应用定价请求头", json.loads(req.content)["model"] == "deepseek-v4.1-flash" and not any("pricing" in k.lower() for k in req.headers.keys()), str(dict(req.headers)))

            # 流式
            td_model._last_recovery_action = None
            stream_events = [event async for event in ai_gateway.stream_complete(td_model, [{"role": "user", "content": "套餐多少钱"}], cfg)]
            sreq = mock_requests[-1]
            check("流式 TokenDance 调用带同样的归因/会话头", sreq.headers.get("x-app-url") == "https://qbot.example.test/" and sreq.headers.get("x-session-id") == "6:group:user-td" and sreq.headers.get("authorization") == f"Bearer {USER_KEY}")
            check("流式 SSE 正确产出 delta + done", any(k == "delta" and d == "套餐有四个档位。" for k, d in stream_events) and any(k == "done" and d[0] == 120 and d[1] == 18 for k, d in stream_events), str(stream_events))

            mock_mode["chat"] = "topup"
            ok_fail, err_text, _, _ = await ai_gateway._complete(td_model, [{"role": "user", "content": "套餐多少钱"}], cfg)
            check("402 余额不足读取 TokenDance-Recovery-Action", ok_fail is False and td_model._last_http_status == 402 and td_model._last_recovery_action == "top_up_balance", f"{td_model._last_http_status}/{td_model._last_recovery_action}")

            print("\n[5] 内置 AI 默认 TokenDance：无 QBot 额度可回答、不扣旧额度、恢复动作闭环")
            mock_mode["chat"] = "ok"
            # 新用户没有 AICreditAccount，也没有任何平台对话模型（仅此 TokenDance 授权）
            r1 = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-1"))
            await db.flush()
            log1 = (await db.execute(select(AIUsageLog).where(AIUsageLog.event_id == f"evt-td-{stamp}-1"))).scalar_one()
            check("TokenDance 回答成功且默认走 tokendance", r1 is not None and r1[1] == "套餐有四个档位。", str(r1))
            check("TokenDance 调用记录真实 usage 但不扣 QBot 额度（cost=0）", log1.ok is True and log1.tokens_in == 120 and log1.tokens_out == 18 and log1.cost_tokens == 0 and log1.model_code == "deepseek-v4.1-flash", f"{log1.ok}/{log1.tokens_in}/{log1.tokens_out}/{log1.cost_tokens}")
            check("未开户 QBot AI 额度、未写额度流水", (await db.execute(select(AICreditAccount).where(AICreditAccount.user_id == user.id))).scalar_one_or_none() is None and (await db.execute(select(AICreditLog).where(AICreditLog.user_id == user.id))).scalars().all() == [])
            check("正式回答请求带会话粘滞 ID 与用户 Key", mock_requests[-1].headers.get("x-session-id") == f"{bot.id}:group:user-td" and mock_requests[-1].headers.get("authorization") == f"Bearer {USER_KEY}")
            auth = await tokendance.get_authorization(db, user.id)
            await db.refresh(auth)
            check("成功调用后记录最近使用时间、无恢复动作", auth.last_used_at is not None and auth.recovery_action == "")

            mock_mode["chat"] = "topup"
            before_req = len(mock_requests)
            r_fail = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-2"))
            await db.flush()
            log_fail = (await db.execute(select(AIUsageLog).where(AIUsageLog.event_id == f"evt-td-{stamp}-2"))).scalar_one()
            await db.refresh(auth)
            check("余额不足向用户返回充值引导", r_fail is not None and "余额不足" in r_fail[1] and "TokenDance" in r_fail[1], str(r_fail))
            check("恢复动作 top_up_balance 持久化并写失败日志", auth.recovery_action == "top_up_balance" and log_fail.ok is False and log_fail.cost_tokens == 0 and "TokenDance[top_up_balance]" in (log_fail.error or ""), f"{auth.recovery_action}/{log_fail.error}")
            status_topup = await td_api.tokendance_status(user=user, db=db)
            check("状态接口向控制台暴露 action_required 与引导", status_topup["status"] == "action_required" and status_topup["recovery_action"] == "top_up_balance" and "充值" in status_topup["recovery_message"], str(status_topup)[:180])

            # 用户去 TokenDance 充值后重试成功：自动清除恢复状态
            mock_mode["chat"] = "ok"
            r_ok2 = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-3"))
            await db.flush()
            await db.refresh(auth)
            check("充值后重试成功并自动清除 top_up_balance", r_ok2 is not None and r_ok2[1] == "套餐有四个档位。" and auth.recovery_action == "" and auth.status == "connected", f"{auth.recovery_action}/{auth.status}")

            # 重新授权动作：记录后下一次调用直接拦截，不再打上游
            mock_mode["chat"] = "reauth"
            r_reauth = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-4"))
            await db.flush()
            await db.refresh(auth)
            check("401/reauthorize 动作返回重新连接引导", r_reauth is not None and "重新连接 TokenDance" in r_reauth[1] and auth.recovery_action == "reauthorize_api_key", str(r_reauth))
            before_req = len(mock_requests)
            r_blocked = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-5"))
            await db.flush()
            log_blocked = (await db.execute(select(AIUsageLog).where(AIUsageLog.event_id == f"evt-td-{stamp}-5"))).scalar_one()
            check("需重新授权时拦截上游调用并记零成本失败日志", len(mock_requests) == before_req and r_blocked is not None and "重新连接" in r_blocked[1] and log_blocked.ok is False and "TokenDance:reauthorization_required" in (log_blocked.error or ""), f"req+{len(mock_requests)-before_req} log={log_blocked.error}")

            # 重新授权成功：新 Key 覆盖旧密文并清除恢复动作
            captured_exchange.clear()
            async def fake_exchange_new(code: str, code_verifier: str) -> str:
                captured_exchange.append((code, code_verifier))
                return NEW_KEY
            tokendance.exchange_code = fake_exchange_new
            authz3 = await td_api.tokendance_authorize(Response(), user=user, db=db)
            callback3 = parse_qs(urlparse(authz3["authorize_url"]).query)["callback_url"][0]
            state3 = parse_qs(urlparse(callback3).query)["state"][0]
            again = await td_api.tokendance_callback(code="oauth-code-new", state=state3, error=None, db=db)
            auth = await tokendance.get_authorization(db, user.id)
            await db.refresh(auth)
            check("重新授权覆盖 Key 并清除恢复动作", again.headers["location"].endswith("/ai?tokendance=connected") and decrypt_secret(auth.api_key_encrypted) == NEW_KEY and auth.recovery_action == "" and auth.status == "connected" and NEW_KEY not in auth.key_masked)
            mock_mode["chat"] = "ok"
            r_new = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-6"))
            await db.flush()
            check("重新授权后用新 Key 恢复回答", r_new is not None and r_new[1] == "套餐有四个档位。" and mock_requests[-1].headers.get("authorization") == f"Bearer {NEW_KEY}")

            # 周期额度恢复动作
            mock_mode["chat"] = "quota"
            r_quota = await ai_gateway.answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-7"))
            await db.flush()
            await db.refresh(auth)
            check("429/api_key_quota 提示等待周期额度或重新授权", r_quota is not None and "周期额度" in r_quota[1] and auth.recovery_action == "api_key_quota", f"{r_quota} / {auth.recovery_action}")
            mock_mode["chat"] = "ok"

            print("\n[6] 试跑 preview / 流式试跑 / 流式回答的 TokenDance 路径")
            prev = await ai_gateway.preview(db, bot, "套餐多少钱")
            check("preview 返回 provider=tokendance、无 QBot 额度消耗", prev.get("ok") is True and prev.get("provider") == "tokendance" and prev.get("cost_tokens") == 0 and prev.get("tokens_in") == 120, str({k: prev.get(k) for k in ("ok", "provider", "cost_tokens", "tokens_in")}))
            prev_events = [e async for e in ai_gateway.stream_preview(db, bot, "套餐多少钱")]
            meta = next((d for k, d in prev_events if k == "meta"), None)
            done_evt = next((d for k, d in prev_events if k == "done"), None)
            check("stream_preview 的 meta 带 provider 且完成", meta is not None and meta.get("provider") == "tokendance" and done_evt is not None and done_evt[2] == "套餐有四个档位。", str(meta))

            # 流式正式回答（c2c 场景）
            stream_events2 = []
            async for kind, data in ai_gateway.stream_answer(db, bot, make_msg(bot.id, f"evt-td-{stamp}-8")):
                stream_events2.append((kind, data))
            await db.flush()
            log_stream = (await db.execute(select(AIUsageLog).where(AIUsageLog.event_id == f"evt-td-{stamp}-8"))).scalar_one()
            check("流式回答 TokenDance 正常产出 delta/done", any(k == "delta" for k, _ in stream_events2) and any(k == "done" and d[0] == 120 for k, d in stream_events2), str(stream_events2)[:180])
            check("流式正式回答同样不扣额度（cost=0）并记录 usage", log_stream.ok is True and log_stream.streamed is True and log_stream.tokens_in == 120 and log_stream.tokens_out == 18 and log_stream.cost_tokens == 0, f"{log_stream.ok}/{log_stream.tokens_in}/{log_stream.cost_tokens}")

            # 未连接的另一个用户：保存配置被拒；连接后无需平台模型即可保存
            other = User(username=f"td2_{tag}", email=f"td2_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
            db.add(other)
            await db.flush()
            other_id = other.id
            bot2 = Bot(user_id=other.id, bot_appid=f"td2_{tag}", bot_secret="enc:test", bot_name="未连接测试机")
            db.add(bot2)
            await db.flush()
            bot2_id = bot2.id
            raised = None
            try:
                await ai_api.save_bot_ai(
                    bot_id=bot2.id,
                    payload=AIBotConfigIn(enabled=True, model_code=None, ai_source="tokendance", system_prompt="hi"),
                    user=other, db=db,
                )
            except HTTPException as exc:
                raised = exc
            check("未连接 TokenDance 时保存启用配置返回 400 引导", raised is not None and raised.status_code == 400 and "连接 TokenDance" in str(raised.detail), str(raised and raised.detail))

            print("\n[7] 旧 AI 额度购买已停用；TokenDance 模型目录与分润价目")
            packs = await ai_api.list_packs(user=user, db=db)
            check("旧额度包目录返回空（不再售卖）", packs == [], str(packs))
            gone = None
            try:
                await ai_api.buy_pack(pack_id=1, payload=AIPackBuyIn(quantity=1, channel="alipay"), request=None, user=user, db=db)
            except HTTPException as exc:
                gone = exc
            check("旧额度包购买接口返回 410 并引导 TokenDance", gone is not None and gone.status_code == 410 and "TokenDance" in str(gone.detail), str(gone and gone.detail))

            models = await td_api.tokendance_models(force_refresh=True, user=user)
            check("模型目录只保留支持 chat-completions 的模型", models["source"] == "live" and models["default_model"] == "deepseek-v4.1-flash" and [m["id"] for m in models["items"]] == ["deepseek-v4.1-flash", "glm-5"], str(models))
            check("模型目录返回归因 App URL", models["app_url"] == "https://qbot.example.test/")
            cached_models = await td_api.tokendance_models(force_refresh=False, user=user)
            check("模型目录再次请求走 10 分钟缓存", cached_models["items"] == models["items"] and cached_models["source"] == "live")
            check("发送 TokenDance 公开模型目录请求", any(r.url.path.endswith("/gateway/v1/models") for r in mock_requests))

            pricing = await td_api.tokendance_pricing(user=user, db=db)
            preq = mock_requests[-1]
            check("分润价目使用已连接用户 Key 查询并原样返回 Markdown", pricing["source"] == "connected_user_key" and "分润价目" in pricing["markdown"] and preq.headers.get("authorization") == f"Bearer {NEW_KEY}" and "profit-share/pricing" in str(preq.url) and preq.url.path.endswith(f"/applications/{settings.TOKENDANCE_APPLICATION_ID}/profit-share/pricing"), str(pricing)[:120])
            settings.TOKENDANCE_MEMBER_API_KEY = "td_member_account_key"
            pricing2 = await td_api.tokendance_pricing(user=user, db=db)
            check("配置成员账号 Key 时优先使用成员 Key", pricing2["source"] == "member_key" and mock_requests[-1].headers.get("authorization") == "Bearer td_member_account_key")
            settings.TOKENDANCE_MEMBER_API_KEY = ""

            print("\n[8] 断开连接后的状态与保存配置")
            disc = await td_api.tokendance_disconnect(user=user, db=db)
            status_disc = await td_api.tokendance_status(user=user, db=db)
            raised2 = None
            try:
                await ai_api.save_bot_ai(
                    bot_id=bot.id,
                    payload=AIBotConfigIn(enabled=True, model_code="deepseek-v4.1-flash", ai_source="tokendance", system_prompt="hi"),
                    user=user, db=db,
                )
            except HTTPException as exc:
                raised2 = exc
            check("断开后本地授权删除、状态 disconnected", disc["was_connected"] is True and status_disc["connected"] is False)
            check("断开后启用 TokenDance 配置被 400 拒绝", raised2 is not None and raised2.status_code == 400)
        finally:
            settings.PUBLIC_BASE_URL = real_public
            settings.FRONTEND_BASE_URL = real_front
            settings.TOKENDANCE_CALLBACK_URL = real_callback
            settings.TOKENDANCE_APP_URL = real_app_url
            settings.TOKENDANCE_APP_NAME = real_app_name
            settings.TOKENDANCE_MEMBER_API_KEY = real_member
            settings.AI_CREDIT_PURCHASE_ENABLED = real_purchase
            settings.TOKENDANCE_OAUTH_STATE_TTL_SECONDS = real_ttl
            tokendance.exchange_code = real_exchange
            ai_gateway.get_http_client = real_gw_client
            tokendance.get_http_client = real_td_client
            tokendance.resolve_chat_model = real_resolve
            tokendance._MODELS_CACHE = None
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user_id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user_id))
            await db.execute(delete(AICreditAccount).where(AICreditAccount.user_id == user_id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id.in_([bot_id, bot2_id])))
            await db.execute(delete(Bot).where(Bot.id.in_([bot_id, bot2_id])))
            await db.execute(delete(User).where(User.id.in_([user_id, other_id])))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
