"""「买了额度包就能继续发」的验收：套餐月额度用尽是「拦」还是「放」。

新语义：套餐本周期额度用尽时，**只要这单由「花钱买的额度」付就放行**——
账户共享池还有余额，或者机器人专属池里「买来的那部分」（``bots.quota_purchased``）还有剩。
放行时只计量不拦（``plans.consume_send(..., enforce=False)``，``sent`` 会超过 ``allowance``，
``/billing/plans`` 的 ``over`` 就是超出的条数）；两个池都没有付费余量才照旧拦。

8 条断言：
1. 顶满 + 账户 0 + 专属只有附赠额度 → 进程内拒绝；端到端 skipped，原因含「本周期」「额度包（商城）」；
2. 顶满 + 账户池 5 → 进程内 ``pool=="account"``；端到端不被额度拦；
3. 顶满 + ``quota=100/used=90/purchased=100`` → ``purchased_remaining==10``、``pool=="bot"``、端到端不被拦；
4. 顶满 + ``quota=100/used=100/purchased=0`` → ``purchased_remaining==0``、端到端仍 skipped；
5. 计量不拦：放行后 ``sent`` +1 且 ``over >= 1``；
6. ``consume_send`` 单测：``enforce=False`` 允许并 +1，``enforce=True`` 仍拒；
7. 买专属包 → ``bots.quota_purchased`` += messages；
8. 管理员 ``adjust scope=quota`` 正数同步加 ``quota_purchased``，负数不动它。

跑法（backend 目录，后端在 8000 跑着）：

    python tests/pack_bypass_test.py

口径：本机机器人凭据是假的，``deliver()`` 必失败且 dispatcher 会 ``refund_send`` 退回，
所以「扣哪个池」用进程内 ``message_quota.charge_send`` 验（分发链路调的就是它），
端到端只验「有没有被额度拦」。
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402
from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
SECRET = "S" * 32

BOT_PACK_MESSAGES = 500
BOT_PACK_PRICE = 30.0

ok_count = 0
fail_count = 0

_KEEP = object()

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


async def set_period_sent(user_id: int, sent: int) -> str:
    """把「当前额度周期」的已发量顶到 sent（周期跟着订阅走）。"""
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.plan import UsageMonth
    from app.services import plans as plan_service

    async with AsyncSessionLocal() as session:
        key = (await plan_service.current_period(session, user_id))["key"]
        row = (
            await session.execute(
                select(UsageMonth).where(
                    UsageMonth.user_id == user_id, UsageMonth.month == key
                )
            )
        ).scalar_one_or_none()
        if row is None:
            session.add(UsageMonth(user_id=user_id, month=key, sent=sent, received=0))
        else:
            row.sent = sent
        await session.commit()
        return key


async def set_bot_pool(
    appid: str, *, quota=_KEEP, used=_KEEP, purchased=_KEEP
) -> dict:
    """改专属池：quota / quota_used / quota_purchased。"""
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
        await session.commit()
        return {
            "id": bot.id,
            "quota": int(bot.quota or 0),
            "used": int(bot.quota_used or 0),
            "purchased": int(getattr(bot, "quota_purchased", 0) or 0),
        }


async def read_bot(appid: str) -> dict:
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
        }


async def set_account(user_id: int, balance: int) -> dict:
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        await session.execute(
            text(
                "INSERT INTO account_quotas "
                "(user_id, balance, total_granted, total_used, created_at, updated_at) "
                "VALUES (:uid, :bal, :bal, 0, now(), now()) "
                "ON CONFLICT ON CONSTRAINT uq_account_quota_user DO UPDATE SET "
                "  balance = EXCLUDED.balance, updated_at = now()"
            ),
            {"uid": user_id, "bal": int(balance)},
        )
        await session.commit()
        row = (
            await session.execute(
                text("SELECT balance FROM account_quotas WHERE user_id = :uid"),
                {"uid": user_id},
            )
        ).first()
        return {"balance": int(row[0])}


async def wipe_test_data(user_ids: list[int], bot_ids: list[int]) -> list[str]:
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


def charge_probe(appid: str, count: int = 1) -> dict:
    """直调 ``message_quota.charge_send``：扣哪个池 / 有没有付费余量。"""
    async def _run() -> dict:
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.bot import Bot
        from app.services import message_quota

        async with AsyncSessionLocal() as session:
            bot = (
                await session.execute(select(Bot).where(Bot.bot_appid == appid))
            ).scalar_one()
            # 先算「买来的还剩多少」：分发链路也是在这个位置算的
            purchased_left = message_quota.purchased_remaining(bot)
            allowed, pool, reason = await message_quota.charge_send(session, bot, count)
            snap = await message_quota.snapshot(session, bot.user_id)
            out = {
                "allowed": bool(allowed),
                "pool": pool,
                "reason": reason,
                "purchased_remaining": int(purchased_left),
                "balance": int(snap["balance"]),
                "quota_used": int(bot.quota_used or 0),
            }
            await session.commit()
            return out

    return run_db(_run())


def consume_plan_probe(
    user_id: int, allowance: int, count: int = 1, enforce: bool = True
) -> dict:
    """直调 ``plans.consume_send``：验 enforce=True/False 的差别。"""
    async def _run() -> dict:
        from app.db.base import AsyncSessionLocal
        from app.services import plans as plan_service

        async with AsyncSessionLocal() as session:
            ok, sent = await plan_service.consume_send(
                session, user_id, allowance, count, enforce=enforce
            )
            await session.commit()
            return {"ok": bool(ok), "sent": int(sent)}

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


def push(client: httpx.Client, appid: str, text: str = "ping") -> int:
    payload = {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "C2C_MESSAGE_CREATE",
        "d": {
            "id": f"msg-{uuid.uuid4().hex[:10]}",
            "content": text,
            "timestamp": str(int(time.time())),
            "author": {"id": "user-1", "username": "测试用户"},
        },
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    sig = Ed25519Signer(SECRET).sign_push(ts, raw)
    r = client.post(
        f"/api/v1/cb/{appid}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Signature-Ed25519": sig,
            "X-Signature-Timestamp": ts,
        },
    )
    return r.status_code


def wait_events(client: httpx.Client, headers: dict, bot_id: int, rounds: int = 25) -> list:
    rows: list = []
    for _ in range(rounds):
        time.sleep(1.0)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 5, "only_message": "true"},
        )
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        if rows and all(row["status"] != "received" for row in rows):
            return rows
    return rows


def send_and_wait(
    client: httpx.Client, headers: dict, appid: str, bot_id: int, text: str = "ping"
) -> dict:
    code = push(client, appid, text)
    rows = wait_events(client, headers, bot_id)
    event = dict(rows[0]) if rows else {"status": "none", "error": "没拿到事件"}
    event["_http"] = code
    return event


def quota_blocked(event: dict) -> bool:
    return "额度" in (event.get("error") or "")


def plan_list(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/plans", headers=headers)
    return r.json() if r.status_code == 200 else {}


def add_balance(client: httpx.Client, su: dict, user_id: int, amount: float) -> bool:
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={
            "user_id": user_id,
            "amount": amount,
            "scope": "balance",
            "description": "放行测试充值",
        },
        headers=su,
    )
    return r.status_code == 200


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    su: dict = {}
    uh: dict = {}

    try:
        print("0) 准备：管理员 + 已订阅用户（套餐顶满）+ 机器人")
        su_name = f"pb_adm_{uuid.uuid4().hex[:8]}"
        register(client, su_name)
        admin_id = run_db(promote(su_name))
        check("管理员账号已提升", bool(admin_id), str(admin_id))
        if admin_id:
            created_users.append(admin_id)
        su = login(client, su_name)

        _, uh, buyer_id = new_account(client, "pb_buyer")
        check("买家账号可用", buyer_id > 0, str(buyer_id))
        check("买家充好余额", add_balance(client, su, buyer_id, 500), "adjust 失败")

        appid, bot_id = make_bot(client, uh, "1150", "放行测试机器人")
        r = client.post(
            "/api/v1/keywords/replies",
            json={"bot_id": bot_id, "keyword": "ping", "reply": "pong"},
            headers=uh,
        )
        check("配好 ping→pong 规则", r.status_code == 201, r.text[:160])

        data = plan_list(client, uh)
        basic = next((p for p in (data.get("plans") or []) if p.get("code") == "basic"), None)
        check("拿到基础版套餐", basic is not None, str(data.get("plans"))[:160])
        r = client.post(
            f"/api/v1/billing/plans/{basic['id']}/subscribe",
            json={"period": "month", "channel": "alipay", "pay_with_balance": True},
            headers=uh,
        )
        check("开通基础版（10000/周期）", r.status_code == 200 and r.json().get("mode") == "balance",
              r.text[:200])
        allowance = int(plan_list(client, uh).get("allowance") or 0)
        check("周期额度是 10000", allowance == 10000, str(allowance))
        run_db(set_period_sent(buyer_id, allowance))
        d0 = plan_list(client, uh)
        check("套餐已顶满（sent==allowance、over==0）",
              int(d0.get("sent") or 0) == allowance and int(d0.get("over") or 0) == 0,
              f"sent={d0.get('sent')} over={d0.get('over')}")

        # ------------------------------------------------ 1) 附赠额度不算付费额度
        print("1) 顶满 + 账户 0 + 专属只有附赠额度 → 拦")
        run_db(set_bot_pool(appid, quota=10, used=10, purchased=0))
        run_db(set_account(buyer_id, 0))
        p = charge_probe(appid)
        check("专属池耗尽 → 进程内拒绝", p["allowed"] is False, str(p)[:300])
        check("拒绝原因提到买额度包", "额度包" in p["reason"], p["reason"])
        check("附赠额度不算付费余量", p["purchased_remaining"] == 0, str(p["purchased_remaining"]))

        # 让专属池「还有附赠余量但没有买来的」：这单能扣到池子，但 plan 层要拦
        run_db(set_bot_pool(appid, quota=10, used=0, purchased=0))
        e = send_and_wait(client, uh, appid, bot_id)
        err = e.get("error") or ""
        check("端到端被跳过", e.get("status") == "skipped", f"{e.get('status')} / {err}")
        check("原因含「本周期」", "本周期" in err, err)
        check("原因含「额度包（商城）」", "额度包（商城）" in err, err)
        check("原因指向升级套餐或买包", "升级套餐" in err or "购买额度包" in err, err)
        check("被拦时 sent 不涨", int(plan_list(client, uh).get("sent") or 0) == allowance,
              str(plan_list(client, uh).get("sent")))

        # ------------------------------------------------ 2) 账户池有钱 → 放行
        print("2) 顶满 + 账户池 5 → 放行（扣账户池）")
        run_db(set_bot_pool(appid, quota=10, used=10, purchased=0))
        run_db(set_account(buyer_id, 5))
        p = charge_probe(appid)
        check("扣的是账户池", p["allowed"] and p["pool"] == "account", str(p)[:300])
        check("账户池 -1", p["balance"] == 4, str(p["balance"]))
        before = plan_list(client, uh)
        e = send_and_wait(client, uh, appid, bot_id)
        check("端到端不被额度拦", not quota_blocked(e),
              f"{e.get('status')} / {e.get('error')}")
        check("事件不是 skipped", e.get("status") != "skipped", str(e.get("status")))
        after = plan_list(client, uh)
        check("计量仍然 +1（不拦但计数）",
              int(after.get("sent") or 0) == int(before.get("sent") or 0) + 1,
              f"{before.get('sent')} → {after.get('sent')}")
        check("over 反映超出条数（>=1）", int(after.get("over") or 0) >= 1, str(after.get("over")))

        # ------------------------------------------------ 3) 专属池买来的还有剩 → 放行
        print("3) 顶满 + 专属池买来的还有剩 → 放行（扣专属池）")
        run_db(set_bot_pool(appid, quota=100, used=90, purchased=100))
        run_db(set_account(buyer_id, 0))
        p = charge_probe(appid)
        check("买来的还剩 10 条", p["purchased_remaining"] == 10, str(p["purchased_remaining"]))
        check("扣的是专属池", p["allowed"] and p["pool"] == "bot", str(p)[:300])
        check("专属池已用 +1", p["quota_used"] == 91, str(p["quota_used"]))
        before = plan_list(client, uh)
        e = send_and_wait(client, uh, appid, bot_id)
        check("端到端不被额度拦", not quota_blocked(e),
              f"{e.get('status')} / {e.get('error')}")
        after = plan_list(client, uh)
        check("计量 +1", int(after.get("sent") or 0) == int(before.get("sent") or 0) + 1,
              f"{before.get('sent')} → {after.get('sent')}")
        check("over 继续累加（>=2）", int(after.get("over") or 0) >= 2, str(after.get("over")))

        # ------------------------------------------------ 4) 附赠用光且没买过 → 仍拦
        print("4) 顶满 + quota=100/used=100/purchased=0 → 仍 skipped")
        run_db(set_bot_pool(appid, quota=100, used=100, purchased=0))
        run_db(set_account(buyer_id, 0))
        p = charge_probe(appid)
        check("买来的余量为 0", p["purchased_remaining"] == 0, str(p["purchased_remaining"]))
        check("进程内也是拒绝", p["allowed"] is False, str(p)[:300])
        e = send_and_wait(client, uh, appid, bot_id)
        check("端到端仍被跳过", e.get("status") == "skipped",
              f"{e.get('status')} / {e.get('error')}")
        check("原因仍提额度包", "额度包" in (e.get("error") or ""), e.get("error"))

        # ------------------------------------------------ 5) 计量不拦（consume_send 单测）
        print("5) consume_send：enforce=False 只计量不拦")
        _, uh2, user2_id = new_account(client, "pb_unit")
        run_db(set_period_sent(user2_id, 500))
        strict = consume_plan_probe(user2_id, 500, enforce=True)
        check("enforce=True 顶满时拒绝", strict["ok"] is False and strict["sent"] == 500, str(strict))
        loose = consume_plan_probe(user2_id, 500, enforce=False)
        check("enforce=False 放行且 sent=501", loose["ok"] is True and loose["sent"] == 501,
              str(loose))
        loose2 = consume_plan_probe(user2_id, 500, enforce=False)
        check("继续放行且 sent 继续涨", loose2["ok"] is True and loose2["sent"] == 502,
              str(loose2))

        # ------------------------------------------------ 6) 买包 → quota_purchased 增加
        print("6) 买专属包 → bots.quota_purchased += messages")
        r = client.post(
            "/api/v1/admin/billing/packages",
            json={
                "name": f"放行专属包{uuid.uuid4().hex[:4]}",
                "scope": "bot",
                "messages": BOT_PACK_MESSAGES,
                "price": BOT_PACK_PRICE,
                "days": 30,
            },
            headers=su,
        )
        check("创建专属包", r.status_code == 201, r.text[:200])
        bot_pkg = r.json().get("id") if r.status_code == 201 else None
        if bot_pkg:
            created_packages.append(bot_pkg)
        run_db(set_bot_pool(appid, quota=200, used=0, purchased=100))
        before_bot = run_db(read_bot(appid))
        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": bot_pkg, "bot_id": bot_id},
            headers=uh,
        )
        order_id = r.json().get("id") if r.status_code == 201 else None
        check("下单专属包", order_id is not None, r.text[:200])
        r = client.post(f"/api/v1/admin/billing/orders/{order_id}/confirm", headers=su)
        check("确认到账", r.status_code == 200, r.text[:200])
        after_bot = run_db(read_bot(appid))
        check("quota += messages",
              after_bot["quota"] == before_bot["quota"] + BOT_PACK_MESSAGES,
              f"{before_bot['quota']} → {after_bot['quota']}")
        check("quota_purchased 恰好 += messages",
              after_bot["purchased"] == before_bot["purchased"] + BOT_PACK_MESSAGES,
              f"{before_bot['purchased']} → {after_bot['purchased']}")

        # ------------------------------------------------ 7) adjust 正数同步加、负数不动
        print("7) adjust scope=quota：正数同步加 quota_purchased，负数不动")
        base = run_db(read_bot(appid))
        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "bot_id": bot_id, "amount": 50, "scope": "quota",
                  "description": "测试加专属额度"},
            headers=su,
        )
        check("管理员加额度 200", r.status_code == 200, r.text[:200])
        plus = run_db(read_bot(appid))
        check("quota +50", plus["quota"] == base["quota"] + 50,
              f"{base['quota']} → {plus['quota']}")
        check("quota_purchased +50", plus["purchased"] == base["purchased"] + 50,
              f"{base['purchased']} → {plus['purchased']}")
        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "bot_id": bot_id, "amount": -30, "scope": "quota",
                  "description": "测试扣专属额度"},
            headers=su,
        )
        check("管理员扣额度 200", r.status_code == 200, r.text[:200])
        minus = run_db(read_bot(appid))
        check("quota -30", minus["quota"] == plus["quota"] - 30,
              f"{plus['quota']} → {minus['quota']}")
        check("负数不动 quota_purchased", minus["purchased"] == plus["purchased"],
              f"{plus['purchased']} → {minus['purchased']}")
        check("没有 quota_purchased > quota 的脏数据", minus["purchased"] <= minus["quota"],
              f"purchased={minus['purchased']} quota={minus['quota']}")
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
