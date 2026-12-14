"""消息额度的唯一扣减入口：账户共享池 + 机器人专属池。

为什么需要这个模块
------------------
额度现在有两个池：

- **机器人专属池**：``bots.quota`` / ``bots.quota_used``，只有那台机器人能用；
- **账户共享池**：``account_quotas.balance``，该账户下所有机器人通用。

用户的核心诉求是「两个池不能重复扣费」，所以**一次发送必须只扣一个池**，
这个决策只能有一处实现，否则分散在分发链路里迟早会出现「专属扣 1 条、账户又扣 1 条」。
``charge_send()`` 就是那唯一一处，顺序是固定的四步（见其 docstring）。

并发口径
--------
两个池都用一条 ``UPDATE ... WHERE 余量 >= n RETURNING ...`` 完成，不做「先查后写」——
并发事件同时到达时，先查后写会超发/扣成负数（``plans.consume_send`` 踩过同一个坑）。
那条 ``UPDATE`` 会把这行锁到本事务提交，所以 ``RETURNING`` 读回的值一定是此刻的真相，
直接赋回内存里的 ``bot.quota_used`` 不会和并发事件互相覆盖（对方得等我们提交），
分发链路后面读到的也就是新值（额度预警邮件靠它判定）。
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import AccountQuota
from app.models.bot import Bot

logger = logging.getLogger(__name__)

__all__ = [
    "POOL_ACCOUNT",
    "POOL_BOT",
    "POOL_UNLIMITED",
    "account_expiry",
    "account_quotas_of",
    "balance_of",
    "charge_send",
    "ensure_account",
    "extend_account_expiry",
    "extend_bot_expiry",
    "grant",
    "purchased_remaining",
    "refund_send",
    "snapshot",
    "try_consume_account",
]

POOL_BOT = "bot"
POOL_ACCOUNT = "account"
#: ``bots.quota == 0`` 的老口径：不限量，两个池都不扣
POOL_UNLIMITED = "unlimited"


# ---------------------------------------------------------------- 账户池读写


async def ensure_account(session: AsyncSession, user_id: int) -> None:
    """拿到（必要时创建）账户共享池。

    用 ``ON CONFLICT DO NOTHING`` 而不是「先查后插」：同一个人两台机器人同时收到消息时
    会并发进来，先查后插必撞唯一键 ``uq_account_quota_user``。
    """
    await session.execute(
        pg_insert(AccountQuota)
        .values(user_id=user_id, balance=0, total_granted=0, total_used=0)
        .on_conflict_do_nothing(constraint="uq_account_quota_user")
    )


async def balance_of(session: AsyncSession, user_id: int) -> int:
    """账户共享池剩余条数；没账户就当 0，不隐式建行。"""
    row = (
        await session.execute(
            text("SELECT balance FROM account_quotas WHERE user_id = :uid"),
            {"uid": user_id},
        )
    ).first()
    return int(row[0]) if row else 0


async def grant(
    session: AsyncSession,
    user_id: int,
    messages: int,
    *,
    description: str = "",
    expires_at: datetime | None = None,
) -> int:
    """入账（买账户级配额包 / 管理员调账）。返回变动后的余额。调用方负责 commit。

    ``expires_at`` 是「额度有效期」：买包时传当前订阅到期日（没订阅就传购买日 + 天数）。
    已经有一个更晚的有效期就保留更晚的——重复买不该把已有的有效期缩短；
    传 ``None``（管理员调账）表示不动有效期。
    """
    messages = int(messages)
    if messages <= 0:
        raise ValueError("入账额度必须为正")

    await ensure_account(session, user_id)
    # 注意 ``CAST(:exp AS timestamp)``：NULL 参数在 CASE 里出现时 PG 推不出类型，
    # asyncpg 会直接报 AmbiguousParameterError（踩过一次），显式 cast 才是稳的。
    row = (
        await session.execute(
            text(
                "UPDATE account_quotas SET "
                "  balance = balance + :n, "
                "  total_granted = total_granted + :n, "
                "  expires_at = CASE "
                "    WHEN CAST(:exp AS timestamp) IS NULL THEN expires_at "
                "    WHEN expires_at IS NULL THEN CAST(:exp AS timestamp) "
                "    WHEN expires_at > CAST(:exp AS timestamp) THEN expires_at "
                "    ELSE CAST(:exp AS timestamp) END, "
                "  updated_at = now() "
                "WHERE user_id = :uid RETURNING balance"
            ),
            {"n": messages, "uid": user_id, "exp": expires_at},
        )
    ).first()
    after = int(row[0]) if row else messages
    if description:
        logger.info(
            "账户共享额度 +%s → %s（user=%s，%s）", messages, after, user_id, description
        )
    return after


async def try_consume_account(
    session: AsyncSession, user_id: int, messages: int = 1
) -> tuple[bool, int]:
    """原子扣账户池。返回 ``(是否扣成功, 扣完后的余额)``；不够或已过期就一个都不扣。"""
    messages = max(1, int(messages))
    row = (
        await session.execute(
            text(
                "UPDATE account_quotas SET "
                "  balance = balance - :n, "
                "  total_used = total_used + :n, "
                "  updated_at = now() "
                "WHERE user_id = :uid AND balance >= :n "
                "  AND (expires_at IS NULL OR expires_at > now()) "
                "RETURNING balance"
            ),
            {"n": messages, "uid": user_id},
        )
    ).first()
    if row is None:
        return False, await balance_of(session, user_id)
    return True, int(row[0])


async def account_expiry(session: AsyncSession, user_id: int) -> datetime | None:
    """账户池的到期时间（None = 不过期 / 没账户）。"""
    row = (
        await session.execute(
            text("SELECT expires_at FROM account_quotas WHERE user_id = :uid"),
            {"uid": user_id},
        )
    ).first()
    return row[0] if row else None


async def extend_account_expiry(
    session: AsyncSession, user_id: int, until: datetime
) -> None:
    """把账户池的到期时间顺延到 ``until``（只往后延，不动 ``None``=永久的）。

    订阅续费时调用：额度有效期跟着订阅走，续了费就不该因为「有效期到了」被冻结。
    """
    await session.execute(
        text(
            "UPDATE account_quotas SET expires_at = :until, updated_at = now() "
            "WHERE user_id = :uid AND expires_at IS NOT NULL AND expires_at < :until"
        ),
        {"uid": user_id, "until": until},
    )


async def extend_bot_expiry(session: AsyncSession, user_id: int, until: datetime) -> int:
    """把该用户名下所有专属额度的到期时间顺延到 ``until``，返回改了几台。"""
    result = await session.execute(
        text(
            "UPDATE bots SET quota_expires_at = :until "
            "WHERE user_id = :uid AND quota_expires_at IS NOT NULL "
            "  AND quota_expires_at < :until"
        ),
        {"uid": user_id, "until": until},
    )
    return int(result.rowcount or 0)


async def snapshot(session: AsyncSession, user_id: int) -> dict:
    """账户页 / 商城要的口径。"""
    row = (
        await session.execute(
            text(
                "SELECT balance, total_granted, total_used, expires_at "
                "FROM account_quotas WHERE user_id = :uid"
            ),
            {"uid": user_id},
        )
    ).first()
    expires_at = row[3] if row else None
    now = datetime.utcnow()
    return {
        "scope": "account",
        "balance": int(row[0]) if row else 0,
        "total_granted": int(row[1]) if row else 0,
        "total_used": int(row[2]) if row else 0,
        #: 额度有效期（跟着订阅到期日走；None = 不过期）
        "expires_at": expires_at,
        #: 过期后额度保留但不再参与扣费
        "expired": bool(expires_at and expires_at <= now),
    }


# ---------------------------------------------------------------- 发送扣费


def _remaining(bot: Bot) -> int:
    return max(0, int(bot.quota or 0) - int(bot.quota_used or 0))


def purchased_remaining(bot: Bot) -> int:
    """专属池里「还没用掉的花钱额度」有多少条（纯计算，不查库）。

    口径：随机器人附赠的默认额度（``quota - quota_purchased``）先烧，
    烧完才轮到买来的部分。所以：

    - ``bundled = max(0, quota - quota_purchased)``：附赠部分
    - ``consumed = quota_used``
    - 买来的已用 = ``max(0, consumed - bundled)``

    这个数只用来回答一个问题：**套餐月额度用尽时还能不能继续发**
    （用户口径「买了额度包就能继续发」）。扣费本身仍然走 ``charge_send``。
    """
    quota = int(bot.quota or 0)
    used = int(bot.quota_used or 0)
    purchased = int(getattr(bot, "quota_purchased", 0) or 0)
    if quota <= 0 or purchased <= 0:
        return 0
    bundled = max(0, quota - purchased)
    purchased_used = max(0, used - bundled)
    return max(0, purchased - purchased_used)


async def charge_send(
    session: AsyncSession, bot: Bot, count: int = 1
) -> tuple[bool, str, str]:
    """扣一次发送额度。返回 ``(是否放行, 扣的哪个池, 拒绝原因)``。

    顺序是固定的，**整笔只落一个池**：

    1. ``bot.quota == 0`` → 老口径「不限」，两个池都不扣，直接放行；
    2. 机器人专属池够本次条数（且未过期）→ 扣专属池；
    3. 否则账户共享池够（且未过期）→ 扣账户池（专属池一分不动）；
    4. 都不够 → 拒绝，原因里同时给出两个池的余量，告诉用户该买哪种包；
       若是因为到期被冻结，再加一句「额度有效期跟随订阅，续费后自动顺延」。

    为什么不拆成「专属扣几条 + 账户扣几条」：用户对账时无法解释，也不符合
    「不要和机器人专属额度包重复扣费」的诉求；不够就整笔拒绝，语义清楚。
    """
    count = max(1, int(count))
    bot_quota = int(bot.quota or 0)
    used = int(bot.quota_used or 0)
    now = datetime.utcnow()

    if bot_quota == 0:
        return True, POOL_UNLIMITED, ""

    bot_expires = getattr(bot, "quota_expires_at", None)
    bot_expired = bool(bot_expires and bot_expires <= now)

    # 1) 专属池：一条 SQL 判够不够并自增，过线就 rows=0
    #
    # 为什么不用 ORM update()：这里要同时拿到「扣完后的值」写回内存对象，
    # 而 ``UPDATE ... RETURNING`` 会把该行锁到本事务提交，读回的值一定是此刻的真相，
    # 直接赋给 ``bot.quota_used`` 不会和并发事件互相覆盖（对方得等我们提交）。
    if not bot_expired:
        row = (
            await session.execute(
                text(
                    "UPDATE bots SET quota_used = COALESCE(quota_used, 0) + :n "
                    "WHERE id = :bid AND quota > 0 "
                    "  AND quota - COALESCE(quota_used, 0) >= :n "
                    "  AND (quota_expires_at IS NULL OR quota_expires_at > now()) "
                    "RETURNING quota_used"
                ),
                {"n": count, "bid": bot.id},
            )
        ).first()
        if row is not None:
            bot.quota_used = int(row[0])
            return True, POOL_BOT, ""

    # 2) 账户共享池
    ok, account_left = await try_consume_account(session, bot.user_id, count)
    if ok:
        return True, POOL_ACCOUNT, ""

    account_expires = await account_expiry(session, bot.user_id)
    remain = _remaining(bot)
    reason = (
        f"机器人额度不足（已用 {used}/{bot_quota}，余 {remain} 条），"
        f"账户共享额度也不足（剩 {account_left} 条）："
        "充值或购买额度包后自动恢复"
    )
    frozen = []
    if bot_expired:
        frozen.append(f"机器人专属额度已于 {bot_expires:%Y-%m-%d} 到期（{bot_quota - used} 条被冻结）")
    if account_expires and account_expires <= now and account_left > 0:
        frozen.append(
            f"账户共享额度已于 {account_expires:%Y-%m-%d} 到期（{account_left} 条被冻结）"
        )
    if frozen:
        reason += "；" + "，".join(frozen) + "。额度有效期跟随订阅，续费后自动顺延"
    return False, "", reason


async def refund_send(session: AsyncSession, bot: Bot, pool: str, count: int = 1) -> None:
    """发送没成功（例如流式输出为空）时把额度还回原池，别让用户白掉。"""
    count = max(1, int(count))
    if pool == POOL_BOT:
        row = (
            await session.execute(
                text(
                    "UPDATE bots SET quota_used = GREATEST(COALESCE(quota_used, 0) - :n, 0) "
                    "WHERE id = :bid RETURNING quota_used"
                ),
                {"n": count, "bid": bot.id},
            )
        ).first()
        if row is not None:
            bot.quota_used = int(row[0])
    elif pool == POOL_ACCOUNT:
        await session.execute(
            text(
                "UPDATE account_quotas SET "
                "  balance = balance + :n, "
                "  total_used = GREATEST(total_used - :n, 0), "
                "  updated_at = now() "
                "WHERE user_id = :uid"
            ),
            {"n": count, "uid": bot.user_id},
        )
    # POOL_UNLIMITED：本来就没扣，什么都不用做


async def account_quotas_of(session: AsyncSession, user_ids: list[int]) -> dict[int, int]:
    """批量取多个账户的共享额度余额（工作台 / 后台列表用）。"""
    if not user_ids:
        return {}
    rows = (
        await session.execute(
            select(AccountQuota.user_id, AccountQuota.balance).where(
                AccountQuota.user_id.in_(user_ids)
            )
        )
    ).all()
    return {int(row[0]): int(row[1] or 0) for row in rows}
