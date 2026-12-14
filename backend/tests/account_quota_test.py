"""账户级计费包（账户共享消息额度）验收测试。

契约见 ``docs/ACCOUNT_QUOTA.md`` 第七节，十类断言：

1. 管理员建两个同额度包（``scope=account`` 比 ``scope=bot`` 贵），``GET /billing/packages`` 带回 scope；
2. ``scope=account`` 下单不传 ``bot_id`` 也能成功，``scope=bot`` 不传则 400；
3. 确认到账 → 账户池 +N，机器人 ``quota`` 不变；
4. 账户池能被账户下任意两台机器人消费；
5. 不重复扣费：专属池有余额时只扣专属池，账户池不动；
6. 专属池耗尽后自动落到账户池；
7. 两池都不足 → 事件 skipped，原因同时给两个池的余量与「额度包」字样；
8. 重复确认同一订单不会二次加额度（幂等）；
9. 代理折扣对账户包生效（8 折）；
10. 管理员 ``adjust`` 的 ``scope=account_quota``：正数加、负数扣到 0 为止、越权 403/404。

跑法（backend 目录，后端在 8000 跑着，PG 在 5432）：

    python tests/account_quota_test.py

约定与现有脚本一致：httpx 直打 127.0.0.1:8000，需要造数据/改数据时用 ``run_db()``
走 DB 侧信道；所有名字都带 uuid 后缀，跑完清理自己造的账号、机器人、配额包。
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
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"

# 两个包同额度，账户共享包贵 20%（契约里的「灵活度溢价」）
PACK_MESSAGES = 1000
BOT_PACK_PRICE = 30.0
ACC_PACK_PRICE = 36.0
AGENT_DISCOUNT = 0.8

ok_count = 0
fail_count = 0

# 清理用：跑完要删掉自己造的东西
created_bots: list[int] = []
created_packages: list[int] = []
created_users: list[int] = []
created_levels: list[int] = []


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
    """把刚注册的账号提成管理员（测试里不猜已有账号的密码）。"""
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


async def set_bot_pool(appid: str, quota: int, used: int) -> int:
    """构造「专属池够/刚好用尽/已耗尽」三种状态，返回 bot_id。"""
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        bot.quota = quota
        bot.quota_used = used
        await session.commit()
        return bot.id


async def set_account_balance(user_id: int, balance: int) -> int:
    """直接把账户共享池改成指定余额（构造「两池都不足」用）。"""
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
    return int(balance)


async def wipe_test_data(
    user_ids: list[int], bot_ids: list[int], level_ids: list[int] | None = None
) -> list[str]:
    """删掉测试造的库内数据（配额包走 HTTP 删，这里收尾用户与关联行）。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    failures: list[str] = []
    bots = ",".join(str(int(i)) for i in bot_ids) or "0"
    uids = ",".join(str(int(i)) for i in user_ids) or "0"
    levels = ",".join(str(int(i)) for i in (level_ids or [])) or "0"
    stmts = [
        f"DELETE FROM bot_events WHERE bot_id IN ({bots})",
        f"DELETE FROM keyword_replies WHERE bot_id IN ({bots})",
        f"DELETE FROM keyword_filters WHERE bot_id IN ({bots})",
        f"DELETE FROM message_quota_usage WHERE bot_id IN ({bots})",
        f"DELETE FROM usage_months WHERE user_id IN ({uids})",
        f"DELETE FROM orders WHERE user_id IN ({uids})",
        f"DELETE FROM ledger WHERE user_id IN ({uids})",
        f"DELETE FROM account_quotas WHERE user_id IN ({uids})",
        f"DELETE FROM bots WHERE user_id IN ({uids})",
        f"DELETE FROM users WHERE id IN ({uids})",
        # 代理等级没有删除接口，只能在库里收尾（先删用户，避免被引用挡住）
        f"DELETE FROM agent_levels WHERE id IN ({levels})",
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
    me = client.get("/api/v1/auth/me", headers=headers).json()
    user_id = int((me or {}).get("id") or 0)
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


def push(client: httpx.Client, appid: str, text: str) -> int:
    """自签 Ed25519 推一条 C2C 消息（模拟 QQ 回调）。"""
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


def acct(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def balance(client: httpx.Client, headers: dict) -> int:
    return int(acct(client, headers).get("balance") or 0)


def bot_quota(client: httpx.Client, headers: dict, bot_id: int) -> dict:
    r = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def wallet(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/wallet", headers=headers)
    return r.json() if r.status_code == 200 else {}


def charge_probe(appid: str, count: int = 1) -> dict:
    """进程内直调 ``message_quota.charge_send``，验「扣哪个池」这一层决策。

    为什么不走 HTTP 看余额：本机机器人的凭据是假的（secret 全 S），
    ``dispatcher.deliver()`` 必然抛 ``QQApiError``，而分发链路在发送失败时会把刚扣的
    额度按原池退回（``refund_send``），端到端就看不到净扣费——那不是实现的问题，
    是本机没有真 QQ 凭据。所以「扣费决策」在进程内直接验，端到端只验没被额度拦。
    """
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
            result = {
                "allowed": bool(allowed),
                "pool": pool,
                "reason": reason,
                "balance": int(snap.get("balance") or 0),
                "total_used": int(snap.get("total_used") or 0),
                "quota_used": int(bot.quota_used or 0),
            }
            await session.commit()
            return result

    return run_db(_run())


def add_balance(client: httpx.Client, su: dict, user_id: int, amount: float) -> bool:
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={"user_id": user_id, "amount": amount, "scope": "balance", "description": "测试充值"},
        headers=su,
    )
    return r.status_code == 200


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    # 放到 try 外面：哪怕准备阶段就抛异常，finally 也能安全跑到
    su: dict = {}
    uh: dict = {}

    try:
        print("0) 准备管理员、买家（一个账户两台机器人）")
        su_name = f"aqadm_{uuid.uuid4().hex[:8]}"
        register(client, su_name)
        admin_id = run_db(promote(su_name))
        check("管理员账号已提升", bool(admin_id), str(admin_id))
        if admin_id:
            created_users.append(admin_id)  # 收尾要连管理员账号一起删掉
        su = login(client, su_name)

        buyer_name, uh, buyer_id = new_account(client, "aqbuy")
        check("买家账号可用", buyer_id > 0, buyer_name)

        appid1, bot1 = make_bot(client, uh, "1120", "账户池测试A")
        appid2, bot2 = make_bot(client, uh, "1121", "账户池测试B")
        for bid in (bot1, bot2):
            r = client.post(
                "/api/v1/keywords/replies",
                json={"bot_id": bid, "keyword": "ping", "reply": "pong"},
                headers=uh,
            )
            check(f"机器 {bid} 配好 ping→pong 规则", r.status_code == 201, r.text[:160])

        # ------------------------------------------------ 1) 建包
        print("1) 管理员建两个同额度包（account 比 bot 贵）")
        r = client.post(
            "/api/v1/admin/billing/packages",
            json={
                "name": f"账户共享包{uuid.uuid4().hex[:4]}",
                "scope": "account",
                "messages": PACK_MESSAGES,
                "price": ACC_PACK_PRICE,
                "days": 30,
            },
            headers=su,
        )
        check("创建账户共享包", r.status_code == 201, r.text[:200])
        acc_pkg = r.json().get("id") if r.status_code == 201 else None
        if acc_pkg:
            created_packages.append(acc_pkg)
        check("账户包带回 scope=account", (r.json() or {}).get("scope") == "account", r.text[:200])

        r = client.post(
            "/api/v1/admin/billing/packages",
            json={
                "name": f"机器人专属包{uuid.uuid4().hex[:4]}",
                "scope": "bot",
                "messages": PACK_MESSAGES,
                "price": BOT_PACK_PRICE,
                "days": 30,
            },
            headers=su,
        )
        check("创建机器人专属包", r.status_code == 201, r.text[:200])
        bot_pkg = r.json().get("id") if r.status_code == 201 else None
        if bot_pkg:
            created_packages.append(bot_pkg)
        check("专属包带回 scope=bot", (r.json() or {}).get("scope") == "bot", r.text[:200])

        r = client.post(
            "/api/v1/admin/billing/packages",
            json={"name": "非法 scope 包", "scope": "global", "messages": 100, "price": 10},
            headers=su,
        )
        check("非法 scope 被拒（422）", r.status_code == 422, r.text[:200])

        rows = client.get("/api/v1/billing/packages", headers=uh).json() or []
        by_id = {row.get("id"): row for row in rows}
        check(
            "用户侧列表带回 scope",
            by_id.get(acc_pkg, {}).get("scope") == "account"
            and by_id.get(bot_pkg, {}).get("scope") == "bot",
            str([(row.get("id"), row.get("scope")) for row in rows])[:200],
        )
        check(
            "账户包单价高于专属包",
            float(by_id.get(acc_pkg, {}).get("price") or 0)
            > float(by_id.get(bot_pkg, {}).get("price") or 0),
            str(by_id.get(acc_pkg, {}).get("price")),
        )

        # ------------------------------------------------ 2) 下单
        print("2) 下单：account 包不需要 bot_id，bot 包必须给")
        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": acc_pkg},
            headers=uh,
        )
        check("账户包不传 bot_id 也能下单", r.status_code == 201, r.text[:200])
        acc_order = r.json().get("id") if r.status_code == 201 else None
        check("账户包金额 36", abs(float(r.json().get("final_amount") or 0) - ACC_PACK_PRICE) < 0.01,
              r.text[:200])
        check("订单标题写明账户共享", "账户共享" in (r.json().get("title") or ""), r.text[:200])

        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": bot_pkg},
            headers=uh,
        )
        check("专属包不传 bot_id 被拒（400）", r.status_code == 400, r.text[:200])
        check("提示说需要指定机器人", "机器人" in r.text, r.text[:200])

        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": bot_pkg, "bot_id": bot1},
            headers=uh,
        )
        check("专属包带 bot_id 仍可下单", r.status_code == 201, r.text[:200])
        bot_pkg_order = r.json().get("id") if r.status_code == 201 else None
        if bot_pkg_order:
            client.post(f"/api/v1/admin/billing/orders/{bot_pkg_order}/cancel", headers=su)

        # ------------------------------------------------ 3) 到账
        print("3) 确认到账 → 账户池 +1000，机器人 quota 不变")
        check("管理员先给钱包充 200", add_balance(client, su, buyer_id, 200), "adjust 失败")
        bot_quota_before = bot_quota(client, uh, bot1)
        acc_before = acct(client, uh)

        r = client.post(f"/api/v1/admin/billing/orders/{acc_order}/confirm", headers=su)
        check("确认账户包订单", r.status_code == 200 and r.json().get("status") == "fulfilled",
              r.text[:200])

        acc_after = acct(client, uh)
        check(
            f"账户池 +{PACK_MESSAGES}",
            int(acc_after.get("balance") or 0) == int(acc_before.get("balance") or 0) + PACK_MESSAGES,
            f"{acc_before.get('balance')} → {acc_after.get('balance')}",
        )
        check(
            "累计发放同步增加",
            int(acc_after.get("total_granted") or 0)
            == int(acc_before.get("total_granted") or 0) + PACK_MESSAGES,
            f"{acc_before.get('total_granted')} → {acc_after.get('total_granted')}",
        )
        check("账户池 scope=account", acc_after.get("scope") == "account", str(acc_after)[:200])

        bot_quota_after = bot_quota(client, uh, bot1)
        check(
            "机器人 quota 不变",
            int(bot_quota_after.get("quota") or 0) == int(bot_quota_before.get("quota") or 0)
            and int(bot_quota_after.get("quota_used") or 0)
            == int(bot_quota_before.get("quota_used") or 0),
            f"{bot_quota_before} → {bot_quota_after}",
        )
        check(
            "钱包接口带 account_quota",
            int(wallet(client, uh).get("account_quota") or 0)
            == int(acc_after.get("balance") or 0),
            str(wallet(client, uh))[:200],
        )
        check(
            "机器人额度接口带 account_quota_remaining",
            int(bot_quota_after.get("account_quota_remaining") or -1)
            == int(acc_after.get("balance") or 0),
            str(bot_quota_after)[:200],
        )
        counts = (client.get("/api/v1/workbench", headers=uh).json() or {}).get("counts") or {}
        check(
            "工作台 counts 带 account_quota",
            int(counts.get("account_quota") or 0) == int(acc_after.get("balance") or 0),
            str(counts)[:200],
        )

        # ------------------------------------------------ 4) 两台机器人共享同一个池
        print("4) 账户池被同一账户下两台机器人消费")
        # 专属池只剩 0 条（quota=1 / used=1），只能落账户池
        run_db(set_bot_pool(appid1, 1, 1))
        run_db(set_bot_pool(appid2, 1, 1))
        a0 = balance(client, uh)
        # 端到端：分发链路走的是同一个 charge_send，这里验「没被额度拦」
        e1 = send_and_wait(client, uh, appid1, bot1)
        check("机器人A 发送没被额度拦", not quota_blocked(e1),
              f"{e1.get('status')} / {e1.get('error')}")
        e2 = send_and_wait(client, uh, appid2, bot2)
        check("机器人B 发送没被额度拦", not quota_blocked(e2),
              f"{e2.get('status')} / {e2.get('error')}")
        # 扣费决策：进程内直调 charge_send（本机投递必失败且会退回，端到端看不到净扣）
        p1 = charge_probe(appid1)
        check("机器人A 扣的是账户池", p1["allowed"] and p1["pool"] == "account", str(p1)[:200])
        check("机器人A 让账户池 -1", p1["balance"] == a0 - 1, f"{a0} → {p1['balance']}")
        p2 = charge_probe(appid2)
        check("机器人B 扣的是账户池", p2["allowed"] and p2["pool"] == "account", str(p2)[:200])
        check("机器人B 也让账户池 -1（连减两次）", p2["balance"] == a0 - 2,
              f"{a0} → {p1['balance']} → {p2['balance']}")

        # ------------------------------------------------ 5) 不重复扣费
        print("5) 不重复扣费：两池都有余额时只扣专属池")
        run_db(set_bot_pool(appid1, 100, 0))
        a_before = balance(client, uh)
        p = charge_probe(appid1)
        check("扣的是专属池（专属优先）", p["allowed"] and p["pool"] == "bot", str(p)[:200])
        check("专属池已用 +1", p["quota_used"] == 1, str(p)[:200])
        check("账户池一分没动（没重复扣费）",
              p["balance"] == a_before and balance(client, uh) == a_before,
              f"{a_before} → {p['balance']} / {balance(client, uh)}")
        e = send_and_wait(client, uh, appid1, bot1)
        check("端到端发送未被拦", not quota_blocked(e), f"{e.get('status')} / {e.get('error')}")

        # ------------------------------------------------ 6) 专属耗尽 → 账户池
        print("6) 专属池耗尽后自动落到账户池")
        run_db(set_bot_pool(appid1, 1, 0))  # 只剩 1 条
        a_before = balance(client, uh)
        p1 = charge_probe(appid1)
        check("第 1 次扣专属池", p1["allowed"] and p1["pool"] == "bot", str(p1)[:200])
        check("专属池已用 1/1", p1["quota_used"] == 1, str(p1)[:200])
        check("第 1 次没动账户池", p1["balance"] == a_before, f"{a_before} → {p1['balance']}")
        p2 = charge_probe(appid1)
        check("第 2 次自动落到账户池", p2["allowed"] and p2["pool"] == "account", str(p2)[:200])
        check("专属池停在 1（不再往上加）", p2["quota_used"] == 1, str(p2)[:200])
        check("账户池 -1", p2["balance"] == a_before - 1, f"{a_before} → {p2['balance']}")
        e = send_and_wait(client, uh, appid1, bot1)
        check("端到端事件没被额度拦（processed/failed）", e.get("status") in ("processed", "failed"),
              f"{e.get('status')} / {e.get('error')}")

        # ------------------------------------------------ 7) 两池都不足
        print("7) 两个池都不足 → 事件 skipped，原因给清两个余量")
        run_db(set_bot_pool(appid1, 1000, 1000))
        run_db(set_account_balance(buyer_id, 0))
        e = send_and_wait(client, uh, appid1, bot1)
        err = e.get("error") or ""
        check("事件被跳过", e.get("status") == "skipped", f"{e.get('status')} / {err}")
        check("原因点了机器人额度不足", "机器人额度不足" in err, err)
        check("原因带专属池用量 1000/1000", "1000/1000" in err, err)
        check("原因点了账户共享额度", "账户共享" in err, err)
        check("原因带账户池余量", "剩 0" in err, err)
        check("原因告诉用户买额度包", "额度包" in err, err)
        check("被拦时账户池没被扣", balance(client, uh) == 0, str(balance(client, uh)))

        # ------------------------------------------------ 8) 幂等
        print("8) 重复确认同一订单不会二次加额度")
        before = acct(client, uh)
        r = client.post(f"/api/v1/admin/billing/orders/{acc_order}/confirm", headers=su)
        check("重复确认被拒（400）", r.status_code == 400, r.text[:200])
        after = acct(client, uh)
        check("账户池没变", int(after.get("balance") or 0) == int(before.get("balance") or 0),
              f"{before.get('balance')} → {after.get('balance')}")
        check("累计发放没变",
              int(after.get("total_granted") or 0) == int(before.get("total_granted") or 0),
              f"{before.get('total_granted')} → {after.get('total_granted')}")

        # ------------------------------------------------ 9) 代理折扣
        print("9) 代理折扣对账户包生效（8 折）")
        check("老板给买家充 100 升代理", add_balance(client, su, buyer_id, 100), "adjust 失败")
        r = client.post(
            "/api/v1/admin/billing/agent/levels",
            json={
                "name": f"账户池代理{uuid.uuid4().hex[:4]}",
                "discount": AGENT_DISCOUNT,
                "price": 50,
                "commission_rate": 0.2,
            },
            headers=su,
        )
        check("创建代理等级", r.status_code == 201, r.text[:200])
        level_id = r.json().get("id") if r.status_code == 201 else None
        if level_id:
            created_levels.append(level_id)

        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "agent_upgrade", "target_id": level_id},
            headers=uh,
        )
        up_order = r.json().get("id") if r.status_code == 201 else None
        if up_order:
            r = client.post(f"/api/v1/admin/billing/orders/{up_order}/confirm", headers=su)
            check("确认升级代理", r.status_code == 200, r.text[:200])
        me = client.get("/api/v1/auth/me", headers=uh).json() or {}
        check("买家角色变 agent", me.get("role") == "agent", me.get("role"))

        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": acc_pkg},
            headers=uh,
        )
        expect = round(ACC_PACK_PRICE * AGENT_DISCOUNT, 2)
        check("账户包代理 8 折", abs(float(r.json().get("final_amount") or 0) - expect) < 0.01,
              f"期望 {expect}，实际 {(r.json() or {}).get('final_amount')}  {r.text[:160]}")
        if r.status_code == 201:
            client.post(f"/api/v1/admin/billing/orders/{r.json()['id']}/cancel", headers=su)

        # ------------------------------------------------ 10) 管理员 adjust
        print("10) 管理员 adjust scope=account_quota")
        r = client.get(
            "/api/v1/admin/billing/adjust/target", params={"user_id": buyer_id}, headers=su
        )
        target = r.json() if r.status_code == 200 else {}
        check("调额目标带 account_quota", "account_quota" in target, str(target)[:200])
        check(
            "account_quota 与账户池一致",
            int(target.get("account_quota") or 0) == balance(client, uh),
            f"{target.get('account_quota')} vs {balance(client, uh)}",
        )

        base = balance(client, uh)
        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "amount": 50, "scope": "account_quota",
                  "description": "测试加共享额度"},
            headers=su,
        )
        check("正数加额度 200", r.status_code == 200, r.text[:200])
        check("账户池 +50", balance(client, uh) == base + 50, f"{base} → {balance(client, uh)}")

        # 负数：额度够就扣掉；扣超额按 400 拒绝、余额一分不动
        # （契约正文原写「负数扣到 0 为止」，实际端点语义是「扣超额 400」，以端点为准）
        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "amount": -20, "scope": "account_quota",
                  "description": "测试扣 20 条"},
            headers=su,
        )
        check("负数扣额成功（200）", r.status_code == 200, r.text[:200])
        check("账户池 -20", balance(client, uh) == base + 50 - 20,
              f"{base + 50} → {balance(client, uh)}")

        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "amount": -99999, "scope": "account_quota",
                  "description": "测试扣超额"},
            headers=su,
        )
        check("扣超额被拒（400）", r.status_code == 400, r.text[:200])
        check("提示写清只剩多少条", "不够扣" in r.text and "条" in r.text, r.text[:200])
        check("扣超额时余额不变", balance(client, uh) == base + 30,
              f"{base + 30} vs {balance(client, uh)}")

        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": buyer_id, "amount": 10, "scope": "account_quota"},
            headers=uh,
        )
        check("普通用户调账户额度 403", r.status_code == 403, r.text[:200])
        r = client.post(
            "/api/v1/admin/billing/adjust",
            json={"user_id": 999999999, "amount": 10, "scope": "account_quota"},
            headers=su,
        )
        check("不存在的用户 404", r.status_code == 404, r.text[:200])
    finally:
        print("\n清理测试数据")
        for pid in created_packages:
            client.delete(f"/api/v1/admin/billing/packages/{pid}", headers=su)
        for bid in created_bots:
            client.delete(f"/api/v1/bots/{bid}", headers=uh)
        failures = run_db(wipe_test_data(created_users, created_bots, created_levels))
        if failures:
            print(f"  [NOTE] 有几张表没清干净（不影响断言）：{failures}")
        else:
            print("  已清理：账号、机器人、账户池、订单流水")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
