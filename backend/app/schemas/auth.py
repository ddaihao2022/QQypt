from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from datetime import datetime
from app.models.user import UserRole


# ---------------------------------------------------------------- 极验


class CaptchaPayload(BaseModel):
    """极验 v4 前端产出。四个字段原样转给极验二次校验。"""

    lot_number: str = Field("", max_length=200)
    captcha_output: str = Field("", max_length=2000)
    pass_token: str = Field("", max_length=2000)
    gen_time: str = Field("", max_length=40)
    #: 客户端声明「极验脚本加载不出来」，后台允许时改用邮箱验证码兜底
    fallback: bool = False


class SecurityConfigOut(BaseModel):
    captcha_enabled: bool = False
    captcha_id: str = ""
    #: 极验脚本加载失败时是否允许用邮箱验证码兜底
    captcha_fallback: bool = False
    strict: bool = False
    require_email_verification: bool = True
    email_ttl_minutes: int = 10
    email_resend_seconds: int = 60


class UserRegister(BaseModel):
    username: str = Field(..., min_length=3, max_length=50, description="用户名")
    password: str = Field(..., min_length=6, max_length=100, description="密码")
    # 收紧后注册必须带邮箱，并且要带「发给这个邮箱」的验证码
    email: Optional[EmailStr] = Field(None, description="邮箱")
    email_code: Optional[str] = Field(None, max_length=12, description="邮箱验证码")
    captcha: Optional[CaptchaPayload] = Field(None, description="极验结果")
    #: 代理邀请码（选填）：带上就把注册人挂到该代理名下
    invite_code: Optional[str] = Field(None, max_length=16, description="邀请码（选填）")


class UserLogin(BaseModel):
    username: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")
    captcha: Optional[CaptchaPayload] = Field(None, description="极验结果")


class EmailCodeIn(BaseModel):
    email: EmailStr = Field(..., description="接收验证码的邮箱")
    #: register / bind / reset
    purpose: str = Field("register", max_length=16)


class EmailCodeOut(BaseModel):
    ok: bool
    message: str
    #: 仅 SMTP 未配置且 DEBUG 时返回，本地自测用
    debug_code: Optional[str] = None


class BindEmailIn(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=4, max_length=12)
    #: 未登录时用「用户名 + 密码」证明身份（登录被拦下的老账号靠这条补绑邮箱）
    username: Optional[str] = Field(None, max_length=50)
    password: Optional[str] = Field(None, max_length=100)


class UserInfo(BaseModel):
    id: int
    username: str
    email: Optional[str]
    email_verified: bool = False
    role: UserRole
    balance: float
    created_at: datetime
    #: 代理相关：自己是代理时才有 invite_code；agent_id 是「我的上级代理」
    invite_code: Optional[str] = None
    agent_id: Optional[int] = None
    agent_level_id: Optional[int] = None
    is_agent: bool = False

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    token_type: str
    user: UserInfo


# ---------------------------------------------------------------- 找回密码


class ForgotPasswordIn(BaseModel):
    account: str = Field(
        ..., min_length=1, max_length=100, description="用户名或邮箱"
    )
    captcha: Optional[CaptchaPayload] = Field(None, description="极验结果")


class ForgotPasswordOut(BaseModel):
    ok: bool
    message: str
    # 仅当平台没配 SMTP 且 debug 模式下才返回值，方便本地自测
    reset_token: Optional[str] = None
    reset_url: Optional[str] = None


class ResetPasswordIn(BaseModel):
    token: str = Field(..., min_length=1, max_length=200, description="重置令牌")
    new_password: str = Field(
        ..., min_length=6, max_length=100, description="新密码"
    )
