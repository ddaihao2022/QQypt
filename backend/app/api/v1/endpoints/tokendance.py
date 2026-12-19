"""TokenDance OAuth 授权与账号连接接口（替代 QBot AI 额度购买）。"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.db.base import get_db
from app.models.user import User
from app.services import tokendance

logger = logging.getLogger(__name__)
router = APIRouter()


class TokenDanceTopUpIn(BaseModel):
    #: 充值金额（元），TokenDance 要求整数 1–100000
    amount: int = Field(..., ge=1, le=100000)


@router.get("/ai/tokendance/status", summary="当前用户的 TokenDance 连接状态")
async def tokendance_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    auth = await tokendance.get_authorization(db, user.id)
    data = tokendance.status_payload(auth)
    data["gateway_base_url"] = settings.TOKENDANCE_GATEWAY_BASE_URL
    data["application_id"] = settings.TOKENDANCE_APPLICATION_ID
    return data


@router.post("/ai/tokendance/authorize", summary="生成 TokenDance OAuth PKCE 授权地址")
async def tokendance_authorize(
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """生成一次性 state + S256 PKCE，返回授权页地址；前端整页跳转，不在浏览器保存 Key。"""
    url, state = await tokendance.create_authorize_url(db, user.id)
    ttl = max(60, int(settings.TOKENDANCE_OAUTH_STATE_TTL_SECONDS or 600))
    # TokenDance 只回传 code；state 随 callback_url 的查询串回传，并用短期 HttpOnly
    # Cookie 兜底。Cookie 存的是随机 state（不是 API Key），回调成功后立即清除。
    response.set_cookie(
        key="td_oauth_tx",
        value=state,
        max_age=ttl,
        httponly=True,
        secure=tokendance.callback_url().lower().startswith("https://"),
        samesite="lax",
        path="/api/v1/ai/tokendance",
    )
    return {
        "authorize_url": url,
        "app_url": settings.TOKENDANCE_APP_URL,
        "key_name": settings.TOKENDANCE_APP_NAME,
        "callback_url": tokendance.callback_url(),
    }


@router.get("/ai/tokendance/callback", summary="TokenDance OAuth 回调（授权码换 Key）")
async def tokendance_callback(
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    state_cookie: str | None = Cookie(None, alias="td_oauth_tx"),
    db: AsyncSession = Depends(get_db),
):
    """TokenDance 重定向入口：服务端用 PKCE verifier 换 Key 后只重定向回前端状态页。

    回调 URL 不要求登录态（浏览器从 TokenDance 跳回），防伪靠高熵一次性 state + PKCE；
    只携带固定错误码查询参数，绝不把授权码或 API Key 暴露给前端 URL/日志。
    """
    try:
        effective_state = state or (state_cookie if isinstance(state_cookie, str) else None)
        ok, result = await tokendance.handle_oauth_callback(
            db, code=code, state=effective_state, error=error
        )
    except Exception as exc:  # noqa: BLE001 - 回调必须尽量回到前端给出可读结果
        logger.warning("TokenDance 授权回调异常：%s", type(exc).__name__)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        ok, result = False, "callback_failed"
    target = tokendance.frontend_result_url(error="" if ok else result)
    redirect = RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)
    redirect.delete_cookie(key="td_oauth_tx", path="/api/v1/ai/tokendance")
    return redirect


@router.delete("/ai/tokendance", summary="断开 TokenDance 授权连接")
async def tokendance_disconnect(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    removed = await tokendance.disconnect(db, user.id)
    return {
        "ok": True,
        "was_connected": removed,
        "message": "已断开本地保存的 TokenDance 授权；如需彻底作废，请在 TokenDance 控制台删除对应 API Key。",
    }


@router.get("/ai/tokendance/models", summary="TokenDance 可用对话模型目录")
async def tokendance_models(
    force_refresh: bool = Query(False),
    user: User = Depends(get_current_user),
):
    return await tokendance.list_chat_models(force_refresh=force_refresh)


@router.get("/ai/tokendance/pricing", summary="查询 TokenDance 实时分润价目（Markdown）")
async def tokendance_pricing(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """优先使用平台配置的应用成员账号 Key，否则使用当前用户已连接的 Key。"""
    key = (settings.TOKENDANCE_MEMBER_API_KEY or "").strip()
    source = "member_key"
    if not key:
        auth = await tokendance.get_authorization(db, user.id)
        if auth is None or (auth.recovery_action or "").strip().lower() == "reauthorize_api_key":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请先连接 TokenDance 账号，或由管理员配置 TOKENDANCE_MEMBER_API_KEY 后再查询分润价目",
            )
        try:
            key = decrypt_secret(auth.api_key_encrypted)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TokenDance 授权数据不可用，请重新连接",
            ) from exc
        source = "connected_user_key"
    try:
        markdown = await tokendance.fetch_profit_share_pricing(key)
    except tokendance.TokenDanceError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    return {
        "markdown": markdown,
        "application_id": settings.TOKENDANCE_APPLICATION_ID,
        "app_url": settings.TOKENDANCE_APP_URL,
        "source": source,
    }


async def _topup_key_and_auth(db: AsyncSession, user_id: int):
    auth = await tokendance.get_authorization(db, user_id)
    if auth is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先连接 TokenDance 账号，再发起充值。",
        )
    if (auth.recovery_action or "").strip().lower() == "reauthorize_api_key":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="TokenDance 授权已失效，请先重新连接 TokenDance 账号。",
        )
    try:
        key = decrypt_secret(auth.api_key_encrypted)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="TokenDance 授权数据不可用，请重新连接。",
        ) from exc
    if not key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="TokenDance 授权数据不可用，请重新连接。",
        )
    return key, auth


async def _mark_topup_reauth(db: AsyncSession, auth) -> None:
    """TokenDance 充值接口返回 401/403：标记需要重新授权并提交。"""
    auth.recovery_action = "reauthorize_api_key"
    auth.status = "authorization_lost"
    auth.recovery_detail = "TokenDance 充值接口返回授权失效"
    auth.updated_at = datetime.utcnow()
    await db.commit()


@router.post("/ai/tokendance/topup/sessions", summary="创建 TokenDance 充值会话（余额不足时唤起充值）")
async def tokendance_topup_create(
    payload: TokenDanceTopUpIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按用户当前 TokenDance Key 在其账户下创建充值订单。

    返回 PC 聚合码内容 payment_url、可选支付宝深链 alipay_url、订单 id/status/expired_at。
    前端 PC 将 payment_url 渲染为二维码；移动端只展示支付宝按钮，不把 payment_url 当地址打开。
    """
    key, auth = await _topup_key_and_auth(db, user.id)
    try:
        return await tokendance.create_topup_session(key, payload.amount)
    except tokendance.TokenDanceError as exc:
        if exc.code == "reauthorize_required":
            await _mark_topup_reauth(db, auth)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        if exc.code == "invalid_amount":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/ai/tokendance/topup/sessions/{session_id}", summary="查询 TokenDance 充值会话状态")
async def tokendance_topup_status(
    session_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询充值结果；只有 status=paid 才视为到账并清除 top_up_balance 恢复状态。"""
    key, auth = await _topup_key_and_auth(db, user.id)
    try:
        data = await tokendance.get_topup_session(key, session_id)
    except tokendance.TokenDanceError as exc:
        if exc.code == "reauthorize_required":
            await _mark_topup_reauth(db, auth)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        if exc.code == "invalid_session":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    cleared = False
    if data.get("status") == "paid":
        cleared = await tokendance.clear_topup_recovery(db, user.id)
        if cleared:
            await db.commit()
    return {**data, "recovery_cleared": cleared}
