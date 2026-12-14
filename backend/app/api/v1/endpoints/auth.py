"""账号：注册、登录、邮箱绑定、找回密码。

安全约定（都在这里落地，别在别处再写一套）：

1. **极验**：登录 / 注册 / 找回密码在严格模式下都要过极验 v4 二次校验；
   服务端校验不通过一律拒绝，极验自身不可用时也拒绝（不放行）。
2. **邮箱**：严格模式下注册必须带邮箱 + 验证码；登录时未验证邮箱的账号被拦下，
   并返回 ``{"code": "EMAIL_NOT_VERIFIED"}`` 让前端弹「补绑邮箱」。
3. **登录风控**：同一用户名 / IP 在窗口内失败达到阈值，直接 429。
4. **重置密码**：令牌只存 sha256；邮件通过 163 SMTP 发出；严格模式下先过极验。
5. **邮箱不可直接改**：必须走 ``/auth/bind-email`` 且验证码通过，
   否则拿到 token 的人就能顺手把账号邮箱换掉、再走找回密码接管账号。
"""
import hashlib
import logging
import re
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select, update

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash, verify_password
from app.core.audit import record_login
from app.db.base import get_db
from app.models.audit import LoginLog
from app.models.password_reset import RESET_TOKEN_TTL_MINUTES, PasswordReset
from app.models.user import User, UserRole
from app.schemas.auth import (
    BindEmailIn,
    EmailCodeIn,
    EmailCodeOut,
    ForgotPasswordIn,
    ForgotPasswordOut,
    ResetPasswordIn,
    SecurityConfigOut,
    Token,
    UserLogin,
    UserRegister,
    UserInfo,
)
from app.services import captcha as captcha_service
from app.services import email_codes, mail_templates
from app.services.mailer import send_mail, smtp_configured
from app.api.deps import get_current_user

router = APIRouter()
logger = logging.getLogger(__name__)

# 中性提示：无论账号是否真实存在，都回同一句话，避免被用来探测注册情况
RESET_NEUTRAL_MESSAGE = "如果该账号存在，我们已发送重置邮件"


# ---------------------------------------------------------------- 小工具


def _client_ip(request: Request | None) -> str | None:
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()[:50]
    return request.client.host[:50] if request.client else None


def _error(status_code: int, code: str, message: str) -> HTTPException:
    """统一的机器可读错误：前端据 code 决定弹什么。"""
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def _guard_captcha(payload, request: Request | None) -> None:
    """严格模式下必须过极验；宽松模式（本机调试）直接跳过。"""
    if not settings.strict_auth or not captcha_service.enabled():
        return
    data = payload.model_dump() if payload is not None else None
    ok, reason = await captcha_service.verify(data, ip=_client_ip(request))
    if not ok:
        raise _error(status.HTTP_400_BAD_REQUEST, "CAPTCHA_FAILED", f"验证码未通过：{reason}")


def _password_problem(password: str) -> str | None:
    """严格模式下的密码强度：至少 8 位，且字母 + 数字都要有。"""
    if not settings.strict_auth:
        return None
    if len(password or "") < 8:
        return "密码至少 8 位"
    if not re.search(r"[A-Za-z]", password or "") or not re.search(r"\d", password or ""):
        return "密码需要同时包含字母和数字"
    return None


async def _email_taken(
    db: AsyncSession, email: str, *, exclude_user_id: int | None = None
) -> bool:
    stmt = select(User).where(User.email == email)
    if exclude_user_id is not None:
        stmt = stmt.where(User.id != exclude_user_id)
    return (await db.execute(stmt)).scalars().first() is not None


async def _login_lock_seconds(db: AsyncSession, username: str, ip: str | None) -> int:
    """返回还要锁多少秒；0 表示没锁。"""
    since = datetime.utcnow() - timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
    cond = [LoginLog.created_at >= since, LoginLog.success.is_(False)]
    who = [LoginLog.username == username]
    if ip:
        who.append(LoginLog.ip == ip)
    fails = int(await db.scalar(select(func.count(LoginLog.id)).where(*cond, or_(*who))) or 0)
    if fails < settings.LOGIN_MAX_FAILS:
        return 0
    return settings.LOGIN_LOCK_MINUTES * 60


# ---------------------------------------------------------------- 配置下发


@router.get("/security-config", response_model=SecurityConfigOut)
async def security_config():
    """前端据此决定是否加载极验、注册表单要不要显示邮箱验证码。"""
    cfg = captcha_service.public_config()
    return SecurityConfigOut(
        captcha_enabled=cfg["enabled"],
        captcha_id=cfg["captcha_id"],
        captcha_fallback=cfg.get("fallback", False),
        strict=settings.strict_auth,
        require_email_verification=settings.REQUIRE_EMAIL_VERIFICATION,
        email_ttl_minutes=settings.EMAIL_CODE_TTL_MINUTES,
        email_resend_seconds=settings.EMAIL_CODE_RESEND_SECONDS,
    )


# ---------------------------------------------------------------- 邮箱验证码


@router.post("/email-code", response_model=EmailCodeOut)
async def send_email_code(
    payload: EmailCodeIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """发一封验证码邮件。

    对外不区分「邮箱是否存在」：注册与绑定都按同一句话回，避免被拿来枚举用户。
    限频在 ``email_codes.issue`` 里做（同邮箱/同 IP 每小时上限 + 重发间隔）。
    """
    email = email_codes.normalize(payload.email)
    purpose = (payload.purpose or "register").lower()

    ok, message, debug_code = await email_codes.issue(
        db, email, purpose, ip=_client_ip(request)
    )
    if not ok:
        raise _error(status.HTTP_429_TOO_MANY_REQUESTS, "EMAIL_CODE_FAILED", message)
    return EmailCodeOut(ok=True, message=message, debug_code=debug_code)


# ---------------------------------------------------------------- 注册


@router.post("/register", response_model=UserInfo, status_code=status.HTTP_201_CREATED)
async def register(
    user_data: UserRegister,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """注册：严格模式下必须「过极验 + 邮箱验证码已验证」。"""
    await _guard_captcha(user_data.captcha, request)

    problem = _password_problem(user_data.password)
    if problem:
        raise _error(status.HTTP_400_BAD_REQUEST, "WEAK_PASSWORD", problem)

    result = await db.execute(select(User).where(User.username == user_data.username))
    if result.scalar_one_or_none():
        raise _error(status.HTTP_400_BAD_REQUEST, "USERNAME_TAKEN", "用户名已存在")

    email = email_codes.normalize(user_data.email)
    # 只有严格模式（生产）才强制「必须邮箱 + 验证码」；
    # 本地调试保持宽松，否则每跑一次回归都要真发一封信。
    need_email = bool(settings.strict_auth and settings.REQUIRE_EMAIL_VERIFICATION)
    code_verified = False

    if need_email and not email:
        raise _error(status.HTTP_400_BAD_REQUEST, "EMAIL_REQUIRED", "注册必须填写邮箱")

    if email:
        if await _email_taken(db, email):
            raise _error(status.HTTP_400_BAD_REQUEST, "EMAIL_TAKEN", "邮箱已被注册")

        if user_data.email_code:
            # 只要客户端带了验证码就必须验过 —— 宽松模式下也一样，
            # 否则「填了错码照样注册成功」会让前端误以为验证生效了
            ok, reason = await email_codes.verify_and_consume(
                db, email, "register", user_data.email_code
            )
            if not ok:
                raise _error(status.HTTP_400_BAD_REQUEST, "EMAIL_CODE_INVALID", reason)
            code_verified = True
        elif need_email:
            raise _error(
                status.HTTP_400_BAD_REQUEST,
                "EMAIL_CODE_REQUIRED",
                "请先获取并填写邮箱验证码",
            )

    new_user = User(
        username=user_data.username,
        password_hash=get_password_hash(user_data.password),
        email=email or None,
        email_verified=bool(email and code_verified),
        email_verified_at=datetime.utcnow() if (email and code_verified) else None,
        role=UserRole.USER,
        balance=0.0,
    )
    db.add(new_user)
    await db.flush()

    # 邀请码：带上就绑定上级代理。无效/过期码静默忽略——注册不该因为一个错码失败
    if user_data.invite_code:
        try:
            from app.services import agent as agent_service

            await agent_service.bind_invite(db, new_user, user_data.invite_code)
        except Exception as exc:  # noqa: BLE001 - 绑定失败不影响注册
            logger.warning("绑定邀请码失败（%s）：%s", user_data.invite_code, exc)

    await db.commit()
    await db.refresh(new_user)
    return new_user


# ---------------------------------------------------------------- 登录


@router.post("/login", response_model=Token)
async def login(user_data: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    """登录：严格模式下要求极验 + 未被锁定 + 邮箱已验证。"""
    ip = _client_ip(request)

    if settings.strict_auth:
        locked = await _login_lock_seconds(db, user_data.username, ip)
        if locked:
            raise _error(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "LOGIN_LOCKED",
                f"密码错误次数过多，请 {max(1, locked // 60)} 分钟后再试",
            )

    await _guard_captcha(user_data.captcha, request)

    result = await db.execute(select(User).where(User.username == user_data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(user_data.password, user.password_hash):
        await record_login(
            db,
            username=user_data.username,
            success=False,
            user_id=user.id if user else None,
            request=request,
            reason="用户不存在" if not user else "密码错误",
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "BAD_CREDENTIALS", "message": "用户名或密码错误"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 密码对了也要看风控状态：封禁账号一律不让进
    if not user.is_active:
        await record_login(
            db,
            username=user.username,
            success=False,
            user_id=user.id,
            request=request,
            reason="账号已封禁",
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"账号已被封禁：{user.ban_reason or '请联系管理员'}",
        )

    # 未验证邮箱：严格模式下不给登录，前端据 code 弹「补绑邮箱」
    if settings.strict_auth and settings.REQUIRE_EMAIL_VERIFICATION:
        if not (user.email and user.email_verified):
            raise _error(
                status.HTTP_403_FORBIDDEN,
                "EMAIL_NOT_VERIFIED",
                "账号还没有验证邮箱，请先完成邮箱验证",
            )

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": str(user.id), "role": user.role.value},
        expires_delta=access_token_expires,
    )

    await record_login(
        db, username=user.username, success=True, user_id=user.id, request=request
    )
    await db.commit()

    return {"access_token": access_token, "token_type": "bearer", "user": user}


@router.post("/token", response_model=Token)
async def login_oauth(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    """OAuth2 密码模式（只给 Swagger UI 用）。

    严格模式下**直接关闭**：这条路径不过极验、不计入登录风控，
    留着就等于给撞库留了一个后门。
    """
    if settings.strict_auth:
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "OAUTH_TOKEN_DISABLED",
            "该登录方式已关闭，请在网页端登录",
        )

    result = await db.execute(select(User).where(User.username == form_data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": str(user.id), "role": user.role.value},
        expires_delta=access_token_expires,
    )
    return {"access_token": access_token, "token_type": "bearer", "user": user}


# ---------------------------------------------------------------- 当前用户


@router.get("/me", response_model=UserInfo)
async def get_current_user_info(current_user: User = Depends(get_current_user)):
    return current_user


@router.put("/me", response_model=UserInfo)
async def update_current_user(
    email: str = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新资料。

    **不许直接改邮箱**：邮箱是找回密码的凭据，必须走 ``/auth/bind-email``
    且验证码通过才生效；否则拿到 token 的人就能改邮箱、再走找回密码接管账号。
    """
    if email and email_codes.normalize(email) != email_codes.normalize(current_user.email):
        raise _error(
            status.HTTP_400_BAD_REQUEST,
            "EMAIL_REQUIRES_VERIFY",
            "修改邮箱请使用「绑定邮箱」并完成验证码校验",
        )
    return current_user


async def _bind_identity(request: Request, payload: BindEmailIn, db: AsyncSession) -> User:
    """解析「谁在绑定邮箱」：优先 Bearer token，其次用户名 + 密码。

    为什么允许密码模式：严格模式下未验证邮箱的账号登录会被拦下（403），
    若不给出这条通道，这些老账号就永远无法补绑邮箱——死锁。
    """
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        from app.api.deps import user_from_token

        return await user_from_token(auth[7:].strip(), db)

    username = (payload.username or "").strip()
    password = payload.password or ""
    if not username or not password:
        raise _error(
            status.HTTP_401_UNAUTHORIZED,
            "BIND_AUTH_REQUIRED",
            "请先登录，或用「用户名 + 密码」验证身份后再绑定邮箱",
        )

    user = (
        await db.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()
    if user is None or not verify_password(password, user.password_hash):
        raise _error(status.HTTP_401_UNAUTHORIZED, "BAD_CREDENTIALS", "用户名或密码错误")
    if not user.is_active:
        raise _error(status.HTTP_403_FORBIDDEN, "ACCOUNT_DISABLED", "账号已被封禁")
    return user


@router.post("/bind-email", response_model=UserInfo)
async def bind_email(
    payload: BindEmailIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """绑定 / 更换邮箱：必须带发给该邮箱的验证码。

    两种身份来源：已登录（Bearer token），或未登录但能提供用户名 + 密码。
    """
    user = await _bind_identity(request, payload, db)

    email = email_codes.normalize(payload.email)
    if await _email_taken(db, email, exclude_user_id=user.id):
        raise _error(status.HTTP_400_BAD_REQUEST, "EMAIL_TAKEN", "邮箱已被其他账号使用")

    ok, reason = await email_codes.verify_and_consume(db, email, "bind", payload.code)
    if not ok:
        raise _error(status.HTTP_400_BAD_REQUEST, "EMAIL_CODE_INVALID", reason)

    user.email = email
    user.email_verified = True
    user.email_verified_at = datetime.utcnow()
    await db.commit()
    await db.refresh(user)
    return user


# ---------------------------------------------------------------- 找回密码


def _hash_token(token: str) -> str:
    """明文令牌只在不落库的那一侧存在，库里永远只有 sha256 摘要。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _frontend_base() -> str:
    base = (settings.FRONTEND_BASE_URL or "").strip()
    if not base:
        base = (settings.PUBLIC_BASE_URL or "").strip() or "http://localhost:3000"
    return base.rstrip("/")


def _build_reset_url(token: str) -> str:
    return f"{_frontend_base()}/login?reset_token={token}"


@router.post("/forgot-password", response_model=ForgotPasswordOut)
async def forgot_password(
    payload: ForgotPasswordIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """申请重置密码。

    账号是否存在不影响返回值——未命中时也只回同一句中性提示，
    这样接口不能被用来枚举用户名/邮箱。
    """
    await _guard_captcha(payload.captcha, request)

    account = (payload.account or "").strip()
    reset_token = None
    reset_url = None

    user = None
    if account:
        user = (
            await db.execute(
                select(User).where(
                    or_(User.username == account, User.email == account)
                )
            )
        ).scalars().first()

    if user is not None:
        now = datetime.utcnow()
        # 旧的未使用令牌一律作废，保证一条链接只能用一次
        await db.execute(
            update(PasswordReset)
            .where(
                PasswordReset.user_id == user.id,
                PasswordReset.used_at.is_(None),
            )
            .values(used_at=now)
        )

        token = secrets.token_urlsafe(32)
        db.add(
            PasswordReset(
                user_id=user.id,
                token_hash=_hash_token(token),
                expires_at=now + timedelta(minutes=RESET_TOKEN_TTL_MINUTES),
                requested_ip=_client_ip(request),
                created_at=now,
            )
        )
        await db.commit()

        link = _build_reset_url(token)
        if smtp_configured() and user.email:
            mail = mail_templates.render_reset_email(
                app=settings.APP_NAME,
                username=user.username,
                link=link,
                ttl_minutes=RESET_TOKEN_TTL_MINUTES,
                site_url=_frontend_base(),
            )
            ok, reason = await send_mail(
                user.email,
                mail.subject,
                mail.text,
                mail.html,
            )
            if not ok:
                logger.warning("重置邮件未发出（user=%s）：%s", user.username, reason)
        elif settings.DEBUG:
            # 本地没有邮箱时的自测通道：直接把令牌回给调用方
            reset_token = token
            reset_url = link
        else:
            logger.warning(
                "SMTP 未配置且非 debug，重置令牌无法送达（user=%s）", user.username
            )

    return ForgotPasswordOut(
        ok=True,
        message=RESET_NEUTRAL_MESSAGE,
        reset_token=reset_token,
        reset_url=reset_url,
    )


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordIn,
    db: AsyncSession = Depends(get_db),
):
    """用令牌设置新密码。令牌过期/已用/不存在都是 400。"""
    token = (payload.token or "").strip()
    record = (
        await db.execute(
            select(PasswordReset).where(
                PasswordReset.token_hash == _hash_token(token)
            )
        )
    ).scalars().first()

    if record is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重置链接无效或已过期",
        )
    if record.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重置链接已使用，请重新申请",
        )
    if record.expires_at is not None and record.expires_at < datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重置链接无效或已过期",
        )

    user = await db.get(User, record.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重置链接无效或已过期",
        )

    problem = _password_problem(payload.new_password)
    if problem:
        raise _error(status.HTTP_400_BAD_REQUEST, "WEAK_PASSWORD", problem)

    now = datetime.utcnow()
    user.password_hash = get_password_hash(payload.new_password)
    user.updated_at = now
    record.used_at = now
    await db.commit()

    logger.info("用户 %s 通过重置链接改密成功", user.username)
    return {"ok": True, "message": "密码已重置，请用新密码登录"}
