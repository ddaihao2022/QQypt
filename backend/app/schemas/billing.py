from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class OrderCreate(BaseModel):
    kind: str = Field(
        ...,
        pattern="^(recharge|plugin|quota_package|trial|agent_upgrade|plan)$",
        description="商品类型",
    )
    target_id: Optional[int] = Field(None, description="插件 id / 配额包 id / 等级 id")
    bot_id: Optional[int] = Field(None, description="配额包与试用需要指定机器人")
    amount: Optional[float] = Field(
        None, gt=0, le=100000, description="仅 recharge 使用：自定义充值金额"
    )


class OrderOut(BaseModel):
    id: int
    order_no: str
    kind: str
    title: str
    amount: float = 0.0
    discount: float = 1.0
    final_amount: float = 0.0
    status: str
    provider: str = "manual"
    target_id: Optional[int] = None
    note: Optional[str] = None
    # 站内支付：通道、二维码内容或跳转链接（刷新后还能续付）
    channel: Optional[str] = None
    pay_mode: Optional[str] = None
    pay_info: Optional[str] = None
    trade_no: Optional[str] = None
    paid_at: Optional[datetime] = None
    fulfilled_at: Optional[datetime] = None
    created_at: datetime


class RechargeIn(BaseModel):
    """充值：一步下单 + 拿支付信息，不再分成「建单 → 去账单支付」。"""

    amount: float = Field(..., gt=0, le=100000, description="充值金额（元）")
    channel: str = Field(
        "alipay",
        pattern="^(alipay|wxpay|qqpay)$",
        description="支付方式：alipay / wxpay / qqpay",
    )


class RechargeOut(BaseModel):
    ok: bool = True
    order: OrderOut
    # qrcode=展示二维码；jump=给一个跳转链接；free/manual=不需要在线支付
    mode: str = "qrcode"
    qr_text: Optional[str] = None
    pay_url: Optional[str] = None
    channel: Optional[str] = None
    message: str = ""
    amount: float = 0.0
    trade_no: Optional[str] = None


class CheckoutIn(BaseModel):
    """商城一步下单：选好通道（微信/支付宝/余额）直接付。"""

    kind: str = Field(..., pattern="^(quota_package|agent_upgrade)$", description="商品类型")
    target_id: int = Field(..., description="配额包 id / 代理等级 id")
    bot_id: Optional[int] = Field(None, description="机器人专属配额包必须指定；账户共享包不用")
    channel: str = Field(
        "alipay", pattern="^(alipay|wxpay|qqpay|balance)$", description="alipay/wxpay/qqpay/balance"
    )


class CheckoutOut(BaseModel):
    ok: bool = True
    #: balance=余额已付并交付；qrcode=扫码；jump=跳转收银台；manual=等客服确认
    mode: str = "qrcode"
    order_id: int
    order_no: str
    status: str = "pending"
    title: str = ""
    amount: float = 0.0
    channel: Optional[str] = None
    qr_text: Optional[str] = None
    pay_url: Optional[str] = None
    message: str = ""


class PayIn(BaseModel):
    provider: str = Field("manual", max_length=24)
    #: 易支付通道：alipay / wxpay / qqpay；留空用后台配置的默认通道
    channel: Optional[str] = Field(None, max_length=16)


class PayOut(BaseModel):
    ok: bool = True
    order_no: str
    status: str
    mode: str = "manual"
    message: str = ""
    amount: float = 0.0
    #: mode=redirect 时前端直接跳这个地址去收银台
    pay_url: Optional[str] = None
    #: 要展示成二维码时用这段文本（易支付就是那条 URL）
    qr_text: Optional[str] = None
    channel: Optional[str] = None


class LedgerOut(BaseModel):
    id: int
    order_id: Optional[int] = None
    kind: str
    amount: float
    balance_after: float
    description: Optional[str] = None
    created_at: datetime


class WalletOut(BaseModel):
    balance: float = 0.0
    role: str = "user"
    agent_level_id: Optional[int] = None
    providers: list[dict] = Field(default_factory=list)
    recent: list[LedgerOut] = Field(default_factory=list)
    #: 账户共享消息额度剩余（该账户下所有机器人通用）
    account_quota: int = 0


class PackageOut(BaseModel):
    id: int
    name: str
    #: bot=机器人专属（默认，老数据都是它）；account=账户共享，所有机器人通用
    scope: str = "bot"
    messages: int = 0
    price: float = 0.0
    days: int = 30
    description: Optional[str] = None
    enabled: bool = True


class PackageIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    #: bot=机器人专属；account=账户共享（同一额度下建议比专属包贵 15%–20%）
    scope: str = Field("bot", pattern="^(bot|account)$")
    messages: int = Field(..., gt=0)
    price: float = Field(..., ge=0)
    days: int = Field(30, ge=1, le=3650)
    description: Optional[str] = None
    enabled: bool = True


class AccountQuotaOut(BaseModel):
    """账户共享额度池的口径（商城 / 账户页用）。"""

    scope: str = "account"
    #: 剩余可用条数
    balance: int = 0
    total_granted: int = 0
    total_used: int = 0
    #: 额度有效期：跟着订阅到期日走；None = 不过期
    expires_at: Optional[datetime] = None
    #: 已过有效期（额度保留但不参与扣费，续费后自动顺延）
    expired: bool = False


class LevelOut(BaseModel):
    id: int
    name: str
    discount: float = 1.0
    price: float = 0.0
    commission_rate: float = 0.0
    priority: int = 0
    enabled: bool = True


class LevelIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    discount: float = Field(1.0, gt=0, le=1, description="0.9 表示九折")
    price: float = Field(0.0, ge=0)
    commission_rate: float = Field(0.0, ge=0, le=1)
    priority: int = 0
    enabled: bool = True


class CardOut(BaseModel):
    id: int
    code: str
    balance: float = 0.0
    #: balance=余额卡；quota=配额卡；plan=套餐卡；ai=AI 额度卡
    type: str = "balance"
    plan_id: Optional[int] = None
    plan_name: Optional[str] = None
    period: str = "month"
    #: type=ai 的面额（折合 token）
    tokens: int = 0
    used: bool = False
    used_by: Optional[int] = None
    used_at: Optional[datetime] = None
    expire_at: Optional[datetime] = None
    created_at: datetime


class CardGenerateIn(BaseModel):
    count: int = Field(1, ge=1, le=500)
    #: balance=余额卡（必须给 amount）；quota=配额卡；plan=套餐卡（给 plan_id + period）；ai=AI 额度卡（给 tokens）
    type: str = Field("balance", pattern="^(balance|quota|plan|ai)$")
    amount: float = Field(0.0, ge=0, le=100000, description="余额卡面额；套餐卡 / AI 卡填 0")
    plan_id: Optional[int] = Field(None, description="type=plan 时必填")
    period: str = Field("month", pattern="^(month|year)$")
    #: type=ai：兑换后加多少折合 token
    tokens: int = Field(0, ge=0, le=10_000_000_000)
    expire_days: int = Field(0, ge=0, le=3650, description="0 表示不过期")


class RedeemIn(BaseModel):
    code: str = Field(..., min_length=4, max_length=64)


class RedeemOut(BaseModel):
    ok: bool
    amount: float = 0.0
    balance: float = 0.0
    message: str = ""
    #: 套餐卡兑换后回填，前端可以直接提示「已开通 xx，到期 yy」
    plan_name: Optional[str] = None
    expires_at: Optional[datetime] = None
    #: AI 卡兑换后回填：本次到账 token 与兑换后的额度余额
    tokens: int = 0
    ai_balance: int = 0


class AdjustIn(BaseModel):
    user_id: int
    #: 正数加、负数扣。**单位随 scope 变**：balance=元、ai=token、quota=条
    amount: float = Field(0.0, description="正数加、负数扣；单位随 scope")
    #: balance=钱包余额；ai=AI 额度（折合 token）；quota=机器人消息额度；account_quota=账户共享消息额度
    scope: str = Field("balance", pattern="^(balance|ai|quota|account_quota)$")
    #: scope=quota 时必填：调哪台机器人的配额
    bot_id: Optional[int] = None
    description: str = Field("管理员调账", max_length=200)


# ---------------------------------------------------------------- 套餐

class PlanOut(BaseModel):
    id: int
    code: str
    name: str
    tagline: Optional[str] = None
    price_month: float = 0.0
    price_year: float = 0.0
    monthly_sent_quota: int = 0
    bot_limit: int = 0
    plugin_limit: int = 0
    features: list[str] = Field(default_factory=list)
    highlight: bool = False
    #: 当前生效的就是这一档
    current: bool = False


class PlanListOut(BaseModel):
    plans: list[PlanOut] = Field(default_factory=list)
    #: 当前套餐（没订阅就是免费版）与本周期的发送量
    current_plan_code: str = "free"
    plan_name: str = "免费版"
    expires_at: Optional[datetime] = None
    period: Optional[str] = None
    #: 当前额度周期键：订阅周期是 S%y%m%d，自然月是 YYYY-MM
    month: str = ""
    #: subscription=跟着订阅日切；calendar=自然月（没订阅）
    period_kind: str = "calendar"
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    #: 给人看的周期区间，如 2026-12-12 ~ 2027-01-10
    period_label: str = ""
    sent: int = 0
    received: int = 0
    allowance: int = 0
    remaining: Optional[int] = None
    #: 超出套餐额度、由购买的额度包顶上的条数（页面可以提示「已用额度包 X 条」）
    over: int = 0


class SubscribeIn(BaseModel):
    period: str = Field("month", pattern="^(month|year)$", description="month / year")
    channel: str = Field("alipay", pattern="^(alipay|wxpay|qqpay)$")
    #: true = 直接扣钱包余额并当场开通（不弹二维码）；余额不足会返回 400 与差额
    pay_with_balance: bool = False


class SubscribeOut(BaseModel):
    ok: bool = True
    #: free=免费套餐直接生效；qrcode=扫码；jump=跳转
    mode: str = "qrcode"
    message: str = ""
    order: Optional[OrderOut] = None
    qr_text: Optional[str] = None
    pay_url: Optional[str] = None
    channel: Optional[str] = None
    amount: float = 0.0
    trade_no: Optional[str] = None
    #: 生效后的到期时间（免费套餐直接给）
    expires_at: Optional[datetime] = None
