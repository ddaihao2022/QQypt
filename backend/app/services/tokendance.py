"""TokenDance 产品统一接入服务（替代 QBot 旧 AI 额度购买）。

职责：
1. OAuth 式 API Key 授权（Authorization Code + S256 PKCE）：生成 verifier/challenge/state，
   回调时由服务端用 code + verifier 换取 TokenDance API Key；state 一次性、10 分钟过期。
2. API Key 只以平台主密钥 AES-GCM 密文落库，接口仅返回脱敏 hint；不写日志/URL/前端存储。
3. 每个 QBot 用户连接自己的 TokenDance 账号；内置 AI 使用该 Key 调用 TokenDance 网关，
   按 TokenDance 账户余额计费，不再扣 QBot AI 额度。
4. 请求归因：OAuth `app_url` 与模型请求头 `X-App-URL` 使用同一稳定 App URL（QBOT）。
5. 恢复动作：模型调用失败时读取响应头 `TokenDance-Recovery-Action` 并持久化，
   引导用户充值 / 重新授权 / 处理周期额度；充值或周期重置后成功调用自动清除恢复状态。
6. 实时模型目录（公开）与分润价目（成员账号 Key）查询；实时失败时模型目录有静态兜底。
"""
from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret
from app.models.ai_chat import TokenDanceAuthorization, TokenDanceOAuthState
from app.services.http_pool import get_http_client

logger = logging.getLogger(__name__)

RECOVERY_ACTIONS = frozenset({"top_up_balance", "reauthorize_api_key", "api_key_quota"})
_DEFAULT_MODELS = (
    "deepseek-v4.1-flash",
    "deepseek-v4.1-flash-1214",
    "deepseek-flash-latest",
    "qwen3.8-flash",
    "glm-5",
    "kimi-k3.1-pro-highspeed",
)
_MODELS_CACHE: tuple[float, list[dict]] | None = None
_MODELS_CACHE_TTL = 600.0
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,118}$")


class TokenDanceError(Exception):
    """面向调用方的 TokenDance 接入错误；str(exc) 可安全展示给机器人主人。"""

    def __init__(self, message: str, *, code: str = "error", action: str = ""):
        super().__init__(message)
        self.code = code
        self.action = action


@dataclass
class TokenDanceChatModel:
    """内置 AI 访问 TokenDance 网关时的轻量模型描述（不落 ai_models 表）。

    字段形状与 AIModel 对齐，使 ai_gateway 的调用/试跑/流式逻辑无需分支即可使用；
    ``_tokendance_key`` 是加密后的用户授权 Key，仅在服务端内存中传给请求头构造。
    """

    code: str
    name: str
    upstream_model: str
    base_url: str
    vendor: str = "TokenDance"
    kind: str = "chat"
    enabled: bool = True
    output_weight: int = 3
    max_tokens: int = 800
    timeout_seconds: int = 60
    api_key: str = ""
    provider: str = "tokendance"
    ai_source: str = "tokendance"
    id: int | None = None
    _tokendance_key: str = ""
    _tokendance_user_id: int | None = None
    _session_id: str | None = None
    _last_recovery_action: str | None = None
    _last_http_status: int | None = None


# ---------------------------------------------------------------- OAuth PKCE


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def create_pkce() -> tuple[str, str]:
    """生成 S256 PKCE 的 ``(code_verifier, code_challenge)``；verifier 43~128 字符。"""
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _state_hash(state: str) -> str:
    return hashlib.sha256((state or "").encode("utf-8")).hexdigest()


def callback_url() -> str:
    override = (settings.TOKENDANCE_CALLBACK_URL or "").strip()
    if override:
        return override
    return f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/ai/tokendance/callback"


def _frontend_base() -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip()
    return base.rstrip("/")


def frontend_result_url(*, error: str = "") -> str:
    """OAuth 回调后跳回前端 AI 总览页；只携带固定状态码，绝不带 Key/授权码。"""
    query = {"tokendance_error": error[:40]} if error else {"tokendance": "connected"}
    return f"{_frontend_base()}/ai?{urlencode(query)}"


def build_authorize_url(code_challenge: str, callback: str) -> str:
    params = {
        "callback_url": callback,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "app_url": settings.TOKENDANCE_APP_URL,
        "key_name": settings.TOKENDANCE_APP_NAME,
    }
    return f"{settings.TOKENDANCE_AUTH_URL}?{urlencode(params)}"


async def create_authorize_url(session: AsyncSession, user_id: int) -> tuple[str, str]:
    """为当前登录用户创建一次性 PKCE state，返回 ``(授权地址, state)``。

    TokenDance 官方 OAuth 文档只保证回调带回 ``code``，不会原样回传额外的 ``state``
    查询参数。因此本实现把 state 放进 ``callback_url`` 自身的查询串（TokenDance 会在
    callback_url 上追加/合并 code/error），同时 authorize 接口还会把它写入短期
    HttpOnly SameSite=Lax Cookie，回调时二者可互为兜底。state 仍是一次性的，
    数据库只保存 SHA-256，绝不放日志。
    """
    now = datetime.utcnow()
    # 顺手清理过期 state，避免表长期堆积
    await session.execute(
        delete(TokenDanceOAuthState).where(TokenDanceOAuthState.expires_at < now)
    )
    verifier, challenge = create_pkce()
    state = secrets.token_urlsafe(32)
    callback = callback_url()
    ttl = max(60, int(settings.TOKENDANCE_OAUTH_STATE_TTL_SECONDS or 600))
    sep = "&" if "?" in callback else "?"
    callback_with_state = f"{callback}{sep}{urlencode({'state': state})}"
    session.add(
        TokenDanceOAuthState(
            state_hash=_state_hash(state),
            user_id=user_id,
            code_verifier_encrypted=encrypt_secret(verifier),
            callback_url=callback_with_state[:500],
            expires_at=now + timedelta(seconds=ttl),
            created_at=now,
        )
    )
    await session.commit()
    # state 只出现在 callback_url（以及短期 HttpOnly Cookie）中供回调带回；
    # 数据库只保存 SHA-256，不放在顶层授权参数里依赖平台透传。
    return build_authorize_url(challenge, callback_with_state), state


async def exchange_code(code: str, code_verifier: str) -> str:
    """用授权码 + PKCE verifier 换取 API Key；返回 Key（调用方必须立即加密）。"""
    try:
        resp = await get_http_client().post(
            settings.TOKENDANCE_EXCHANGE_URL,
            json={
                "code": code,
                "code_verifier": code_verifier,
                "code_challenge_method": "S256",
            },
            headers={"Content-Type": "application/json"},
            timeout=20.0,
        )
    except Exception as exc:  # noqa: BLE001 - 网络错误不把敏感细节外抛
        logger.warning("TokenDance OAuth 换 Key 网络失败：%s", type(exc).__name__)
        raise TokenDanceError("换取 TokenDance 授权失败，请重新授权", code="exchange_failed") from exc

    if resp.status_code >= 400:
        logger.warning("TokenDance OAuth 换 Key 失败 HTTP %s", resp.status_code)
        code_name = "authorization_rejected" if resp.status_code in (400, 403) else "exchange_failed"
        raise TokenDanceError("TokenDance 授权码无效或已过期，请重新授权", code=code_name)
    try:
        body = resp.json()
        key = body.get("key") if isinstance(body, dict) else None
    except ValueError as exc:
        raise TokenDanceError("TokenDance 授权响应异常，请重新授权", code="exchange_failed") from exc
    if not isinstance(key, str) or not key.strip():
        raise TokenDanceError("TokenDance 未返回有效 Key，请重新授权", code="exchange_failed")
    return key.strip()


async def handle_oauth_callback(
    session: AsyncSession,
    *,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> tuple[bool, str]:
    """处理 OAuth 回调：校验一次性 state → 换 Key → 加密保存。返回 ``(成功?, 状态码)``。"""
    if not state:
        return False, "missing_state"
    row = (
        await session.execute(
            select(TokenDanceOAuthState).where(
                TokenDanceOAuthState.state_hash == _state_hash(state)
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False, "invalid_state"
    state_id, user_id, encrypted_verifier = (
        row.id,
        row.user_id,
        row.code_verifier_encrypted,
    )
    now = datetime.utcnow()
    expired = row.expires_at < now
    # state 一次性：无论成功、拒绝还是过期，取到即删除，防重放
    await session.execute(
        delete(TokenDanceOAuthState).where(TokenDanceOAuthState.id == state_id)
    )
    await session.commit()
    if expired:
        return False, "invalid_state"
    if error:
        return False, "access_denied" if error == "access_denied" else "authorization_denied"
    if not code:
        return False, "missing_code"

    try:
        verifier = decrypt_secret(encrypted_verifier)
        api_key = await exchange_code(code, verifier)
    except TokenDanceError as exc:
        return False, exc.code
    except Exception as exc:  # noqa: BLE001
        logger.warning("TokenDance 授权回调处理异常：%s", type(exc).__name__)
        return False, "exchange_failed"

    encrypted_key = encrypt_secret(api_key)
    key_masked = mask_secret(encrypted_key)
    auth = (
        await session.execute(
            select(TokenDanceAuthorization).where(
                TokenDanceAuthorization.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if auth is None:
        auth = TokenDanceAuthorization(user_id=user_id, api_key_encrypted=encrypted_key)
        session.add(auth)
    auth.api_key_encrypted = encrypted_key
    auth.key_masked = key_masked
    auth.status = "connected"
    auth.recovery_action = ""
    auth.recovery_detail = ""
    auth.app_url = settings.TOKENDANCE_APP_URL[:300]
    auth.authorized_at = now
    auth.last_used_at = None
    auth.updated_at = now
    await session.commit()
    return True, "connected"


# ---------------------------------------------------------------- 授权状态与恢复


async def get_authorization(
    session: AsyncSession, user_id: int
) -> TokenDanceAuthorization | None:
    return (
        await session.execute(
            select(TokenDanceAuthorization).where(
                TokenDanceAuthorization.user_id == user_id
            )
        )
    ).scalar_one_or_none()


def recovery_message(action: str | None, *, model_id: str | None = None) -> str:
    value = (action or "").strip().lower()
    if value == "top_up_balance":
        return (
            "TokenDance 账户余额不足，请机器人主人前往 TokenDance 控制台充值后重试"
            "（本次失败不扣 QBot AI 额度）。"
        )
    if value == "reauthorize_api_key":
        return (
            "TokenDance 授权已失效、被禁用或已用完总额度，请在 QBot「AI 对话」"
            "重新连接 TokenDance 账号后再试。"
        )
    if value == "api_key_quota":
        return (
            "TokenDance API Key 的周期额度已用完，请等待额度重置，"
            "或在 QBot「AI 对话」重新授权 TokenDance 后再试。"
        )
    if model_id:
        return f"TokenDance 调用失败，请稍后重试或检查 TokenDance 连接状态（模型：{model_id}）。"
    return "TokenDance 调用失败，请稍后重试或检查 TokenDance 连接状态。"


def status_payload(auth: TokenDanceAuthorization | None) -> dict:
    if auth is None:
        return {
            "connected": False,
            "status": "disconnected",
            "recovery_action": None,
            "recovery_message": "",
            "recovery_detail": "",
            "needs_reauth": False,
            "key_hint": "",
            "app_url": settings.TOKENDANCE_APP_URL,
            "app_name": settings.TOKENDANCE_APP_NAME,
            "authorized_at": None,
            "last_used_at": None,
        }
    action = (auth.recovery_action or "").strip().lower() or None
    needs_reauth = action == "reauthorize_api_key"
    return {
        "connected": True,
        "status": "authorization_lost" if needs_reauth else ("action_required" if action else "connected"),
        "recovery_action": action,
        "recovery_message": recovery_message(action) if action else "",
        "recovery_detail": auth.recovery_detail or "",
        "needs_reauth": needs_reauth,
        "key_hint": auth.key_masked or "",
        "app_url": auth.app_url or settings.TOKENDANCE_APP_URL,
        "app_name": settings.TOKENDANCE_APP_NAME,
        "authorized_at": auth.authorized_at,
        "last_used_at": auth.last_used_at,
    }


async def disconnect(session: AsyncSession, user_id: int) -> bool:
    """断开本地保存的 TokenDance Key；上游 Key 可在 TokenDance 控制台另行删除。"""
    row = (
        await session.execute(
            select(TokenDanceAuthorization).where(
                TokenDanceAuthorization.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await session.delete(row)
    await session.commit()
    return True


async def record_recovery(
    session: AsyncSession,
    user_id: int,
    model,
    error_text: str,
    *,
    commit: bool = False,
) -> str:
    """把最近一次失败对应的恢复动作持久化，返回 action（无识别动作返回空串）。"""
    action = str(getattr(model, "_last_recovery_action", None) or "").strip().lower()
    http_status = getattr(model, "_last_http_status", None)
    if not action and http_status in (401, 403):
        # 没有恢复头时按错误信息判断：鉴权/禁用类失败需要重新授权
        action = "reauthorize_api_key"
    if action not in RECOVERY_ACTIONS:
        return ""
    auth = await get_authorization(session, user_id)
    if auth is None:
        return action
    auth.recovery_action = action
    auth.recovery_detail = (error_text or "")[:300]
    auth.status = "authorization_lost" if action == "reauthorize_api_key" else "action_required"
    auth.updated_at = datetime.utcnow()
    if commit:
        await session.commit()
    return action


async def mark_success(session: AsyncSession, user_id: int) -> None:
    """一次 TokenDance 调用成功后清除恢复动作并更新最近使用时间（不主动 commit）。"""
    auth = await get_authorization(session, user_id)
    if auth is None:
        return
    now = datetime.utcnow()
    auth.last_used_at = now
    if auth.recovery_action or auth.recovery_detail or auth.status != "connected":
        auth.recovery_action = ""
        auth.recovery_detail = ""
        auth.status = "connected"
        auth.updated_at = now


async def clear_topup_recovery(session: AsyncSession, user_id: int) -> bool:
    """充值订单确认 paid 后清除 top_up_balance 恢复动作（不主动 commit）。"""
    auth = await get_authorization(session, user_id)
    if auth is None or (auth.recovery_action or "").strip().lower() != "top_up_balance":
        return False
    auth.recovery_action = ""
    auth.recovery_detail = ""
    auth.status = "connected"
    auth.updated_at = datetime.utcnow()
    return True


# ---------------------------------------------------------------- 模型调用解析


def provider_of(cfg) -> str:
    """默认 TokenDance；仅内部/历史测试配置可显式使用 platform。"""
    source = (getattr(cfg, "ai_source", None) or "tokendance").strip().lower()
    return "platform" if source == "platform" else "tokendance"


def is_tokendance_model(model) -> bool:
    return getattr(model, "provider", None) == "tokendance"


def _default_model() -> str:
    value = (settings.TOKENDANCE_DEFAULT_MODEL or "").strip()
    return value if _MODEL_ID_RE.fullmatch(value) else "deepseek-v4.1-flash"


async def resolve_chat_model(session: AsyncSession, bot, cfg) -> TokenDanceChatModel:
    """解析当前机器人主人的 TokenDance 授权，返回可直接调用的模型描述。"""
    auth = await get_authorization(session, bot.user_id)
    if auth is None:
        raise TokenDanceError(
            "尚未连接 TokenDance 账号，请机器人主人在 QBot「AI 对话」中连接 TokenDance 并完成授权。",
            code="not_connected",
        )
    if (auth.recovery_action or "").strip().lower() == "reauthorize_api_key":
        raise TokenDanceError(
            recovery_message("reauthorize_api_key"),
            code="reauthorization_required",
            action="reauthorize_api_key",
        )
    requested = (getattr(cfg, "model_code", None) or "").strip()
    model_id = requested if _MODEL_ID_RE.fullmatch(requested) else _default_model()
    try:
        encrypted_key = auth.api_key_encrypted
    except Exception as exc:  # noqa: BLE001
        raise TokenDanceError("TokenDance 授权数据不可用，请重新授权。", code="not_connected") from exc
    return TokenDanceChatModel(
        code=model_id,
        name=f"TokenDance · {model_id}",
        upstream_model=model_id,
        base_url=settings.TOKENDANCE_GATEWAY_BASE_URL.rstrip("/"),
        max_tokens=int(getattr(cfg, "max_tokens", None) or 800),
        timeout_seconds=max(5, int(settings.TOKENDANCE_TIMEOUT_SECONDS or 60)),
        _tokendance_key=encrypted_key,
        _tokendance_user_id=bot.user_id,
    )


# ---------------------------------------------------------------- 模型目录与分润价目


def _filter_chat_models(raw) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        protocols = item.get("supported_protocols") or []
        if not model_id or model_id in seen:
            continue
        if "openai:chat-completions" not in protocols:
            continue
        seen.add(model_id)
        try:
            context_length = int(item.get("context_length") or 0)
        except (TypeError, ValueError):
            context_length = 0
        items.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id),
                "context_length": context_length,
                "supported_protocols": [str(p) for p in protocols if isinstance(p, str)],
            }
        )
    items.sort(key=lambda row: (row["id"] != _default_model(), row["name"].lower(), row["id"]))
    return items


def _fallback_models() -> list[dict]:
    return [
        {"id": model_id, "name": model_id, "context_length": 0, "supported_protocols": ["openai:chat-completions"]}
        for model_id in _DEFAULT_MODELS
    ]


async def list_chat_models(*, force_refresh: bool = False) -> dict:
    """获取 TokenDance 公开模型目录中支持 OpenAI Chat Completions 的模型，带 10 分钟缓存与兜底。"""
    global _MODELS_CACHE
    now = time.monotonic()
    if not force_refresh and _MODELS_CACHE is not None and now < _MODELS_CACHE[0]:
        cached = _MODELS_CACHE[1]
        return {
            "items": [dict(item) for item in cached],
            "source": "live",
            "default_model": cached[0]["id"] if cached and any(row["id"] == _default_model() for row in cached) else (cached[0]["id"] if cached else _default_model()),
            "app_url": settings.TOKENDANCE_APP_URL,
        }
    try:
        resp = await get_http_client().get(
            f"{settings.TOKENDANCE_GATEWAY_BASE_URL.rstrip('/')}/models",
            timeout=15.0,
        )
        if resp.status_code < 400:
            body = resp.json()
            items = _filter_chat_models(body.get("data") if isinstance(body, dict) else [])
            if items:
                _MODELS_CACHE = (now + _MODELS_CACHE_TTL, items)
                default_model = _default_model()
                if not any(row["id"] == default_model for row in items):
                    default_model = items[0]["id"]
                return {
                    "items": [dict(item) for item in items],
                    "source": "live",
                    "default_model": default_model,
                    "app_url": settings.TOKENDANCE_APP_URL,
                }
        logger.warning("TokenDance 模型目录接口异常 HTTP %s，使用兜底列表", getattr(resp, "status_code", "?"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("TokenDance 模型目录获取失败（%s），使用兜底列表", type(exc).__name__)

    fallback = _fallback_models()
    return {
        "items": fallback,
        "source": "fallback",
        "default_model": _default_model(),
        "app_url": settings.TOKENDANCE_APP_URL,
    }


def _pricing_url() -> str:
    app_id = settings.TOKENDANCE_APPLICATION_ID.strip()
    return f"https://tokendance.space/portal/api/v1/applications/{app_id}/profit-share/pricing"


async def fetch_profit_share_pricing(api_key: str) -> str:
    """用应用成员账号的 TokenDance Key 查询实时分润价目（Markdown 原样返回）。"""
    key = (api_key or "").strip()
    if not key:
        raise TokenDanceError("尚未配置 TokenDance 成员账号 API Key，无法查询分润价目。", code="missing_member_key")
    try:
        resp = await get_http_client().get(
            _pricing_url(),
            headers={"Authorization": f"Bearer {key}"},
            timeout=20.0,
        )
    except Exception as exc:  # noqa: BLE001
        raise TokenDanceError("查询 TokenDance 分润价目网络失败，请稍后重试。", code="pricing_failed") from exc
    if resp.status_code >= 400:
        raise TokenDanceError(
            f"查询 TokenDance 分润价目失败（HTTP {resp.status_code}），请确认使用的是应用成员账号的 API Key。",
            code="pricing_failed",
        )
    return resp.text


# ---------------------------------------------------------------- 余额不足：充值会话


def _sanitize_payment_session(raw) -> dict:
    """只返回前端充值需要的白名单字段；不返回 Key / 原始响应其他内容。"""
    if not isinstance(raw, dict):
        raise TokenDanceError("TokenDance 充值接口返回格式异常，请稍后重试。", code="topup_failed")
    session_id = str(raw.get("id") or "").strip()
    status = str(raw.get("status") or "").strip().lower()
    if not session_id or not status:
        raise TokenDanceError("TokenDance 充值接口未返回有效订单，请稍后重试。", code="topup_failed")

    def _int_or_none(value):
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    return {
        "id": session_id,
        "amount": _int_or_none(raw.get("amount")),
        "status": status,
        "payment_url": str(raw.get("payment_url") or ""),
        "alipay_url": str(raw.get("alipay_url") or ""),
        "expired_at": _int_or_none(raw.get("expired_at")),
        "created_at": _int_or_none(raw.get("created_at")),
        "paid_at": _int_or_none(raw.get("paid_at")),
    }


def _parse_payment_body(body):
    if isinstance(body, dict) and isinstance(body.get("session"), dict):
        return body["session"]
    return body


def _payment_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


async def create_topup_session(api_key: str, amount: int) -> dict:
    """余额不足时用当前用户的 TokenDance Key 创建充值会话。

    金额单位为元，只接受整数 1–100000（与 TokenDance 充值接口契约一致）。
    返回白名单字段：会话 id、金额、状态、PC 聚合码内容 payment_url、可选支付宝深链等。
    """
    key = (api_key or "").strip()
    if not key:
        raise TokenDanceError("尚未连接 TokenDance 账号，无法发起充值。", code="not_connected")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1 or amount > 100000:
        raise TokenDanceError("充值金额必须为 1–100000 元的整数。", code="invalid_amount")
    base = settings.TOKENDANCE_PAYMENT_BASE_URL.rstrip("/")
    try:
        resp = await get_http_client().post(
            f"{base}/payment/sessions",
            json={"amount": amount},
            headers=_payment_headers(key),
            timeout=20.0,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("TokenDance 创建充值会话网络失败：%s", type(exc).__name__)
        raise TokenDanceError("创建 TokenDance 充值订单网络失败，请稍后重试。", code="topup_failed") from exc
    if resp.status_code >= 400:
        if resp.status_code in (401, 403):
            raise TokenDanceError("TokenDance 授权已失效，请重新连接 TokenDance 后再充值。", code="reauthorize_required", action="reauthorize_api_key")
        logger.warning("TokenDance 创建充值会话失败 HTTP %s", resp.status_code)
        raise TokenDanceError(f"创建 TokenDance 充值订单失败（HTTP {resp.status_code}），请稍后重试。", code="topup_failed")
    try:
        body = resp.json()
    except ValueError as exc:
        raise TokenDanceError("TokenDance 充值接口返回异常，请稍后重试。", code="topup_failed") from exc
    return _sanitize_payment_session(_parse_payment_body(body))


async def get_topup_session(api_key: str, session_id: str) -> dict:
    """查询充值会话状态。调用方按文档建议约每 3 秒轮询，到账状态以 ``paid`` 为准。"""
    key = (api_key or "").strip()
    if not key:
        raise TokenDanceError("尚未连接 TokenDance 账号，无法查询充值订单。", code="not_connected")
    sid = str(session_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", sid):
        raise TokenDanceError("充值订单号格式不正确。", code="invalid_session")
    base = settings.TOKENDANCE_PAYMENT_BASE_URL.rstrip("/")
    try:
        resp = await get_http_client().get(
            f"{base}/payment/sessions/{quote(sid, safe='')}",
            headers=_payment_headers(key),
            timeout=15.0,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("TokenDance 查询充值会话网络失败：%s", type(exc).__name__)
        raise TokenDanceError("查询 TokenDance 充值结果网络失败，请稍后重试。", code="topup_status_failed") from exc
    if resp.status_code >= 400:
        if resp.status_code in (401, 403):
            raise TokenDanceError("TokenDance 授权已失效，请重新连接 TokenDance 后再查询充值。", code="reauthorize_required", action="reauthorize_api_key")
        logger.warning("TokenDance 查询充值会话失败 HTTP %s", resp.status_code)
        raise TokenDanceError(f"查询 TokenDance 充值订单失败（HTTP {resp.status_code}），请稍后重试。", code="topup_status_failed")
    try:
        body = resp.json()
    except ValueError as exc:
        raise TokenDanceError("TokenDance 充值状态接口返回异常，请稍后重试。", code="topup_status_failed") from exc
    return _sanitize_payment_session(_parse_payment_body(body))
