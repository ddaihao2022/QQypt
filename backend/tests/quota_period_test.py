"""额度周期跟着订阅走 + 额度包有效期（“额度充值日期以订阅日期为基准”的验收）。

覆盖 8 条语义（Lead 给的清单）：

1. 无订阅 → 自然月周期：``period_kind=calendar``，``month=YYYY-MM``；
2. 订阅后 → ``period_kind=subscription``，``month=S%y%m%d``，``period_start`` 落在
   ``[订阅 start, now]``，``period_label`` 含两个日期；
3. 同一订阅周期内发送 → ``sent`` 累加，且不再往自然月旧行写数；
4. 买账户包（有订阅）→ ``/billing/quota.expires_at == 订阅 end_at``；无订阅 → ≈ 今天 + 包天数；
5. 买专属包 → ``bots/{id}/quota.quota_expires_at == 订阅 end_at``；
6. 池 ``expires_at`` 改成过去 → ``charge_send`` 被拒，原因含「到期」「顺延」，余额不变；
7. 再开通/续费套餐 → 池 ``expires_at`` 顺延到新 ``end_at``，扣费恢复（专属池也验）；
8. 重复买包不会把有效期提前（已有更晚日期 → 保留更晚）。

跑法（backend 目录，后端在 8000 跑着）：

    python tests/quota_period_test.py

口径说明：本机机器人凭据是假的，``deliver()`` 会失败并把额度按原池退回，所以
「扣费决策」用 ``run_db()`` + ``AsyncSessionLocal`` 直调 ``message_quota.charge_send`` /
``plans.consume_send``（分发链路调的就是这两个函数），HTTP 只用来验周期/有效期的对外口径。
"""
from __future__ import annotations

import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
SECRET = "S" * 32

ACCOUNT_PACK_MESSAGES = 1000
ACCOUNT_PACK_PRICE = 36.0
ACCOUNT_PACK_DAYS = 45  # 故意和订阅月付的 30 天不同，好区分「跟订阅」还是「跟包天数」
BOT_PACK_MESSAGES = 500
BOT_PACK_PRICE = 30.0
BOT_PACK_DAYS = 20

ok_count = 0
fail_count = 0

_KEEP = object()  # 侧信道改数据时的「这个字段别动」占位

created_bots: list[int] = []
created_packages: list[int] = []
created_users: list[int] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name}  {str(extra)[:300]}")


def utcnow() -> datetime:
    """naive UTC（后端与 DB 都是这个口径，比较时别混 tz-aware）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_dt(value) -> datetime | None:
    """接口里的时间串 → naive UTC datetime（DB 里存的就是 naive UTC）。"""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def close_enough(a: datetime | None, b: datetime | None, seconds: float = 2.0) -> bool:
    if a is None or b is None:
        return False
    return abs((a - b).total_seconds()) <= seconds


# ---------------------------------------------------------------- DB 侧信道


async def promote(username: str) -> int | None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.user import User, UserRole

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if row is None:
            return None
        row.role = UserRole.ADMIN
        await session.commit()
        return row.id


async def read_subscription(user_id: int) -> dict | None:
    """当前有效订阅（end_at 最大的那条）。"""
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.plan import Subscription

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(Subscription)
                .where(Subscription.user_id == user_id, Subscription.status == "active")
                .order_by(Subscription.end_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return {
            "id": row.id,
            "plan_id": row.plan_id,
            "period": row.period,
            "start_at": row.start_at,
            "end_at": row.end_at,
        }


async def read_usage_rows(user_id: int) -> list[tuple[str, int, int]]:
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT month, sent, received FROM usage_months "
                    "WHERE user_id = :uid ORDER BY month"
                ),
                {"uid": user_id},
            )
        ).all()
        return [(str(r[0]), int(r[1] or 0), int(r[2] or 0)) for r in rows]


async def set_bot_pool(
    appid: str, *, quota=_KEEP, used=_KEEP, expires=_KEEP
) -> dict:
    """改专属池（quota / quota_used / quota_expires_at）。"""
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        if quota is not _KEEP:
            bot.quota = int(quota)
        if used is not _KEEP:
            bot.quota_used = int(used)
        if expires is not _KEEP:
            bot.quota_expires_at = expires
        await session.commit()
        return {
            "id": bot.id,
            "quota": int(bot.quota or 0),
            "used": int(bot.quota_used or 0),
            "expires": bot.quota_expires_at,
        }


async def set_account(user_id: int, *, balance=_KEEP, expires=_KEEP) -> dict:
    """改账户共享池（balance / expires_at），没有行就先建。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        await session.execute(
            text(
                "INSERT INTO account_quotas "
                "(user_id, balance, total_granted, total_used, created_at, updated_at) "
                "VALUES (:uid, 0, 0, 0, now(), now()) "
                "ON CONFLICT ON CONSTRAINT uq_account_quota_user DO NOTHING"
            ),
            {"uid": user_id},
        )
        sets: list[str] = []
        params: dict = {"uid": user_id}
        if balance is not _KEEP:
            sets.append("balance = :bal")
            params["bal"] = int(balance)
        if expires is not _KEEP:
            sets.append("expires_at = :exp")
            params["exp"] = expires
        if sets:
            await session.execute(
                text(
                    f"UPDATE account_quotas SET {', '.join(sets)}, updated_at = now() "
                    "WHERE user_id = :uid"
                ),
                params,
            )
        await session.commit()
        row = (
            await session.execute(
                text("SELECT balance, expires_at FROM account_quotas WHERE user_id = :uid"),
                {"uid": user_id},
            )
        ).first()
        return {"balance": int(row[0]), "expires": row[1]}


async def wipe_test_data(user_ids: list[int], bot_ids: list[int]) -> list[str]:
    """清掉测试造的库内数据（订阅 / 用量 / 订单 / 流水 / 池 / 机器人 / 用户）。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    failures: list[str] = []
    bots = ",".join(str(int(i)) for i in bot_ids) or "0"
    uids = ",".join(str(int(i)) for i in user_ids) or "0"
    stmts = [
        f"DELETE FROM subscriptions WHERE user_id IN ({uids})",
        f"DELETE FROM usage_months WHERE user_id IN ({uids})",
        f"DELETE FROM bot_events WHERE bot_id IN ({bots})",
        f"DELETE FROM keyword_replies WHERE bot_id IN ({bots})",
        f"DELETE FROM message_quota_usage WHERE bot_id IN ({bots})",
        f"DELETE FROM orders WHERE user_id IN ({uids})",
        f"DELETE FROM ledger WHERE user_id IN ({uids})",
        f"DELETE FROM account_quotas WHERE user_id IN ({uids})",
        f"DELETE FROM bots WHERE user_id IN ({uids})",
        f"DELETE FROM users WHERE id IN ({uids})",
    ]
    async with AsyncSessionLocal() as session:
        for sql in stmts:
            try:
                await session.execute(text(sql))
                await session.commit()
            except Exception as exc:  # noqa: BLE001
                await session.rollback()
                failures.append(f"{sql.split()[2]}: {exc}")
    return failures


# ---------------------------------------------------------------- 进程内直调


def consume_plan_probe(user_id: int, allowance: int, count: int = 1) -> dict:
    """直调 ``plans.consume_send``：验「发送计入哪个周期」。"""
    async def _run() -> dict:
        from app.db.base import AsyncSessionLocal
        from app.services import plans as plan_service

        async with AsyncSessionLocal() as session:
            ok, sent = await plan_service.consume_send(session, user_id, allowance, count)
            period = await plan_service.current_period(session, user_id)
            await session.commit()
            return {"ok": bool(ok), "sent": int(sent), "key": period["key"]}

    return run_db(_run())


def charge_probe(appid: str, count: int = 1) -> dict:
    """直调 ``message_quota.charge_send``：验扣哪个池、是否因到期被冻。"""
    async def _run() -> dict:
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.bot import Bot
        from app.services import message_quota

        async with AsyncSessionLocal() as session:
            bot = (
                await session.execute(select(Bot).where(Bot.bot_appid == appid))
            ).scalar_one()
            allowed, pool, reason = await message_quota.charge_send(session, bot, count)
            snap = await message_quota.snapshot(session, bot.user_id)
            out = {
                "allowed": bool(allowed),
                "pool": pool,
                "reason": reason,
                "balance": int(snap["balance"]),
                "balance_expired": bool(snap["expired"]),
                "quota_used": int(bot.quota_used or 0),
            }
            await session.commit()
            return out

    return run_db(_run())


# ---------------------------------------------------------------- HTTP 工具


def register(client: httpx.Client, username: str) -> httpx.Response:
    return client.post(
        "/api/v1/auth/register", json={"username": username, "password": PASSWORD}
    )


def login(client: httpx.Client, username: str) -> dict:
    r = client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )
    return {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}


def new_account(client: httpx.Client, prefix: str) -> tuple[str, dict, int]:
    name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    register(client, name)
    headers = login(client, name)
    me = client.get("/api/v1/auth/me", headers=headers).json() or {}
    user_id = int(me.get("id") or 0)
    created_users.append(user_id)
    return name, headers, user_id


def make_bot(client: httpx.Client, headers: dict, prefix: str, remark: str) -> tuple[str, int]:
    appid = f"{prefix}{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": remark},
        headers=headers,
    )
    check(f"绑定机器人 {remark}", r.status_code == 201, r.text[:160])
    bot_id = r.json()["bot"]["id"] if r.status_code == 201 else 0
    if bot_id:
        created_bots.append(bot_id)
    return appid, bot_id


def plan_list(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/plans", headers=headers)
    return r.json() if r.status_code == 200 else {}


def acct(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def bot_quota(client: httpx.Client, headers: dict, bot_id: int) -> dict:
    r = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def add_balance(client: httpx.Client, su: dict, user_id: int, amount: float) -> bool:
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={
            "user_id": user_id,
            "amount": amount,
            "scope": "balance",
            "description": "周期测试充值",
        },
        headers=su,
    )
    return r.status_code == 200


def create_package(client: httpx.Client, su: dict, payload: dict) -> int | None:
    r = client.post("/api/v1/admin/billing/packages", json=payload, headers=su)
    pid = r.json().get("id") if r.status_code == 201 else None
    if pid:
        created_packages.append(pid)
    return pid


def buy_and_confirm(
    client: httpx.Client, uh: dict, su: dict, package_id: int, bot_id: int | None = None
) -> tuple[int, float]:
    body = {"kind": "quota_package", "target_id": package_id}
    if bot_id:
        body["bot_id"] = bot_id
    r = client.post("/api/v1/billing/orders", json=body, headers=uh)
    if r.status_code != 201:
        return 0, 0.0
    order_id = int(r.json()["id"])
    amount = float(r.json().get("final_amount") or 0)
    client.post(f"/api/v1/admin/billing/orders/{order_id}/confirm", headers=su)
    return order_id, amount


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    su: dict = {}
    uh: dict = {}

    try:
        print("0) 准备：管理员 + 订阅用户 + 未订阅用户 + 机器人")
        su_name = f"qp_adm_{uuid.uuid4().hex[:8]}"
        register(client, su_name)
        admin_id = run_db(promote(su_name))
        check("管理员账号已提升", bool(admin_id), str(admin_id))
        if admin_id:
            created_users.append(admin_id)
        su = login(client, su_name)

        _, uh, buyer_id = new_account(client, "qp_sub")
        _, uh2, buyer2_id = new_account(client, "qp_free")
        check("订阅用户/未订阅用户都可用", buyer_id > 0 and buyer2_id > 0, buyer_id)
        check("两个用户都充好余额",
              add_balance(client, su, buyer_id, 500) and add_balance(client, su, buyer2_id, 500),
              "adjust 失败")

        appid, bot_id = make_bot(client, uh, "1130", "周期测试机器人")

        data = plan_list(client, uh)
        plans = data.get("plans") or []
        basic = next((p for p in plans if p.get("code") == "basic"), None)
        check("拿到套餐目录与基础版", basic is not None, str([p.get("code") for p in plans])[:200])

        # ------------------------------------------------ 1) 无订阅 = 自然月
        print("1) 无订阅：自然月周期")
        d2 = plan_list(client, uh2)
        cal_key = time.strftime("%Y-%m")
        check("period_kind=calendar", d2.get("period_kind") == "calendar", str(d2)[:200])
        check("month 形如 YYYY-MM", bool(re.fullmatch(r"\d{4}-\d{2}", d2.get("month") or "")),
              d2.get("month"))
        check("month 就是本月", d2.get("month") == cal_key, f"{d2.get('month')} vs {cal_key}")
        ps = parse_dt(d2.get("period_start"))
        check("period_start 是本月 1 号 00:00",
              bool(ps and ps.day == 1 and ps.hour == 0 and ps.minute == 0), str(ps))
        pe = parse_dt(d2.get("period_end"))
        check("period_end 是下月 1 号", bool(pe and pe.day == 1 and pe > (ps or pe)), str(pe))
        label = d2.get("period_label") or ""
        check("period_label 含两个日期", " ~ " in label and label.count("-") >= 4, label)
        check("新用户本周期 sent=0", int(d2.get("sent") or 0) == 0, str(d2.get("sent")))

        # ------------------------------------------------ 2) 订阅后 = 订阅周期
        print("2) 订阅后：周期跟着订阅日走")
        r = client.post(
            f"/api/v1/billing/plans/{basic['id']}/subscribe",
            json={"period": "month", "channel": "alipay", "pay_with_balance": True},
            headers=uh,
        )
        check("用钱包余额开通基础版", r.status_code == 200 and r.json().get("mode") == "balance",
              r.text[:200])
        sub1 = run_db(read_subscription(buyer_id))
        check("订阅已落库", bool(sub1), str(sub1))
        check("月付是 30 天", bool(sub1 and (sub1["end_at"] - sub1["start_at"]) == timedelta(days=30)),
              str(sub1))

        d1 = plan_list(client, uh)
        check("period_kind=subscription", d1.get("period_kind") == "subscription", str(d1)[:200])
        check("month 形如 S%y%m%d", bool(re.fullmatch(r"S\d{6}", d1.get("month") or "")),
              d1.get("month"))
        check("month != 自然月键", d1.get("month") != cal_key, d1.get("month"))
        p_start = parse_dt(d1.get("period_start"))
        now = utcnow()
        check("period_start 落在 [订阅 start, now]",
              bool(sub1 and p_start and sub1["start_at"] - timedelta(seconds=1) <= p_start <= now),
              f"{p_start} / sub={sub1 and sub1['start_at']}")
        check("period_start == 订阅起租日",
              bool(sub1 and close_enough(p_start, sub1["start_at"])),
              f"{p_start} vs {sub1 and sub1['start_at']}")
        p_end = parse_dt(d1.get("period_end"))
        check("周期长度 30 天", bool(p_start and p_end and (p_end - p_start) == timedelta(days=30)),
              f"{p_start} → {p_end}")
        label1 = d1.get("period_label") or ""
        started = f"{(p_start or now):%Y-%m-%d}"
        ended = f"{((p_end or now) - timedelta(days=1)):%Y-%m-%d}"
        check("period_label 含起止两个日期", started in label1 and ended in label1, label1)
        check("订阅用户额度 = 基础版 10000", int(d1.get("allowance") or 0) == 10000,
              str(d1.get("allowance")))

        # ------------------------------------------------ 3) 同周期内发送累加
        print("3) 同一订阅周期内发送 → sent 累加（不再写自然月旧行）")
        p1 = consume_plan_probe(buyer_id, 10000)
        p2 = consume_plan_probe(buyer_id, 10000)
        check("第一次发送放行且 sent=1", p1["ok"] and p1["sent"] == 1, str(p1))
        check("第二次发送 sent=2", p2["ok"] and p2["sent"] == 2, str(p2))
        check("记在订阅周期键上", p2["key"] == d1.get("month"), f"{p2['key']} vs {d1.get('month')}")
        check("接口读到的 sent 也是 2", int(plan_list(client, uh).get("sent") or 0) == 2,
              str(plan_list(client, uh).get("sent")))
        rows = run_db(read_usage_rows(buyer_id))
        check("用量只落在 S 键行（自然月旧行不再计费）",
              len(rows) == 1 and rows[0][0].startswith("S") and rows[0][1] == 2, str(rows))

        # ------------------------------------------------ 4) 账户包有效期 = 订阅到期日
        print("4) 账户包：有效期跟订阅到期日（无订阅才用包天数）")
        acc_pkg = create_package(client, su, {
            "name": f"周期账户包{uuid.uuid4().hex[:4]}",
            "scope": "account",
            "messages": ACCOUNT_PACK_MESSAGES,
            "price": ACCOUNT_PACK_PRICE,
            "days": ACCOUNT_PACK_DAYS,
        })
        check("创建账户包", bool(acc_pkg), str(acc_pkg))
        order1, _amt = buy_and_confirm(client, uh, su, acc_pkg)
        check("订阅用户买账户包成功", order1 > 0, str(order1))
        q1 = acct(client, uh)
        exp1 = parse_dt(q1.get("expires_at"))
        check("账户池余额 +1000", int(q1.get("balance") or 0) == ACCOUNT_PACK_MESSAGES,
              str(q1.get("balance")))
        check("expires_at == 订阅 end_at", bool(sub1 and close_enough(exp1, sub1["end_at"])),
              f"{exp1} vs {sub1 and sub1['end_at']}")
        check("有效期不是「今天+包天数」", bool(exp1 and not close_enough(
            exp1, utcnow() + timedelta(days=ACCOUNT_PACK_DAYS), 3600)),
            f"{exp1} vs now+{ACCOUNT_PACK_DAYS}d")
        check("expired=false", q1.get("expired") is False, str(q1.get("expired")))

        order2, _amt2 = buy_and_confirm(client, uh2, su, acc_pkg)
        check("未订阅用户买账户包成功", order2 > 0, str(order2))
        q2 = acct(client, uh2)
        exp2 = parse_dt(q2.get("expires_at"))
        target2 = utcnow() + timedelta(days=ACCOUNT_PACK_DAYS)
        check(f"无订阅 → 有效期 ≈ 今天+{ACCOUNT_PACK_DAYS} 天",
              bool(exp2 and abs((exp2 - target2).total_seconds()) < 600),
              f"{exp2} vs {target2}")

        # ------------------------------------------------ 5) 专属包有效期 = 订阅到期日
        print("5) 专属包：机器人 quota_expires_at 跟订阅到期日")
        bot_pkg = create_package(client, su, {
            "name": f"周期专属包{uuid.uuid4().hex[:4]}",
            "scope": "bot",
            "messages": BOT_PACK_MESSAGES,
            "price": BOT_PACK_PRICE,
            "days": BOT_PACK_DAYS,
        })
        check("创建专属包", bool(bot_pkg), str(bot_pkg))
        order3, _amt3 = buy_and_confirm(client, uh, su, bot_pkg, bot_id=bot_id)
        check("订阅用户买专属包成功", order3 > 0, str(order3))
        bq = bot_quota(client, uh, bot_id)
        bexp = parse_dt(bq.get("quota_expires_at"))
        check("quota_expires_at == 订阅 end_at",
              bool(sub1 and close_enough(bexp, sub1["end_at"])),
              f"{bexp} vs {sub1 and sub1['end_at']}")
        check("不是「今天+包天数」", bool(bexp and not close_enough(
            bexp, utcnow() + timedelta(days=BOT_PACK_DAYS), 3600)),
            f"{bexp}")
        aexp = parse_dt(bq.get("account_quota_expires_at"))
        check("机器人接口也带 account_quota_expires_at",
              bool(sub1 and close_enough(aexp, sub1["end_at"])), f"{aexp}")

        # ------------------------------------------------ 6) 过期池被冻结
        print("6) 池过期 → 扣费被拒、原因含「到期」「顺延」、余额不变")
        past = utcnow() - timedelta(days=2)
        run_db(set_bot_pool(appid, quota=10, used=0, expires=past))
        run_db(set_account(buyer_id, balance=0))
        e1 = charge_probe(appid)
        check("专属池过期 → 拒绝", e1["allowed"] is False, str(e1)[:300])
        check("原因含「到期」", "到期" in e1["reason"], e1["reason"])
        check("原因含「顺延」", "顺延" in e1["reason"], e1["reason"])
        check("原因点明专属池被冻结", "机器人专属额度" in e1["reason"], e1["reason"])
        check("被拒后账户池没被扣", e1["balance"] == 0, str(e1["balance"]))

        run_db(set_bot_pool(appid, quota=10, used=10, expires=utcnow() + timedelta(days=5)))
        run_db(set_account(buyer_id, balance=900, expires=past))
        e2 = charge_probe(appid)
        check("账户池过期 → 拒绝", e2["allowed"] is False, str(e2)[:300])
        check("原因点明账户池被冻结", "账户共享额度已于" in e2["reason"], e2["reason"])
        check("原因带被冻结的条数", "900 条被冻结" in e2["reason"], e2["reason"])
        check("原因含「顺延」", "顺延" in e2["reason"], e2["reason"])
        check("被拒后余额仍是 900", e2["balance"] == 900, str(e2["balance"]))
        check("接口也标了 expired",
              acct(client, uh).get("expired") is True, str(acct(client, uh))[:200])

        # ------------------------------------------------ 7) 续费顺延 + 扣费恢复
        print("7) 再续费 → 池有效期顺延到新 end_at，扣费恢复")
        old_end = sub1["end_at"] if sub1 else None
        r = client.post(
            f"/api/v1/billing/plans/{basic['id']}/subscribe",
            json={"period": "month", "channel": "alipay", "pay_with_balance": True},
            headers=uh,
        )
        check("续费成功", r.status_code == 200 and r.json().get("mode") == "balance", r.text[:200])
        sub2 = run_db(read_subscription(buyer_id))
        check("新 end_at = 旧 end_at + 30 天",
              bool(old_end and sub2 and close_enough(sub2["end_at"], old_end + timedelta(days=30))),
              f"{old_end} → {sub2 and sub2['end_at']}")

        q3 = acct(client, uh)
        exp3 = parse_dt(q3.get("expires_at"))
        check("账户池 expires_at 顺延到新 end_at",
              bool(sub2 and close_enough(exp3, sub2["end_at"])), f"{exp3} vs {sub2 and sub2['end_at']}")
        check("账户池不再 expired", q3.get("expired") is False, str(q3.get("expired")))
        bq2 = bot_quota(client, uh, bot_id)
        bexp2 = parse_dt(bq2.get("quota_expires_at"))
        check("专属池 expires_at 也顺延到新 end_at",
              bool(sub2 and close_enough(bexp2, sub2["end_at"])), f"{bexp2} vs {sub2 and sub2['end_at']}")

        run_db(set_bot_pool(appid, quota=10, used=10))
        e3 = charge_probe(appid)
        check("账户池恢复可扣（扣的是账户池）", e3["allowed"] and e3["pool"] == "account",
              str(e3)[:300])
        check("账户池 -1", e3["balance"] == 899, str(e3["balance"]))
        run_db(set_bot_pool(appid, quota=10, used=0))
        e4 = charge_probe(appid)
        check("专属池恢复可扣（专属优先）", e4["allowed"] and e4["pool"] == "bot",
              str(e4)[:300])
        check("专属池已用 +1", e4["quota_used"] == 1, str(e4["quota_used"]))

        # ------------------------------------------------ 8) 重复买包不提前
        print("8) 重复买包不会把有效期提前")
        later = utcnow() + timedelta(days=365)
        run_db(set_account(buyer_id, expires=later))
        order4, _amt4 = buy_and_confirm(client, uh, su, acc_pkg)
        q4 = acct(client, uh)
        exp4 = parse_dt(q4.get("expires_at"))
        check("第二次买账户包成功", order4 > 0, str(order4))
        check("账户池保留更晚的有效期（不被订阅到期日提前）",
              bool(exp4 and close_enough(exp4, later, 5)), f"{exp4} vs {later}")
        check("额度仍然照加", int(q4.get("balance") or 0) == 899 + ACCOUNT_PACK_MESSAGES,
              str(q4.get("balance")))

        bot_later = utcnow() + timedelta(days=400)
        run_db(set_bot_pool(appid, expires=bot_later))
        before_quota = int(bot_quota(client, uh, bot_id).get("quota") or 0)
        order5, _amt5 = buy_and_confirm(client, uh, su, bot_pkg, bot_id=bot_id)
        bq3 = bot_quota(client, uh, bot_id)
        bexp3 = parse_dt(bq3.get("quota_expires_at"))
        check("第二次买专属包成功", order5 > 0, str(order5))
        check("专属池保留更晚的有效期",
              bool(bexp3 and close_enough(bexp3, bot_later, 5)), f"{bexp3} vs {bot_later}")
        check("专属额度照加",
              int(bq3.get("quota") or 0) == before_quota + BOT_PACK_MESSAGES,
              f"{before_quota} → {bq3.get('quota')}")
    finally:
        print("\n清理测试数据")
        for pid in created_packages:
            client.delete(f"/api/v1/admin/billing/packages/{pid}", headers=su)
        for bid in created_bots:
            client.delete(f"/api/v1/bots/{bid}", headers=uh)
        failures = run_db(wipe_test_data(created_users, created_bots))
        if failures:
            print(f"  [NOTE] 有几张表没清干净（不影响断言）：{failures}")
        else:
            print("  已清理：账号、机器人、订阅、用量、池、订单流水")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
