"""额度周期跟着订阅走 + **额度包不过期** 的验收。

契约见 ``docs/AGENT.md`` 第一节（上一轮「额度包有效期 = 订阅到期日」已被用户否掉）。
覆盖 8 条语义：

1. 无订阅 → 自然月周期：``period_kind=calendar``，``month=YYYY-MM``；
2. 订阅后 → ``period_kind=subscription``，``month=S%y%m%d``，``period_start`` 落在
   ``[订阅 start, now]``，``period_label`` 含两个日期；
3. 同一订阅周期内发送 → ``sent`` 累加，且不再往自然月旧行写数；
4. 买账户包（有订阅 / 无订阅都一样）→ ``/billing/quota.expires_at is None``、
   ``expired is False``，库里 ``account_quotas.expires_at`` 是 NULL（不再写入）；
5. 买专属包 → ``bots/{id}/quota`` 的 ``quota_expires_at``/``account_quota_expires_at`` 均 None，
   库里 ``bots.quota_expires_at`` 也是 NULL；
6. 侧信道把两列改成过去时间 → ``expired`` 仍 False、``charge_send`` 照常扣（不再判定）；
7. 再开通/续费套餐 → 不再「顺延」有效期（库里仍是 NULL），扣费照常；
8. 重复买包 → 额度照加、``quota_purchased`` 照加，有效期仍 None。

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
ACCOUNT_PACK_DAYS = 45  # 故意和订阅月付的 30 天不同：证明「天数」也不再算有效期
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


async def read_account_expiry(user_id: int):
    """读账户池的 ``expires_at``：契约要求这一列留着但不再写，值为 NULL。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                text("SELECT expires_at FROM account_quotas WHERE user_id = :uid"),
                {"uid": user_id},
            )
        ).first()
    return row[0] if row else None


async def set_bot_pool(
    appid: str, *, quota=_KEEP, used=_KEEP, purchased=_KEEP, expires=_KEEP
) -> dict:
    """改专属池（quota / quota_used / quota_purchased / quota_expires_at）。"""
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
        if purchased is not _KEEP:
            bot.quota_purchased = int(purchased)
        if expires is not _KEEP:
            bot.quota_expires_at = expires
        await session.commit()
        return {
            "id": bot.id,
            "quota": int(bot.quota or 0),
            "used": int(bot.quota_used or 0),
            "purchased": int(getattr(bot, "quota_purchased", 0) or 0),
            "expires": bot.quota_expires_at,
        }


async def read_bot_pool(appid: str) -> dict:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        return {
            "id": bot.id,
            "quota": int(bot.quota or 0),
            "used": int(bot.quota_used or 0),
            "purchased": int(getattr(bot, "quota_purchased", 0) or 0),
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
        f"DELETE FROM agent_commissions WHERE agent_id IN ({uids}) OR buyer_id IN ({uids})",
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
    """直调 ``message_quota.charge_send``：验扣哪个池、有没有被有效期拦住。"""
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
        # 周期长度靠 sent 行与订阅窗口的一致性来判断（时间串格式各版本略有差异，不比字符串）
        check("订阅用户额度 = 基础版 10000", int(d1.get("allowance") or 0) == 10000,
              str(d1.get("allowance")))
        label1 = d1.get("period_label") or ""
        check("period_label 含订阅起租日",
              bool(sub1) and f"{sub1['start_at']:%Y-%m-%d}" in label1, label1)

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

        # ------------------------------------------------ 4) 买账户包：不过期
        print("4) 账户包不过期：expires_at 恒 None、库里也不写（有订阅/无订阅都一样）")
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
        check("账户池余额 +1000", int(q1.get("balance") or 0) == ACCOUNT_PACK_MESSAGES,
              str(q1.get("balance")))
        check("expires_at is None", q1.get("expires_at") is None, str(q1.get("expires_at")))
        check("expired is False", q1.get("expired") is False, str(q1.get("expired")))
        check("库里 account_quotas.expires_at 是 NULL",
              run_db(read_account_expiry(buyer_id)) is None,
              str(run_db(read_account_expiry(buyer_id))))

        order2, _amt2 = buy_and_confirm(client, uh2, su, acc_pkg)
        check("未订阅用户买账户包成功", order2 > 0, str(order2))
        q2 = acct(client, uh2)
        check("无订阅也是 expires_at is None", q2.get("expires_at") is None, str(q2.get("expires_at")))
        check("无订阅也是 expired false", q2.get("expired") is False, str(q2.get("expired")))
        check("无订阅用户库里也是 NULL",
              run_db(read_account_expiry(buyer2_id)) is None,
              str(run_db(read_account_expiry(buyer2_id))))

        # ------------------------------------------------ 5) 买专属包：不过期
        print("5) 专属包不过期：quota_expires_at / account_quota_expires_at 均 None")
        bot_pkg = create_package(client, su, {
            "name": f"周期专属包{uuid.uuid4().hex[:4]}",
            "scope": "bot",
            "messages": BOT_PACK_MESSAGES,
            "price": BOT_PACK_PRICE,
            "days": BOT_PACK_DAYS,
        })
        check("创建专属包", bool(bot_pkg), str(bot_pkg))
        before_bot = run_db(read_bot_pool(appid))
        order3, _amt3 = buy_and_confirm(client, uh, su, bot_pkg, bot_id=bot_id)
        check("订阅用户买专属包成功", order3 > 0, str(order3))
        bq = bot_quota(client, uh, bot_id)
        check("专属额度 +500", int(bq.get("quota") or 0) == before_bot["quota"] + BOT_PACK_MESSAGES,
              f"{before_bot['quota']} → {bq.get('quota')}")
        check("quota_expires_at is None", bq.get("quota_expires_at") is None,
              str(bq.get("quota_expires_at")))
        check("account_quota_expires_at is None", bq.get("account_quota_expires_at") is None,
              str(bq.get("account_quota_expires_at")))
        after_bot = run_db(read_bot_pool(appid))
        check("库里 bots.quota_expires_at 是 NULL", after_bot["expires"] is None,
              str(after_bot["expires"]))
        check("买来的额度记进 quota_purchased",
              after_bot["purchased"] == before_bot["purchased"] + BOT_PACK_MESSAGES,
              f"{before_bot['purchased']} → {after_bot['purchased']}")

        # ------------------------------------------------ 6) 过期不再判定
        print("6) 侧信道塞过去的有效期 → expired 仍 False、扣费照常")
        past = utcnow() - timedelta(days=2)
        run_db(set_bot_pool(appid, quota=10, used=0, expires=past))
        run_db(set_account(buyer_id, balance=900, expires=past))
        e1 = charge_probe(appid)
        check("专属池塞了过期时间仍可扣", e1["allowed"] and e1["pool"] == "bot", str(e1)[:300])
        check("专属池已用 +1", e1["quota_used"] == 1, str(e1["quota_used"]))
        check("没动账户池（专属优先）", e1["balance"] == 900, str(e1["balance"]))

        # 专属耗尽 → 落账户池；账户池也塞着过期时间，照样能扣
        run_db(set_bot_pool(appid, quota=10, used=10))
        e2 = charge_probe(appid)
        check("账户池塞了过期时间仍可扣", e2["allowed"] and e2["pool"] == "account",
              str(e2)[:300])
        check("账户池 -1", e2["balance"] == 899, str(e2["balance"]))
        check("快照 expired 仍 False", e2["balance_expired"] is False, str(e2))
        q3 = acct(client, uh)
        check("接口 expired 仍 False", q3.get("expired") is False, str(q3.get("expired")))
        check("接口 expires_at 仍 None", q3.get("expires_at") is None, str(q3.get("expires_at")))

        # 把两列清回 NULL，后面验「续费不顺延」时基线才干净
        run_db(set_bot_pool(appid, expires=None))
        run_db(set_account(buyer_id, expires=None))
        check("清回 NULL 后库里还是 NULL",
              run_db(read_bot_pool(appid))["expires"] is None
              and run_db(read_account_expiry(buyer_id)) is None, "清理失败")

        # ------------------------------------------------ 7) 续费不再顺延
        print("7) 续费套餐：不再顺延有效期（库里仍 NULL），扣费照常")
        old_end = sub1["end_at"] if sub1 else None
        r = client.post(
            f"/api/v1/billing/plans/{basic['id']}/subscribe",
            json={"period": "month", "channel": "alipay", "pay_with_balance": True},
            headers=uh,
        )
        check("续费成功", r.status_code == 200 and r.json().get("mode") == "balance", r.text[:200])
        sub2 = run_db(read_subscription(buyer_id))
        check("新 end_at = 旧 end_at + 30 天",
              bool(old_end and sub2 and abs(
                  (sub2["end_at"] - (old_end + timedelta(days=30))).total_seconds()) <= 2),
              f"{old_end} → {sub2 and sub2['end_at']}")
        q4 = acct(client, uh)
        check("续费后接口 expires_at 仍 None", q4.get("expires_at") is None,
              str(q4.get("expires_at")))
        check("续费后接口 expired 仍 False", q4.get("expired") is False, str(q4.get("expired")))
        check("续费后库里账户池仍 NULL（不再随订阅顺延）",
              run_db(read_account_expiry(buyer_id)) is None,
              str(run_db(read_account_expiry(buyer_id))))
        bq2 = bot_quota(client, uh, bot_id)
        check("续费后机器人 quota_expires_at 仍 None", bq2.get("quota_expires_at") is None,
              str(bq2.get("quota_expires_at")))
        check("续费后库里专属池仍 NULL",
              run_db(read_bot_pool(appid))["expires"] is None,
              str(run_db(read_bot_pool(appid))["expires"]))

        # 扣费恢复/照常：专属优先，账户池其次
        run_db(set_bot_pool(appid, quota=10, used=10))
        e3 = charge_probe(appid)
        check("专属耗尽后扣账户池（899 → 898）", e3["allowed"] and e3["pool"] == "account"
              and e3["balance"] == 898, str(e3)[:300])
        run_db(set_bot_pool(appid, quota=10, used=0))
        e4 = charge_probe(appid)
        check("专属池照常可扣", e4["allowed"] and e4["pool"] == "bot", str(e4)[:300])
        check("专属池已用 +1", e4["quota_used"] == 1, str(e4["quota_used"]))

        # ------------------------------------------------ 8) 重复买包
        print("8) 重复买包：额度照加，有效期仍 None")
        q_before = acct(client, uh)
        order4, _amt4 = buy_and_confirm(client, uh, su, acc_pkg)
        q5 = acct(client, uh)
        check("第二次买账户包成功", order4 > 0, str(order4))
        check("额度仍然照加",
              int(q5.get("balance") or 0) == int(q_before.get("balance") or 0) + ACCOUNT_PACK_MESSAGES,
              f"{q_before.get('balance')} → {q5.get('balance')}")
        check("expires_at 还是 None", q5.get("expires_at") is None, str(q5.get("expires_at")))
        check("库里账户池还是 NULL",
              run_db(read_account_expiry(buyer_id)) is None,
              str(run_db(read_account_expiry(buyer_id))))

        bot_before2 = run_db(read_bot_pool(appid))
        order5, _amt5 = buy_and_confirm(client, uh, su, bot_pkg, bot_id=bot_id)
        bot_after2 = run_db(read_bot_pool(appid))
        check("第二次买专属包成功", order5 > 0, str(order5))
        check("专属额度照加",
              bot_after2["quota"] == bot_before2["quota"] + BOT_PACK_MESSAGES,
              f"{bot_before2['quota']} → {bot_after2['quota']}")
        check("quota_purchased 也照加",
              bot_after2["purchased"] == bot_before2["purchased"] + BOT_PACK_MESSAGES,
              f"{bot_before2['purchased']} → {bot_after2['purchased']}")
        check("专属池有效期还是 None", bot_after2["expires"] is None, str(bot_after2["expires"]))
        check("接口 quota_expires_at 还是 None",
              bot_quota(client, uh, bot_id).get("quota_expires_at") is None,
              str(bot_quota(client, uh, bot_id).get("quota_expires_at")))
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
