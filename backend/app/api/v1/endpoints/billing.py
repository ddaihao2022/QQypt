"""资金体系：钱包、订单、支付、卡密、配额包、代理。

流程一句话：**下单 → 发起支付 → 确认到账 → 交付**。
``manual`` 渠道下「确认到账」由管理员在后台点，真实接微信/支付宝时
只需在 ``core/payments.py`` 注册新 Provider 并实现回调校验。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_admin
from app.core.audit import record_audit
from app.core.config import settings
from app.core.payments import get_provider, list_providers
from app.core.permissions import has_scope
from app.core.wallet import InsufficientBalance, balance_of, credit, debit, http_402, ledger_of
from app.db.base import get_db
from app.models.admin import SystemConfig
from app.models.agent import AgentCard, AgentLevel
from app.models.billing import LedgerKind, Order, OrderKind, OrderStatus, QuotaPackage
from app.models.plan import Plan
from app.models.bot import Bot
from app.models.plugin import Plugin, PluginInstall, PluginStatus
from app.models.user import User, UserRole
from app.services import plans as plan_service
from app.services import message_quota
from app.schemas.billing import (
    AccountQuotaOut,
    AdjustIn,
    CardGenerateIn,
    CardOut,
    CheckoutIn,
    CheckoutOut,
    LedgerOut,
    LevelIn,
    LevelOut,
    OrderCreate,
    OrderOut,
    PackageIn,
    PackageOut,
    PayIn,
    PayOut,
    PlanListOut,
    PlanOut,
    RechargeIn,
    RechargeOut,
    RedeemIn,
    RedeemOut,
    SubscribeIn,
    SubscribeOut,
    WalletOut,
)

logger = logging.getLogger(__name__)

router = APIRouter()
admin_router = APIRouter()


# ---------------------------------------------------------------- 公共工具


def _order_out(row: Order) -> OrderOut:
    return OrderOut(
        id=row.id,
        order_no=row.order_no,
        kind=row.kind,
        title=row.title,
        amount=round(row.amount or 0, 2),
        discount=round(row.discount or 1, 3),
        final_amount=round(row.final_amount or 0, 2),
        status=row.status,
        provider=row.provider or "manual",
        target_id=row.target_id,
        note=row.note,
        channel=getattr(row, "channel", None),
        pay_mode=getattr(row, "pay_mode", None),
        pay_info=getattr(row, "pay_info", None),
        trade_no=getattr(row, "trade_no", None),
        paid_at=row.paid_at,
        fulfilled_at=row.fulfilled_at,
        created_at=row.created_at,
    )


async def _config_value(session: AsyncSession, key: str, default: str) -> str:
    row = (
        await session.execute(select(SystemConfig).where(SystemConfig.key == key))
    ).scalar_one_or_none()
    if row is None or row.value is None:
        return default
    return row.value.strip().strip('"')


async def payment_config(session: AsyncSession) -> dict:
    """支付渠道的运行时配置：数据库里的优先，没有就回落到 .env。"""
    return {
        "gateway": await _config_value(session, "yipay_gateway", settings.YIPAY_GATEWAY),
        "pid": await _config_value(session, "yipay_pid", settings.YIPAY_PID),
        "key": await _config_value(session, "yipay_key", settings.YIPAY_KEY),
        "channel": await _config_value(session, "yipay_channel", settings.YIPAY_CHANNEL),
        "return_url": await _config_value(session, "yipay_return_url", settings.YIPAY_RETURN_URL),
        "submit_path": await _config_value(session, "yipay_submit_path", settings.YIPAY_SUBMIT_PATH),
        "platform_public_key": await _config_value(
            session, "yipay_platform_public_key", settings.YIPAY_PLATFORM_PUBLIC_KEY
        ),
        # V2 站内下单要用商户私钥签请求；没有它就只能退回 V1 mapi.php
        "merchant_private_key": await _config_value(
            session, "yipay_merchant_private_key", settings.YIPAY_MERCHANT_PRIVATE_KEY
        ),
        "sitename": await _config_value(session, "site_name", "QQ 机器人分发平台"),
        "public_base": settings.PUBLIC_BASE_URL,
    }


async def _discount_of(session: AsyncSession, user: User) -> float:
    """下单折扣：**只看下单人自己的代理等级**，没有等级就是 1.0。

    折扣**不传导给下级**，这是有意的「拿货价」模型：

    - 代理本人下单按自己的等级折扣（9.5 / 9 / 8.5 折）——他赚的是差价；
    - 下级用户下单走原价，代理按等级 ``commission_rate`` 拿分成；
    - 两条腿加起来才是代理的收益，混成「下级也打折 + 还要分成」会双重让利，毛利撑不住。

    要改成「下级享折扣」只需在查不到自己等级时回落到 ``user.agent_id`` 的等级，
    属于定价策略变更，不是 bug。
    """
    if not user.agent_level_id:
        return 1.0
    level = await db_get_level(session, user.agent_level_id)
    return float(level.discount) if level and level.enabled else 1.0


async def db_get_level(session: AsyncSession, level_id: int) -> AgentLevel | None:
    return await session.get(AgentLevel, level_id)


async def _resolve_product(
    session: AsyncSession,
    user: User,
    payload: OrderCreate,
) -> tuple[str, float, dict]:
    """算出（标题，原价，快照）。价格一律由后端算，前端传的金额只在充值场景参考。"""
    discount = await _discount_of(session, user)

    if payload.kind == "recharge":
        if not payload.amount or payload.amount <= 0:
            raise HTTPException(status_code=400, detail="充值需要填写金额")
        amount = round(float(payload.amount), 2)
        return (f"余额充值 {amount:.2f} 元", amount, {"kind": "recharge"})

    if payload.kind == "plugin":
        plugin = await session.get(Plugin, payload.target_id or 0)
        if plugin is None:
            raise HTTPException(status_code=404, detail="插件不存在")
        if plugin.status != PluginStatus.ONLINE and plugin.author_id != user.id:
            raise HTTPException(status_code=400, detail="插件尚未上架")
        price = float(plugin.price or 0)
        if price <= 0:
            raise HTTPException(status_code=400, detail="这个插件是免费的，直接安装即可")
        return (
            f"购买插件：{plugin.name}",
            price * discount,
            {"plugin_id": plugin.id, "name": plugin.name, "author_id": plugin.author_id},
        )

    if payload.kind == "quota_package":
        package = await session.get(QuotaPackage, payload.target_id or 0)
        if package is None or not package.enabled:
            raise HTTPException(status_code=404, detail="配额包不存在或已下架")
        scope = (package.scope or "bot").lower()
        if scope == "account":
            # 账户共享包：额度进账户池，所有机器人通用，所以不需要指定机器人
            return (
                f"账户共享额度包：{package.name}",
                float(package.price) * discount,
                {
                    "package_id": package.id,
                    "scope": "account",
                    "messages": package.messages,
                    "days": package.days,
                },
            )
        if not payload.bot_id:
            raise HTTPException(status_code=400, detail="购买机器人专属配额包需要指定机器人")
        bot = await session.get(Bot, payload.bot_id)
        if bot is None or bot.user_id != user.id:
            raise HTTPException(status_code=404, detail="机器人不存在")
        return (
            f"配额包：{package.name}",
            float(package.price) * discount,
            {
                "package_id": package.id,
                "scope": "bot",
                "messages": package.messages,
                "days": package.days,
                "bot_id": bot.id,
            },
        )

    if payload.kind == "trial":
        if not payload.bot_id:
            raise HTTPException(status_code=400, detail="开通试用需要指定机器人")
        bot = await session.get(Bot, payload.bot_id)
        if bot is None or bot.user_id != user.id:
            raise HTTPException(status_code=404, detail="机器人不存在")
        price = float(await _config_value(session, "trial_price", "0"))
        days = int(float(await _config_value(session, "trial_days", "7")))
        return (
            f"试用机器人 {days} 天",
            price,
            {"bot_id": bot.id, "days": days},
        )

    # agent_upgrade
    level = await session.get(AgentLevel, payload.target_id or 0)
    if level is None or not level.enabled:
        raise HTTPException(status_code=404, detail="代理等级不存在")
    if user.agent_level_id == level.id:
        raise HTTPException(status_code=400, detail="已经是这个等级了")
    return (
        f"代理升级：{level.name}",
        float(level.price),
        {"level_id": level.id, "name": level.name},
    )


# ---------------------------------------------------------------- 交付


async def _fulfill(session: AsyncSession, order: Order) -> str:
    """订单交付。返回一句给人看的结果说明。"""
    meta = json.loads(order.target_snapshot or "{}")
    user = await session.get(User, order.user_id)
    if user is None:
        raise HTTPException(status_code=400, detail="下单用户已不存在")

    if order.kind == OrderKind.PLAN.value:
        plan = await session.get(Plan, meta.get("plan_id") or 0)
        if plan is None:
            raise HTTPException(status_code=400, detail="套餐已下架，无法开通")
        period = (meta.get("period") or "month").lower()
        if period not in ("month", "year"):
            period = "month"
        current = await plan_service.active_subscription(session, user.id)
        start, end = plan_service.extend_from(current.end_at if current else None, period)
        session.add(
            plan_service.Subscription(
                user_id=user.id,
                plan_id=plan.id,
                period=period,
                start_at=start,
                end_at=end,
                order_id=order.id,
                status="active",
            )
        )
        label = "年付" if period == "year" else "月付"
        return f"已开通 {plan.name}（{label}），有效期至 {end:%Y-%m-%d %H:%M}"

    if order.kind == OrderKind.RECHARGE.value:
        await credit(
            session,
            user,
            order.final_amount,
            kind=LedgerKind.RECHARGE,
            description=f"充值到账（{order.order_no}）",
            order_id=order.id,
        )
        return f"已入账 {order.final_amount:.2f} 元"

    if order.kind == OrderKind.PLUGIN.value:
        plugin = await session.get(Plugin, meta.get("plugin_id") or 0)
        if plugin is None:
            raise HTTPException(status_code=400, detail="插件已被删除，无法交付")
        bot_id = meta.get("bot_id")
        # 从快照里没带 bot 就找用户第一个机器人；找不到就报错让用户指定
        if not bot_id:
            bot = (
                await session.execute(
                    select(Bot).where(Bot.user_id == user.id).order_by(Bot.id.asc()).limit(1)
                )
            ).scalars().first()
            bot_id = bot.id if bot else None
        if not bot_id:
            raise HTTPException(status_code=400, detail="你还没有机器人，无法安装插件")

        existing = (
            await session.execute(
                select(PluginInstall).where(
                    PluginInstall.bot_id == bot_id, PluginInstall.plugin_id == plugin.id
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                PluginInstall(
                    bot_id=bot_id,
                    plugin_id=plugin.id,
                    config_json="{}",
                    enabled=True,
                    installed_version=plugin.version,
                )
            )
            plugin.install_count = (plugin.install_count or 0) + 1

        # 作者分成
        share = float(await _config_value(session, "plugin_author_share", "0.7"))
        share = min(max(share, 0.0), 1.0)
        author = await session.get(User, plugin.author_id)
        if author is not None and order.final_amount > 0:
            commission = round(order.final_amount * share, 2)
            if commission > 0:
                await credit(
                    session,
                    author,
                    commission,
                    kind=LedgerKind.COMMISSION,
                    description=f"插件「{plugin.name}」分成（{order.order_no}）",
                    order_id=order.id,
                )
        return f"已安装插件「{plugin.name}」" + (
            f"，作者分成 {round(order.final_amount * share, 2):.2f} 元" if order.final_amount else ""
        )

    if order.kind == OrderKind.QUOTA_PACKAGE.value:
        added = int(meta.get("messages") or 0)
        if added <= 0:
            # 快照被改坏 / 老数据缺字段时别让它变成 500，给一句能查的话
            raise HTTPException(status_code=400, detail="订单里没有额度面额，无法交付")
        # 额度包**不过期**（用户口径）：不再写有效期，也不按订阅到期日顺延
        if (meta.get("scope") or "bot").lower() == "account":
            # 账户共享包：进账户池，所有机器人通用；不碰任何一台机器人的 quota
            balance = await message_quota.grant(
                session,
                user.id,
                added,
                description=f"账户共享额度包（{order.order_no}）",
            )
            return f"账户共享额度 +{added}（当前 {balance}，长期有效）"

        bot = await session.get(Bot, meta.get("bot_id") or 0)
        if bot is None:
            raise HTTPException(status_code=400, detail="机器人已不存在，无法加配额")
        bot.quota = (bot.quota or 0) + added
        # 记进「花钱的额度」：套餐月额度用尽后靠这部分继续发（用户口径「买了就能继续发」）
        bot.quota_purchased = (bot.quota_purchased or 0) + added
        bot.last_error = None
        return f"机器人额度 +{added}（当前 {bot.quota}，长期有效）"

    if order.kind == OrderKind.AI_PACK.value:
        from app.models.ai_chat import AICreditPack
        from app.services import ai_credits

        # 两种来源，靠 pack_id 区分（不能靠 tokens 有没有值——
        # 买包时快照里也会写 tokens，先看 tokens 会把 quantity 丢掉，买 2 份只给 1 份）：
        # 1) 直接买包 —— 有 pack_id + quantity，按包面额 × 份数算；
        # 2) 卡密兑换 —— 没有 pack_id，快照直接带 tokens（卡可能比包先下架，不回查商品）。
        pack_id = int(meta.get("pack_id") or 0)
        if pack_id:
            pack = await session.get(AICreditPack, pack_id)
            if pack is None:
                raise HTTPException(status_code=400, detail="额度包已下架，无法交付")
            quantity = max(1, int(meta.get("quantity") or 1))
            tokens = (int(pack.tokens or 0) + int(pack.bonus or 0)) * quantity
            label = f"AI 额度包「{pack.name}」× {quantity}"
        else:
            tokens = int(meta.get("tokens") or 0)
            label = meta.get("name") or "AI 额度"
            if tokens <= 0:
                raise HTTPException(status_code=400, detail="订单里没有 AI 额度面额，无法交付")

        balance = await ai_credits.grant(
            session,
            user.id,
            tokens,
            kind="grant",
            description=f"{label}（{order.order_no}）",
            order_id=order.id,
        )
        return f"AI 额度 +{tokens:,}（当前 {balance:,}）"

    if order.kind == OrderKind.TRIAL.value:
        bot = await session.get(Bot, meta.get("bot_id") or 0)
        if bot is None:
            raise HTTPException(status_code=400, detail="机器人已不存在")
        days = int(meta.get("days") or 7)
        bot.is_trial = True
        bot.trial_expire_at = datetime.utcnow() + timedelta(days=days)
        return f"已开通试用，到期时间 {bot.trial_expire_at.strftime('%Y-%m-%d %H:%M')}"

    if order.kind == OrderKind.AGENT_UPGRADE.value:
        level = await session.get(AgentLevel, meta.get("level_id") or 0)
        if level is None:
            raise HTTPException(status_code=400, detail="等级已被删除")
        user.role = UserRole.AGENT
        user.agent_level_id = level.id
        return f"已升级为代理：{level.name}（折扣 {level.discount}）"

    raise HTTPException(status_code=400, detail=f"未知订单类型：{order.kind}")


async def _fulfill_paid(session: AsyncSession, order: Order) -> str:
    """订单已经收到钱：标记 PAID → 交付 → 标记 FULFILLED（**不碰余额**）。

    网关回调、人工确认、管理员确认、余额支付四条路径最后都走到这儿，
    区别只在「钱是怎么来的」。
    """
    order.status = OrderStatus.PAID.value
    order.paid_at = datetime.utcnow()
    result = await _fulfill(session, order)
    order.status = OrderStatus.FULFILLED.value
    order.fulfilled_at = datetime.utcnow()
    order.note = result[:300]
    # 代理分成：交付成功后才分（幂等键是 order_id，网关重推/管理员重复确认都不会重复给）
    try:
        from app.services import agent as agent_service

        await agent_service.pay_commission(session, order)
    except Exception as exc:  # noqa: BLE001 - 分成失败不能把已交付的订单搞成失败
        logger.warning("代理分成失败（%s）：%s", order.order_no, exc)
    return result


async def _mark_paid_and_fulfill(session: AsyncSession, order: Order) -> str:
    """确认到账 + 交付。

    顺序很关键：**先扣买家钱，再交付权益**。
    余额不足就整笔失败（订单仍是 pending），不会出现「东西给了钱没扣」。

    扣款只针对「用余额买的东西」：
    - ``recharge``：这是给余额充值，钱是从网关进来的，不能再从余额扣；
    - ``plan``：套餐默认走网关直付（用户能看到二维码），想用余额支付请走
      ``_pay_with_balance``（`/orders/{id}/pay-with-balance` 或订阅时传
      ``pay_with_balance=true``），那条路径会显式扣一次余额，不会重复扣。
    - ``ai_pack``：同 plan，默认网关直付；用余额支付同样走 ``_pay_with_balance``。
      漏了这条会「网关收了钱、余额又扣一次」，用户被扣两遍。
    """
    user = await session.get(User, order.user_id)
    if user is None:
        raise HTTPException(status_code=400, detail="下单用户已不存在")

    # 幂等：网关会重推回调，管理员也可能手滑点两次确认。
    # 已经交付过的单直接返回上一次的结论，不重复发货、不重复扣钱。
    if order.status == OrderStatus.FULFILLED.value:
        last = (order.note or "").strip()
        return f"订单已履约，未重复交付（上次结果：{last}）" if last else "订单已履约，未重复交付"

    # 这笔是不是「已经通过网关付过钱了」：有支付信息（二维码/跳转/网关单号）就说明
    # 钱是从网关进来的，绝不能再从钱包扣一次——否则用户被扣两遍（额度包/插件曾踩中）。
    paid_by_gateway = bool(getattr(order, "pay_info", None) or getattr(order, "trade_no", None)) and (
        (order.provider or "") != "manual"
    )

    if (
        order.kind
        not in (
            OrderKind.RECHARGE.value,
            OrderKind.PLAN.value,
            OrderKind.AI_PACK.value,
        )
        and order.final_amount > 0
        and not paid_by_gateway
    ):
        try:
            await debit(
                session,
                user,
                order.final_amount,
                kind=LedgerKind.CONSUME,
                description=f"支付：{order.title}（{order.order_no}）",
                order_id=order.id,
            )
        except InsufficientBalance as exc:
            raise http_402(exc)

    return await _fulfill_paid(session, order)


async def _pay_with_balance(session: AsyncSession, user: User, order: Order) -> str:
    """用钱包余额支付一笔待付款订单（套餐、续费、配额包、插件都能走）。

    先扣钱再交付；余额不足整笔不动（订单保持 pending，用户充完值可以再来付）。
    """
    if order.user_id != user.id:
        raise HTTPException(status_code=403, detail="只能支付自己的订单")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(status_code=400, detail=f"这单当前是「{order.status}」，不能再付")

    if order.final_amount > 0:
        try:
            await debit(
                session,
                user,
                order.final_amount,
                kind=LedgerKind.CONSUME,
                description=f"余额支付：{order.title}（{order.order_no}）",
                order_id=order.id,
            )
        except InsufficientBalance as exc:
            raise http_402(exc)

    order.provider = "balance"
    return await _fulfill_paid(session, order)


async def schedule_paid_mail(db: AsyncSession, order: Order) -> None:
    """commit 之后调用：把「到账/支付成功」通知丢到后台发。

    为什么 post-commit：事务还没落库就发信，万一回滚，用户会收到一封「成功」的假通知。
    为什么独立 task：SMTP 最慢 15 秒，串在回调里会让网关以为超时并重推。
    """
    from app.services.order_mail import build_payload, notify_paid

    try:
        user = await db.get(User, order.user_id)
        if user is None:
            return
        balance_after = await balance_of(db, user.id)
        payload = build_payload(order, user, balance_after)
        asyncio.create_task(notify_paid(payload))
    except Exception as exc:  # noqa: BLE001 - 通知失败不影响订单
        logger.warning("准备交易通知失败（%s）：%s", order.order_no, exc)


# ---------------------------------------------------------------- 用户侧：钱包


@router.get("/wallet", response_model=WalletOut)
async def wallet(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return WalletOut(
        balance=await balance_of(db, current_user.id),
        role=current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role),
        agent_level_id=current_user.agent_level_id,
        providers=list_providers(await payment_config(db)),
        recent=await ledger_of(db, current_user.id, limit=10),
        account_quota=await message_quota.balance_of(db, current_user.id),
    )


@router.get("/ledger", response_model=list[LedgerOut])
async def my_ledger(
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await ledger_of(db, current_user.id, skip=skip, limit=limit)
    return [LedgerOut(**r) for r in rows]


# ---------------------------------------------------------------- 用户侧：商品


@router.get("/packages", response_model=list[PackageOut])
async def list_packages(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(QuotaPackage)
            .where(QuotaPackage.enabled.is_(True))
            .order_by(QuotaPackage.sort_order.asc(), QuotaPackage.id.asc())
        )
    ).scalars().all()
    return [
        PackageOut(
            id=r.id,
            name=r.name,
            scope=(r.scope or "bot"),
            messages=r.messages,
            price=r.price,
            days=r.days,
            description=r.description,
            enabled=bool(r.enabled),
        )
        for r in rows
    ]


@router.get("/quota", response_model=AccountQuotaOut, summary="账户共享消息额度")
async def account_quota(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """账户共享额度池：买账户级配额包加到这里，该账户下所有机器人通用。

    与机器人专属额度（``bots.quota``）是两个池，发送时先扣专属池、不够才落这里，
    一笔只扣一个池（见 ``services/message_quota.py``）。
    """
    return AccountQuotaOut(**await message_quota.snapshot(db, current_user.id))


@router.get("/agent/levels", response_model=list[LevelOut])
async def list_levels(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AgentLevel)
            .where(AgentLevel.enabled.is_(True))
            .order_by(AgentLevel.priority.desc(), AgentLevel.id.asc())
        )
    ).scalars().all()
    return [
        LevelOut(
            id=r.id,
            name=r.name,
            discount=r.discount,
            price=r.price,
            commission_rate=r.commission_rate or 0.0,
            priority=r.priority or 0,
            enabled=bool(r.enabled),
        )
        for r in rows
    ]


# ---------------------------------------------------------------- 用户侧：订单


@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: OrderCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    title, amount, snapshot = await _resolve_product(db, current_user, payload)
    discount = await _discount_of(db, current_user)

    # 账户共享包不吃 bot_id（额度进账户池），别把无关字段写进快照
    if payload.bot_id and snapshot.get("scope", "bot") != "account":
        snapshot = {**snapshot, "bot_id": payload.bot_id}

    final_amount = round(amount, 2)
    order = Order(
        order_no=Order.generate_no(),
        user_id=current_user.id,
        kind=payload.kind,
        target_id=payload.target_id,
        target_snapshot=json.dumps(snapshot, ensure_ascii=False),
        title=title[:200],
        amount=round(amount / discount, 2) if discount else amount,
        discount=discount,
        final_amount=final_amount,
        status=OrderStatus.PENDING.value,
        provider="manual",
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return _order_out(order)


@router.post("/checkout", response_model=CheckoutOut, summary="商城一步下单并支付")
async def checkout(
    payload: CheckoutIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """商城「立即购买」：建单 + 直接给支付方式，不再让用户去账单页二次操作。

    ``channel=balance`` 当场扣余额并交付（余额不足 402，且**不留下**待付订单）；
    其余通道走易支付，返回二维码 / 跳转链接；通道不可用时订单留着等人工确认。
    价格一律后端算，前端传什么金额都没用（代理折扣会自动生效）。
    """
    title, amount, snapshot = await _resolve_product(
        db,
        current_user,
        OrderCreate(
            kind=payload.kind,
            target_id=payload.target_id,
            bot_id=payload.bot_id,
        ),
    )
    discount = await _discount_of(db, current_user)
    if payload.bot_id and snapshot.get("scope", "bot") != "account":
        snapshot = {**snapshot, "bot_id": payload.bot_id}

    final_amount = round(amount, 2)

    # 余额支付：先确认够不够，再建单——不够就别在库里留一张空订单
    if payload.channel == "balance":
        balance = await balance_of(db, current_user.id)
        if final_amount > balance + 1e-9:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=(
                    f"余额不足：本单 {final_amount:.2f} 元，当前余额 {balance:.2f} 元，"
                    f"还差 {round(final_amount - balance, 2):.2f} 元"
                ),
            )
        order = Order(
            order_no=Order.generate_no(),
            user_id=current_user.id,
            kind=payload.kind,
            target_id=payload.target_id,
            target_snapshot=json.dumps(snapshot, ensure_ascii=False),
            title=title[:200],
            amount=round(amount / discount, 2) if discount else amount,
            discount=discount,
            final_amount=final_amount,
            status=OrderStatus.PENDING.value,
            provider="balance",
            channel="balance",
        )
        db.add(order)
        await db.commit()
        await db.refresh(order)
        result = await _pay_with_balance(db, current_user, order)
        # 余额支付必须自己提交：``_pay_with_balance`` 只改内存，不 commit，
        # 漏了这一步整笔会随请求结束回滚（踩过：响应里额度已加，库里还是 0）
        await db.commit()
        await db.refresh(order)
        await schedule_paid_mail(db, order)
        return CheckoutOut(
            ok=True,
            mode="balance",
            order_id=order.id,
            order_no=order.order_no,
            status=order.status,
            title=order.title,
            amount=final_amount,
            channel="balance",
            message=f"已用余额支付 {final_amount:.2f} 元：{result}",
        )

    order = Order(
        order_no=Order.generate_no(),
        user_id=current_user.id,
        kind=payload.kind,
        target_id=payload.target_id,
        target_snapshot=json.dumps(snapshot, ensure_ascii=False),
        title=title[:200],
        amount=round(amount / discount, 2) if discount else amount,
        discount=discount,
        final_amount=final_amount,
        status=OrderStatus.PENDING.value,
        provider="yipay",
        channel=payload.channel,
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)

    # 0 元的商品（活动/赠送）不走网关，直接交付
    if final_amount <= 0:
        result = await _pay_with_balance(db, current_user, order)
        await db.commit()
        await db.refresh(order)
        return CheckoutOut(
            ok=True,
            mode="balance",
            order_id=order.id,
            order_no=order.order_no,
            status=order.status,
            title=order.title,
            amount=0.0,
            channel=payload.channel,
            message=result,
        )

    try:
        info = await _ask_gateway(order, db, payload.channel, request)
    except Exception as exc:  # noqa: BLE001 - 网关挂了不能把订单搞丢
        logger.warning("商城下单失败（%s）：%s", order.order_no, exc)
        return CheckoutOut(
            ok=True,
            mode="manual",
            order_id=order.id,
            order_no=order.order_no,
            status=order.status,
            title=order.title,
            amount=final_amount,
            channel=payload.channel,
            message="支付通道暂时不可用，订单已创建，请联系客服确认到账",
        )

    mode = info.get("mode", "qrcode")
    return CheckoutOut(
        ok=True,
        mode=mode if mode in ("qrcode", "jump", "manual") else "qrcode",
        order_id=order.id,
        order_no=order.order_no,
        status=order.status,
        title=order.title,
        amount=final_amount,
        channel=info.get("channel") or payload.channel,
        qr_text=info.get("qr_text"),
        pay_url=info.get("pay_url"),
        message=info.get("message", "付款后自动到账"),
    )


@router.get("/orders", response_model=list[OrderOut])
async def my_orders(
    order_status: str | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cond = [Order.user_id == current_user.id]
    if order_status:
        cond.append(Order.status == order_status)

    rows = (
        await db.execute(
            select(Order).where(*cond).order_by(Order.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return [_order_out(r) for r in rows]


@router.post("/orders/{order_id}/pay", response_model=PayOut)
async def pay_order(
    order_id: int,
    payload: PayIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    order = await db.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(status_code=400, detail=f"订单当前状态是 {order.status}，不能支付")

    provider = get_provider(payload.provider)
    order.provider = provider.key
    config = await payment_config(db)
    if payload.channel and payload.provider == "yipay":
        config["channel"] = payload.channel
    info = await provider.pay(order, config)

    # 免费商品（试用价 0）直接履约，不需要等确认
    if order.final_amount <= 0:
        result = await _mark_paid_and_fulfill(db, order)
        await db.commit()
        return PayOut(
            ok=True,
            order_no=order.order_no,
            status=order.status,
            mode="free",
            message=result,
            amount=0.0,
        )

    await db.commit()
    return PayOut(
        ok=True,
        order_no=order.order_no,
        status=order.status,
        mode=info.get("mode", "manual"),
        message=info.get("message", ""),
        amount=order.final_amount,
        pay_url=info.get("pay_url"),
        qr_text=info.get("qr_text"),
        channel=info.get("channel"),
    )


# ---------------------------------------------------------------- 站内支付（充值）


def _client_ip(request: Request | None) -> str:
    if request is None:
        return "127.0.0.1"
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "127.0.0.1"


async def _ask_gateway(order: Order, db: AsyncSession, channel: str, request: Request) -> dict:
    """向网关要支付信息，并把结果写回订单（刷新页面还能续付）。"""
    config = await payment_config(db)
    config["channel"] = channel
    provider = get_provider("yipay")
    info = await provider.create(order, config, client_ip=_client_ip(request))

    order.channel = info.get("channel") or channel
    order.pay_mode = info.get("mode")
    order.pay_info = info.get("qr_text") or info.get("pay_url")
    order.trade_no = info.get("trade_no")
    order.provider = "yipay"
    await db.commit()
    await db.refresh(order)
    return info


@router.post("/recharge", response_model=RechargeOut)
async def recharge(
    payload: RechargeIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一步充值：建单 + 直接拿支付信息（二维码/跳转），不再让用户去账单页二次支付。"""
    amount = round(float(payload.amount), 2)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="充值金额必须大于 0")

    order = Order(
        order_no=Order.generate_no(),
        user_id=current_user.id,
        kind=OrderKind.RECHARGE.value,
        title=f"账户充值 ¥{amount:.2f}",
        amount=amount,
        discount=1.0,
        final_amount=amount,
        status=OrderStatus.PENDING.value,
        provider="yipay",
        channel=payload.channel,
        target_snapshot=json.dumps({"amount": amount}, ensure_ascii=False),
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)

    info = await _ask_gateway(order, db, payload.channel, request)
    return RechargeOut(
        ok=True,
        order=_order_out(order),
        mode=info.get("mode", "qrcode"),
        qr_text=info.get("qr_text"),
        pay_url=info.get("pay_url"),
        channel=info.get("channel") or payload.channel,
        message=info.get("message", ""),
        amount=round(float(order.final_amount), 2),
        trade_no=info.get("trade_no"),
    )


@router.get("/orders/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """轮询用：前端付完款后拿它确认到账。"""
    order = await db.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="订单不存在")
    return _order_out(order)


@router.post("/orders/{order_id}/pay-with-balance", response_model=PayOut)
async def pay_order_with_balance(
    order_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用钱包余额付这一单（套餐 / 续费 / 配额包 / 插件都行）。

    余额够就直接扣款并当场交付；不够返回 400 + 「还差多少」，订单保持 pending，
    充值后可以再来付，不会产生重复扣款。
    """
    order = await db.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(status_code=400, detail=f"订单当前状态是 {order.status}，不能支付")

    result = await _pay_with_balance(db, current_user, order)
    await db.commit()
    await db.refresh(order)
    await schedule_paid_mail(db, order)
    return PayOut(
        ok=True,
        order_no=order.order_no,
        status=order.status,
        mode="balance",
        message=result,
        amount=order.final_amount,
    )


@router.post("/orders/{order_id}/pay-intent", response_model=RechargeOut)
async def pay_intent(
    order_id: int,
    payload: PayIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给「待支付」的老订单重新要一次支付信息（刷新页面/换通道后继续付）。"""
    order = await db.get(Order, order_id)
    if order is None or order.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.status != OrderStatus.PENDING.value:
        raise HTTPException(status_code=400, detail=f"订单当前状态是 {order.status}，不能支付")
    if order.final_amount <= 0:
        result = await _mark_paid_and_fulfill(db, order)
        await db.commit()
        return RechargeOut(
            ok=True,
            order=_order_out(order),
            mode="free",
            message=result,
            amount=0.0,
        )

    channel = payload.channel or order.channel or "alipay"
    info = await _ask_gateway(order, db, channel, request)
    return RechargeOut(
        ok=True,
        order=_order_out(order),
        mode=info.get("mode", "qrcode"),
        qr_text=info.get("qr_text"),
        pay_url=info.get("pay_url"),
        channel=info.get("channel") or channel,
        message=info.get("message", ""),
        amount=round(float(order.final_amount), 2),
        trade_no=info.get("trade_no"),
    )


# ---------------------------------------------------------------- 套餐（包月 / 包年）


def _plan_out(plan: Plan, current_code: str) -> PlanOut:
    try:
        features = json.loads(plan.features_json or "[]")
    except (TypeError, ValueError):
        features = []
    return PlanOut(
        id=plan.id,
        code=plan.code,
        name=plan.name,
        tagline=plan.tagline,
        price_month=round(float(plan.price_month or 0), 2),
        price_year=round(float(plan.price_year or 0), 2),
        monthly_sent_quota=int(plan.monthly_sent_quota or 0),
        bot_limit=int(plan.bot_limit or 0),
        plugin_limit=int(plan.plugin_limit or 0),
        features=[str(item) for item in features] if isinstance(features, list) else [],
        highlight=bool(plan.highlight),
        current=(plan.code == current_code),
    )


async def _plan_list(db: AsyncSession, user: User) -> PlanListOut:
    rows = (
        await db.execute(
            select(Plan).where(Plan.enabled.is_(True)).order_by(Plan.sort_order.asc(), Plan.id.asc())
        )
    ).scalars().all()
    snap = await plan_service.snapshot(db, user)
    current_code = (snap.get("plan") or {}).get("code") or "free"
    return PlanListOut(
        plans=[_plan_out(plan, current_code) for plan in rows],
        current_plan_code=current_code,
        plan_name=snap["plan_name"],
        expires_at=snap["expires_at"],
        period=snap["period"],
        month=snap["month"],
        period_kind=snap["period_kind"],
        period_start=snap["period_start"],
        period_end=snap["period_end"],
        period_label=snap["period_label"],
        sent=snap["sent"],
        received=snap["received"],
        allowance=snap["allowance"],
        remaining=snap["remaining"],
        over=snap["over"],
    )


@router.get("/plans", response_model=PlanListOut)
async def list_plans(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """售卖中的套餐 + 当前订阅 + 本月发送量（计费只看发送）。"""
    return await _plan_list(db, current_user)


@router.get("/subscription", response_model=PlanListOut)
async def my_subscription(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只要当前档位与用量，不带套餐目录（工作台/钱包角标用）。"""
    data = await _plan_list(db, current_user)
    data.plans = []
    return data


@router.post("/plans/{plan_id}/subscribe", response_model=SubscribeOut)
async def subscribe_plan(
    plan_id: int,
    payload: SubscribeIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """购买套餐：**当场下单当场给支付信息**，不用先去充值余额。

    免费套餐（价格 0）直接生效；付费套餐返回二维码/跳转，付完回调自动开通，
    有效期从「当前到期时间」往后接，不会因为提前续费而丢天数。
    """
    plan = await db.get(Plan, plan_id)
    if plan is None or not plan.enabled:
        raise HTTPException(status_code=404, detail="套餐不存在或已下架")

    period = payload.period if payload.period in ("month", "year") else "month"
    price = float(plan.price_year if period == "year" else plan.price_month or 0)
    price = round(price, 2)
    label = "年付" if period == "year" else "月付"

    order = Order(
        order_no=Order.generate_no(),
        user_id=current_user.id,
        kind=OrderKind.PLAN.value,
        title=f"{plan.name}（{label}）",
        amount=price,
        discount=1.0,
        final_amount=price,
        status=OrderStatus.PENDING.value,
        provider="free" if price <= 0 else "yipay",
        channel=payload.channel,
        target_snapshot=json.dumps({"plan_id": plan.id, "period": period}, ensure_ascii=False),
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)

    if price <= 0:
        result = await _mark_paid_and_fulfill(db, order)
        await db.commit()
        await db.refresh(order)
        sub = await plan_service.active_subscription(db, current_user.id)
        return SubscribeOut(
            ok=True,
            mode="free",
            message=result,
            order=_order_out(order),
            amount=0.0,
            expires_at=sub.end_at if sub else None,
        )

    # 想用钱包余额付：直接扣余额 + 当场开通，不弹二维码
    if payload.pay_with_balance:
        result = await _pay_with_balance(db, current_user, order)
        await db.commit()
        await db.refresh(order)
        await schedule_paid_mail(db, order)
        sub = await plan_service.active_subscription(db, current_user.id)
        return SubscribeOut(
            ok=True,
            mode="balance",
            message=result,
            order=_order_out(order),
            amount=price,
            expires_at=sub.end_at if sub else None,
        )

    info = await _ask_gateway(order, db, payload.channel, request)
    return SubscribeOut(
        ok=True,
        mode=info.get("mode", "qrcode"),
        message=info.get("message", ""),
        order=_order_out(order),
        qr_text=info.get("qr_text"),
        pay_url=info.get("pay_url"),
        channel=info.get("channel") or payload.channel,
        amount=price,
        trade_no=info.get("trade_no"),
    )


@router.post("/cards/redeem", response_model=RedeemOut)
async def redeem_card(
    payload: RedeemIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    code = payload.code.strip().upper()
    card = (
        await db.execute(select(AgentCard).where(AgentCard.code == code))
    ).scalar_one_or_none()
    if card is None:
        raise HTTPException(status_code=404, detail="卡密不存在")
    if card.used:
        raise HTTPException(status_code=400, detail="这张卡密已经被使用")
    if card.expire_at and card.expire_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="卡密已过期")

    # 套餐卡：不开通余额，直接按卡上绑的套餐下一笔 0 元订单并履约（到期时间照样往后接）
    if (card.type or "balance") == "plan":
        plan = await db.get(Plan, card.plan_id) if card.plan_id else None
        if plan is None:
            raise HTTPException(status_code=400, detail="这张卡密绑定的套餐已下架，请联系管理员")
        period = card.period if card.period in ("month", "year") else "month"
        label = "年付" if period == "year" else "月付"
        price = float(plan.price_year if period == "year" else plan.price_month or 0)
        order = Order(
            order_no=Order.generate_no(),
            user_id=current_user.id,
            kind=OrderKind.PLAN.value,
            title=f"{plan.name}（{label}·卡密）",
            amount=price,
            discount=1.0,
            final_amount=0.0,  # 卡密已经付过钱
            status=OrderStatus.PENDING.value,
            provider="card",
            channel="card",
            target_snapshot=json.dumps(
                {"plan_id": plan.id, "period": period, "card": code}, ensure_ascii=False
            ),
        )
        db.add(order)
        await db.flush()

        result = await _fulfill_paid(db, order)
        card.used = True
        card.used_by = current_user.id
        card.used_at = datetime.utcnow()
        await db.commit()

        sub = await plan_service.active_subscription(db, current_user.id)
        return RedeemOut(
            ok=True,
            amount=0.0,
            balance=await balance_of(db, current_user.id),
            message=f"兑换成功：{result}",
            plan_name=plan.name,
            expires_at=sub.end_at if sub else None,
        )

    # AI 额度卡：直接加 AI 额度，与买包共用同一条流水口径
    if (card.type or "balance") == "ai":
        from app.services import ai_credits

        tokens = int(card.tokens or 0)
        if tokens <= 0:
            raise HTTPException(
                status_code=400, detail="这张卡密没配置 AI 额度，请联系管理员"
            )

        order = Order(
            order_no=Order.generate_no(),
            user_id=current_user.id,
            kind=OrderKind.AI_PACK.value,
            title=f"AI 额度卡密 {code}",
            amount=0.0,
            discount=1.0,
            final_amount=0.0,  # 卡密已经付过钱
            status=OrderStatus.PENDING.value,
            provider="card",
            channel="card",
            target_snapshot=json.dumps(
                {"tokens": tokens, "card": code, "name": "AI 额度卡密"}, ensure_ascii=False
            ),
        )
        db.add(order)
        await db.flush()

        result = await _fulfill_paid(db, order)
        card.used = True
        card.used_by = current_user.id
        card.used_at = datetime.utcnow()
        await db.commit()

        ai_balance = await ai_credits.balance_of(db, current_user.id)
        return RedeemOut(
            ok=True,
            amount=0.0,
            balance=await balance_of(db, current_user.id),
            message=f"兑换成功：{result}",
            tokens=tokens,
            ai_balance=ai_balance,
        )

    await credit(
        db,
        current_user,
        float(card.balance or 0),
        kind=LedgerKind.RECHARGE,
        description=f"卡密充值 {code}",
    )
    card.used = True
    card.used_by = current_user.id
    card.used_at = datetime.utcnow()
    await db.commit()

    return RedeemOut(
        ok=True,
        amount=round(float(card.balance or 0), 2),
        balance=await balance_of(db, current_user.id),
        message=f"兑换成功，已入账 {float(card.balance or 0):.2f} 元",
    )


# ---------------------------------------------------------------- 管理侧：订单


@admin_router.get("/orders", response_model=list[OrderOut])
async def admin_orders(
    order_status: str | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if order_status:
        cond.append(Order.status == order_status)
    rows = (
        await db.execute(
            select(Order).where(*cond).order_by(Order.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return [_order_out(r) for r in rows]


@admin_router.post("/orders/{order_id}/confirm", response_model=OrderOut)
async def confirm_order(
    order_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """人工确认到账 —— manual 渠道下这一步就是「收到钱了」。"""
    if not await has_scope(db, current_user, "users.write"):
        raise HTTPException(status_code=403, detail="缺少 users.write 权限")

    order = await db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.status == OrderStatus.FULFILLED.value:
        raise HTTPException(status_code=400, detail="订单已经交付过了")
    if order.status == OrderStatus.CANCELLED.value:
        raise HTTPException(status_code=400, detail="订单已取消")

    try:
        result = await _mark_paid_and_fulfill(db, order)
    except InsufficientBalance as exc:
        raise http_402(exc)

    await record_audit(
        db,
        user=current_user,
        action="order.confirm",
        target=f"order:{order.order_no}",
        detail={"amount": order.final_amount, "kind": order.kind, "result": result},
    )
    await db.commit()
    # 人工确认到账也要给用户发一封交易通知（和在线支付同一条路径）
    await schedule_paid_mail(db, order)
    await db.refresh(order)
    return _order_out(order)


@admin_router.post("/orders/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(
    order_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "users.write"):
        raise HTTPException(status_code=403, detail="缺少 users.write 权限")
    order = await db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    if order.status == OrderStatus.FULFILLED.value:
        raise HTTPException(status_code=400, detail="已交付的订单不能取消，请走退款")

    order.status = OrderStatus.CANCELLED.value
    await record_audit(
        db, user=current_user, action="order.cancel", target=f"order:{order.order_no}", detail={}
    )
    await db.commit()
    await db.refresh(order)
    return _order_out(order)


# ---------------------------------------------------------------- 管理侧：商品与卡密


@admin_router.get("/packages", response_model=list[PackageOut])
async def admin_list_packages(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(QuotaPackage).order_by(QuotaPackage.sort_order.asc(), QuotaPackage.id.asc())
        )
    ).scalars().all()
    return [
        PackageOut(
            id=r.id, name=r.name, scope=(r.scope or "bot"), messages=r.messages,
            price=r.price, days=r.days,
            description=r.description, enabled=bool(r.enabled),
        )
        for r in rows
    ]


@admin_router.post("/packages", response_model=PackageOut, status_code=status.HTTP_201_CREATED)
async def create_package(
    payload: PackageIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "config.write"):
        raise HTTPException(status_code=403, detail="缺少 config.write 权限")
    row = QuotaPackage(
        name=payload.name,
        scope=payload.scope,
        messages=payload.messages,
        price=payload.price,
        days=payload.days,
        description=payload.description,
        enabled=payload.enabled,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return PackageOut(
        id=row.id, name=row.name, scope=(row.scope or "bot"), messages=row.messages,
        price=row.price, days=row.days,
        description=row.description, enabled=bool(row.enabled),
    )


@admin_router.patch("/packages/{package_id}", response_model=PackageOut)
async def update_package(
    package_id: int,
    payload: PackageIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "config.write"):
        raise HTTPException(status_code=403, detail="缺少 config.write 权限")
    row = await db.get(QuotaPackage, package_id)
    if row is None:
        raise HTTPException(status_code=404, detail="配额包不存在")
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return PackageOut(
        id=row.id, name=row.name, scope=(row.scope or "bot"), messages=row.messages,
        price=row.price, days=row.days,
        description=row.description, enabled=bool(row.enabled),
    )


@admin_router.delete("/packages/{package_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_package(
    package_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "config.write"):
        raise HTTPException(status_code=403, detail="缺少 config.write 权限")
    row = await db.get(QuotaPackage, package_id)
    if row is None:
        return
    await db.delete(row)
    await db.commit()


@admin_router.get("/agent/levels", response_model=list[LevelOut])
async def admin_list_levels(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AgentLevel).order_by(AgentLevel.priority.desc(), AgentLevel.id.asc())
        )
    ).scalars().all()
    return [
        LevelOut(
            id=r.id, name=r.name, discount=r.discount, price=r.price,
            commission_rate=r.commission_rate or 0.0, priority=r.priority or 0,
            enabled=bool(r.enabled),
        )
        for r in rows
    ]


@admin_router.post("/agent/levels", response_model=LevelOut, status_code=status.HTTP_201_CREATED)
async def create_level(
    payload: LevelIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "config.write"):
        raise HTTPException(status_code=403, detail="缺少 config.write 权限")
    exists = (
        await db.execute(select(AgentLevel).where(AgentLevel.name == payload.name))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="同名等级已存在")

    row = AgentLevel(
        name=payload.name,
        discount=payload.discount,
        price=payload.price,
        commission_rate=payload.commission_rate,
        priority=payload.priority,
        enabled=payload.enabled,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return LevelOut(
        id=row.id, name=row.name, discount=row.discount, price=row.price,
        commission_rate=row.commission_rate or 0.0, priority=row.priority or 0,
        enabled=bool(row.enabled),
    )


@admin_router.post("/agent/cards", response_model=list[CardOut], status_code=status.HTTP_201_CREATED)
async def generate_cards(
    payload: CardGenerateIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "config.write"):
        raise HTTPException(status_code=403, detail="缺少 config.write 权限")

    # 套餐卡要绑定一个真实在售的套餐；AI 卡要填 token；余额/配额卡必须有面额
    plan: Plan | None = None
    ai_tokens = 0
    if payload.type == "plan":
        plan = await db.get(Plan, payload.plan_id or 0)
        if plan is None or not plan.enabled:
            raise HTTPException(status_code=400, detail="套餐不存在或已下架，请先选一个在售套餐")
    elif payload.type == "ai":
        ai_tokens = int(payload.tokens or 0)
        if ai_tokens <= 0:
            raise HTTPException(status_code=400, detail="AI 额度卡必须填写 token 数量")
    elif payload.amount <= 0:
        raise HTTPException(status_code=400, detail="余额卡 / 配额卡必须填写面额")

    expire_at = (
        datetime.utcnow() + timedelta(days=payload.expire_days) if payload.expire_days else None
    )
    created: list[AgentCard] = []
    for _ in range(payload.count):
        card = AgentCard(
            code=AgentCard.generate_code()[:64],
            # AI 卡的「面额」是 token，钱那一栏留 0，免得对账时把它当成余额卡
            balance=0.0 if payload.type == "ai" else payload.amount,
            type=payload.type,
            # 套餐卡：兑换后直接按这个套餐 + 周期开通/续期
            plan_id=plan.id if plan else None,
            period=payload.period if plan else "month",
            tokens=ai_tokens,
            used=False,
            expire_at=expire_at,
        )
        db.add(card)
        created.append(card)

    await record_audit(
        db,
        user=current_user,
        action="agent.generate_cards",
        target=f"count:{payload.count}",
        detail={
            "amount": payload.amount,
            "type": payload.type,
            "tokens": ai_tokens,
            "plan": plan.name if plan else None,
            "period": payload.period if plan else None,
        },
    )
    await db.commit()
    for card in created:
        await db.refresh(card)

    return [
        CardOut(
            id=c.id, code=c.code, balance=c.balance, type=c.type or "balance",
            plan_id=c.plan_id, plan_name=plan.name if plan else None, period=c.period or "month",
            tokens=int(c.tokens or 0),
            used=bool(c.used), used_by=c.used_by, used_at=c.used_at,
            expire_at=c.expire_at, created_at=c.created_at,
        )
        for c in created
    ]


@admin_router.get("/agent/cards", response_model=list[CardOut])
async def list_cards(
    used: bool | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if used is not None:
        cond.append(AgentCard.used.is_(used))
    rows = (
        await db.execute(
            select(AgentCard).where(*cond).order_by(AgentCard.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()

    # 套餐卡列表要能看出「这张卡开的是哪个套餐」，批量查一次名字
    plan_ids = {c.plan_id for c in rows if c.plan_id}
    plan_names: dict[int, str] = {}
    if plan_ids:
        plans = (await db.execute(select(Plan).where(Plan.id.in_(plan_ids)))).scalars().all()
        plan_names = {p.id: p.name for p in plans}

    return [
        CardOut(
            id=c.id, code=c.code, balance=c.balance, type=c.type or "balance",
            plan_id=c.plan_id, plan_name=plan_names.get(c.plan_id), period=c.period or "month",
            tokens=int(c.tokens or 0),
            used=bool(c.used), used_by=c.used_by, used_at=c.used_at,
            expire_at=c.expire_at, created_at=c.created_at,
        )
        for c in rows
    ]


@admin_router.get("/adjust/target", response_model=dict)
async def adjust_target(
    user_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """调额度前先看清「要动的是谁」：钱包、AI 额度、名下机器人的消息配额。"""
    from app.models.bot import Bot
    from app.services import ai_credits

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    bots = (
        await db.execute(
            select(Bot).where(Bot.user_id == user.id).order_by(Bot.id.asc())
        )
    ).scalars().all()

    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email or "",
            "balance": round(float(user.balance or 0), 2),
            "role": getattr(user.role, "value", str(user.role)),
        },
        "ai_balance": await ai_credits.balance_of(db, user.id),
        "account_quota": await message_quota.balance_of(db, user.id),
        "bots": [
            {
                "id": b.id,
                "name": b.remark or b.bot_name or b.bot_appid,
                "appid": b.bot_appid,
                "quota": int(b.quota or 0),
                "quota_used": int(b.quota_used or 0),
            }
            for b in bots
        ],
    }


@admin_router.post("/adjust", response_model=dict)
async def adjust_balance(
    payload: AdjustIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """管理员调整额度：钱包余额 / AI 额度 / 机器人消息额度 / 账户共享消息额度。

    正数加、负数扣，四种额度各自留痕：

    - ``balance``：写 ``ledger``（资金流水）；
    - ``ai``：写 ``ai_credit_logs``（额度流水）；
    - ``quota``：直接改 ``bots.quota``，不改已用量；
    - ``account_quota``：改账户共享池 ``account_quotas.balance``（所有机器人通用）。
    """
    if not await has_scope(db, current_user, "users.write"):
        raise HTTPException(status_code=403, detail="缺少 users.write 权限")

    user = await db.get(User, payload.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    scope = payload.scope or "balance"
    amount = float(payload.amount or 0)
    if amount == 0:
        raise HTTPException(status_code=400, detail="调整数量不能为 0")

    # ------------------------------------------------ AI 额度
    if scope == "ai":
        from app.services import ai_credits

        delta = int(amount)
        if delta == 0:
            raise HTTPException(status_code=400, detail="AI 额度必须是整数（token）")

        if delta > 0:
            new_balance = await ai_credits.grant(
                db,
                user.id,
                delta,
                kind="adjust",
                description=payload.description or f"管理员调整 +{delta:,} token",
            )
        else:
            ok, new_balance = await ai_credits.try_consume(
                db,
                user.id,
                abs(delta),
                description=payload.description or f"管理员调整 {delta:,} token",
                kind="adjust",
            )
            if not ok:
                raise HTTPException(
                    status_code=400,
                    detail=f"扣减失败：当前额度只有 {new_balance:,} token，不够扣 {abs(delta):,}",
                )

        await record_audit(
            db,
            user=current_user,
            action="ai.adjust",
            target=f"user:{user.id}",
            detail={"delta": delta, "balance_after": new_balance, "description": payload.description},
        )
        await db.commit()
        return {
            "ok": True,
            "scope": "ai",
            "delta": delta,
            "ai_balance": new_balance,
            "message": f"AI 额度 {'+' if delta > 0 else ''}{delta:,}，当前 {new_balance:,} token",
        }

    # ------------------------------------------------ 机器人消息额度
    if scope == "quota":
        from app.models.bot import Bot

        if not payload.bot_id:
            raise HTTPException(status_code=400, detail="调整消息额度必须指定机器人")
        bot = await db.get(Bot, payload.bot_id)
        if bot is None or bot.user_id != user.id:
            raise HTTPException(status_code=404, detail="机器人不存在或不属于该用户")

        delta = int(amount)
        used = int(bot.quota_used or 0)
        before = int(bot.quota or 0)
        after = before + delta

        # 0 在系统里表示「不限」，所以往下扣不能扣到 0，否则会越扣越宽松。
        # 扣到已用量以下时，设成「刚好用尽」（已用 + 1）最符合直觉。
        if delta < 0 and after <= used:
            after = used + 1
            note = f"（已扣至用尽，当前已用 {used}，系统里 0 表示不限，故留 1 条余量）"
        else:
            note = ""

        bot.quota = max(0, after)
        if delta > 0:
            # 管理员加的量也当「花钱的额度」：套餐额度用尽时它能顶上，
            # 否则客服补的额度会被套餐闸吃掉
            bot.quota_purchased = (bot.quota_purchased or 0) + delta
        bot.last_error = None

        await record_audit(
            db,
            user=current_user,
            action="quota.adjust",
            target=f"bot:{bot.id}",
            detail={"delta": delta, "before": before, "after": bot.quota, "description": payload.description},
        )
        await db.commit()
        return {
            "ok": True,
            "scope": "quota",
            "delta": delta,
            "bot_id": bot.id,
            "quota": int(bot.quota or 0),
            "quota_used": used,
            "message": f"消息额度 {'+' if delta > 0 else ''}{delta:,}（{before:,} → {bot.quota:,}）{note}",
        }

    # ------------------------------------------------ 账户共享消息额度
    if scope == "account_quota":
        delta = int(amount)
        if delta == 0:
            raise HTTPException(status_code=400, detail="账户共享额度必须是整数（条）")

        before = await message_quota.balance_of(db, user.id)
        if delta > 0:
            after = await message_quota.grant(
                db,
                user.id,
                delta,
                description=payload.description or f"管理员调整 +{delta:,} 条",
            )
        else:
            ok, after = await message_quota.try_consume_account(db, user.id, abs(delta))
            if not ok:
                raise HTTPException(
                    status_code=400,
                    detail=f"扣减失败：账户共享额度只有 {after:,} 条，不够扣 {abs(delta):,}",
                )

        await record_audit(
            db,
            user=current_user,
            action="account_quota.adjust",
            target=f"user:{user.id}",
            detail={
                "delta": delta,
                "before": before,
                "after": after,
                "description": payload.description,
            },
        )
        await db.commit()
        return {
            "ok": True,
            "scope": "account_quota",
            "delta": delta,
            "account_quota": after,
            "message": (
                f"账户共享额度 {'+' if delta > 0 else ''}{delta:,}"
                f"（{before:,} → {after:,}）"
            ),
        }

    # ------------------------------------------------ 钱包余额
    try:
        if amount > 0:
            await credit(
                db,
                user,
                amount,
                kind=LedgerKind.ADJUST,
                description=payload.description,
            )
        else:
            await debit(
                db,
                user,
                abs(amount),
                kind=LedgerKind.ADJUST,
                description=payload.description,
            )
    except InsufficientBalance as exc:
        raise http_402(exc)

    await record_audit(
        db,
        user=current_user,
        action="wallet.adjust",
        target=f"user:{user.id}",
        detail={"amount": amount, "description": payload.description},
    )
    await db.commit()
    balance = await balance_of(db, user.id)
    return {
        "ok": True,
        "scope": "balance",
        "delta": amount,
        "balance": balance,
        "message": f"钱包余额 {'+' if amount > 0 else ''}{amount:.2f} 元，当前 {balance:.2f} 元",
    }


@admin_router.get("/ledger", response_model=list[LedgerOut])
async def admin_ledger(
    user_id: int | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if user_id:
        cond.append(Ledger.user_id == user_id)
    rows = (
        await db.execute(
            select(Ledger).where(*cond).order_by(Ledger.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return [
        LedgerOut(
            id=r.id, order_id=r.order_id, kind=r.kind, amount=round(r.amount, 2),
            balance_after=round(r.balance_after, 2), description=r.description,
            created_at=r.created_at,
        )
        for r in rows
    ]
