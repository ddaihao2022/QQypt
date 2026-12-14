"""商城直付验收：余额当场履约 / 余额不足 402 且不建单 / 扫码 pending / 代理折扣 / 额度包不过期。

契约见 ``docs/AGENT.md`` 第一、二节。断言分九段：

1. ``POST /billing/checkout`` + ``channel="balance"`` → ``mode="balance"``、``status="fulfilled"``、
   ``order_id``/``order_no`` 有值、账户池 +N、钱包扣款 == ``amount``、订单落库为 fulfilled；
2. 余额不足 → ``402``（detail 带差额），且 ``/billing/orders`` 前后数量不变（不留 pending 半成品）；
3. 扫码：``channel="alipay"`` 时本机 ``yipay_*`` 是空的 → ``mode="manual"`` 且订单 pending、额度不动；
   网关若真给了二维码/跳转，则 ``qr_text``/``pay_url`` 非空且订单同样 pending；
4. 代理折扣：挂 0.8 折等级的代理下单，``checkout`` 返回的 ``amount`` 是原价的 8 折；
5. ``agent_upgrade`` 也走同一个 checkout（余额支付当场变代理）；
6. 额度包不过期：``/billing/quota`` 的 ``expires_at is None``、``expired is False``，
   ``/bots/{id}/quota`` 的 ``quota_expires_at``/``account_quota_expires_at`` 均为 ``None``；
7. 库里两列确实没再被写（NULL），侧信道改成过去时间后也不再判定（``expired`` 仍 False、
   ``charge_send`` 照常扣）；
8. 人工确认 pending 订单 → 额度 +N；同一订单再 confirm 一次被拒（400），额度不重复加；
9. 全套跑完顺手确认工作台/钱包口径没被新端点带歪。

跑法（backend 目录，后端在 8000 跑着，PG 在 5432）：

    python tests/checkout_test.py

口径说明：本机机器人凭据是假的，``deliver()`` 必失败并把刚扣的额度退回，所以「扣不扣、扣哪个池」
用 ``run_db()`` + ``AsyncSessionLocal`` 直调 ``message_quota.charge_send``（分发链路调的就是它）验，
端到端只验「有没有被额度拦」。数据卫生：自建账号/机器人/额度包/代理等级/订单全清；
**不动** 12 个演示商品，也**不动** 3 个种子代理等级。
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
SECRET = "S" * 32

ACC_PACK_MESSAGES = 1000
ACC_PACK_PRICE = 36.0
BOT_PACK_MESSAGES = 500
BOT_PACK_PRICE = 30.0
AGENT_DISCOUNT = 0.8
AGENT_COMMISSION = 0.2
TOPUP = 200.0

ok_count = 0
fail_count = 0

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


def utcnow() -> datetime:
    """naive UTC（后端与 DB 都是这个口径）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def near(a, b, tol: float = 0.01) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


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


async def read_pool_expiry(user_id: int, appid: str) -> dict:
    """读两列「保留但不再写入」的有效期：正常都该是 None。"""
    from sqlalchemy import select, text

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        row = (
            await session.execute(
                text("SELECT expires_at FROM account_quotas WHERE user_id = :uid"),
                {"uid": user_id},
            )
        ).first()
        return {
            "bot_id": bot.id,
            "bot_expires": bot.quota_expires_at,
            "account_expires": row[0] if row else None,
        }


async def set_pool_expiry(user_id: int, appid: str, when: datetime | None) -> dict:
    """侧信道把两列改成指定时间（用来验「不再判定」）。"""
    from sqlalchemy import select, text

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        bot.quota_expires_at = when
        await session.execute(
            text(
                "INSERT INTO account_quotas "
                "(user_id, balance, total_granted, total_used, created_at, updated_at) "
                "VALUES (:uid, 0, 0, 0, now(), now()) "
                "ON CONFLICT ON CONSTRAINT uq_account_quota_user DO NOTHING"
            ),
            {"uid": user_id},
        )
        await session.execute(
            text(
                "UPDATE account_quotas SET expires_at = :exp, updated_at = now() "
                "WHERE user_id = :uid"
            ),
            {"uid": user_id, "exp": when},
        )
        await session.commit()
        return {"bot_expires": bot.quota_expires_at, "account_expires": when}


async def wipe_test_data(
    user_ids: list[int], bot_ids: list[int], level_ids: list[int] | None = None
) -> list[str]:
    """删掉测试造的库内数据（额度包走 HTTP 删，这里收尾账号与关联行）。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    failures: list[str] = []
    bots = ",".join(str(int(i)) for i in bot_ids) or "0"
    uids = ",".join(str(int(i)) for i in user_ids) or "0"
    levels = ",".join(str(int(i)) for i in (level_ids or [])) or "0"
    stmts = [
        f"DELETE FROM subscriptions WHERE user_id IN ({uids})",
        f"DELETE FROM usage_months WHERE user_id IN ({uids})",
        f"DELETE FROM bot_events WHERE bot_id IN ({bots})",
        f"DELETE FROM keyword_replies WHERE bot_id IN ({bots})",
        f"DELETE FROM message_quota_usage WHERE bot_id IN ({bots})",
        # 代理分成（本轮新表；老库没有这张表也不该让收尾报错）
        f"DELETE FROM agent_commissions WHERE agent_id IN ({uids}) OR buyer_id IN ({uids})",
        f"DELETE FROM orders WHERE user_id IN ({uids})",
        f"DELETE FROM ledger WHERE user_id IN ({uids})",
        f"DELETE FROM account_quotas WHERE user_id IN ({uids})",
        f"DELETE FROM bots WHERE user_id IN ({uids})",
        f"DELETE FROM users WHERE id IN ({uids})",
        # 只清本次造的等级，3 个种子等级不动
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


# ---------------------------------------------------------------- 进程内直调


def charge_probe(appid: str, count: int = 1) -> dict:
    """直调 ``message_quota.charge_send``：验「过期也不算数」这层决策。"""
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
                "balance": int(snap.get("balance") or 0),
                "expired": bool(snap.get("expired")),
                "quota_used": int(bot.quota_used or 0),
            }
            await session.commit()
            return out

    return run_db(_run())


# ---------------------------------------------------------------- HTTP 工具


def register(client: httpx.Client, username: str, **extra) -> httpx.Response:
    body = {"username": username, "password": PASSWORD}
    body.update(extra)
    return client.post("/api/v1/auth/register", json=body)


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


def make_bot(client: httpx.Client, headers: dict, effect: str) -> tuple[str, int]:
    """建一台 1129 号段机器人：额度包的容器。"""
    appid = f"1129{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": f"直付{effect}"},
        headers=headers,
    )
    check(f"绑定机器人（{effect}）", r.status_code == 201, r.text[:160])
    bot_id = int((r.json() or {}).get("bot", {}).get("id") or 0)
    if bot_id:
        created_bots.append(bot_id)
    return appid, bot_id


def acct(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def wallet(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/wallet", headers=headers)
    return r.json() if r.status_code == 200 else {}


def bot_quota(client: httpx.Client, headers: dict, bot_id: int) -> dict:
    r = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers)
    return r.json() if r.status_code == 200 else {}


def orders(client: httpx.Client, headers: dict, status: str | None = None) -> list:
    params = {"status": status} if status else None
    r = client.get("/api/v1/billing/orders", headers=headers, params=params)
    return r.json() if r.status_code == 200 else []


def add_balance(client: httpx.Client, su: dict, user_id: int, amount: float) -> bool:
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={
            "user_id": user_id,
            "amount": amount,
            "scope": "balance",
            "description": "直付测试调账",
        },
        headers=su,
    )
    return r.status_code == 200


def set_balance(client: httpx.Client, su: dict, headers: dict, user_id: int, target: float) -> bool:
    """把钱包余额调到确定的 target（构造「刚好不够」的边界）。"""
    cur = float(wallet(client, headers).get("balance") or 0)
    delta = round(target - cur, 2)
    if abs(delta) < 0.01:
        return True
    return add_balance(client, su, user_id, delta)


def create_package(client: httpx.Client, su: dict, payload: dict) -> int | None:
    r = client.post("/api/v1/admin/billing/packages", json=payload, headers=su)
    pid = int((r.json() or {}).get("id") or 0) if r.status_code == 201 else 0
    if pid:
        created_packages.append(pid)
    return pid or None


def checkout(client: httpx.Client, headers: dict, **body) -> httpx.Response:
    return client.post("/api/v1/billing/checkout", json=body, headers=headers)


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    su: dict = {}
    uh: dict = {}

    try:
        print("0) 准备：管理员、买家、买家机器人、两个额度包")
        su_name = f"co_adm_{uuid.uuid4().hex[:8]}"
        register(client, su_name)
        admin_id = run_db(promote(su_name))
        check("管理员账号已提升", bool(admin_id), str(admin_id))
        if admin_id:
            created_users.append(admin_id)
        su = login(client, su_name)

        _, uh, buyer_id = new_account(client, "co_buyer")
        check("买家账号可用", buyer_id > 0, str(buyer_id))

        appid, bot_id = make_bot(client, uh, "A")
        check("拿到机器人 id", bot_id > 0, str(bot_id))

        acc_pkg = create_package(client, su, {
            "name": f"直付账户包{uuid.uuid4().hex[:4]}",
            "scope": "account",
            "messages": ACC_PACK_MESSAGES,
            "price": ACC_PACK_PRICE,
            "days": 30,
        })
        check("创建账户共享包", bool(acc_pkg), str(acc_pkg))
        bot_pkg = create_package(client, su, {
            "name": f"直付专属包{uuid.uuid4().hex[:4]}",
            "scope": "bot",
            "messages": BOT_PACK_MESSAGES,
            "price": BOT_PACK_PRICE,
            "days": 30,
        })
        check("创建机器人专属包", bool(bot_pkg), str(bot_pkg))
        if not (acc_pkg and bot_pkg and bot_id):
            print("  [NOTE] 前置数据没造齐，后面会连带失败")
        check(f"买家充 {TOPUP:.0f} 元", add_balance(client, su, buyer_id, TOPUP), "adjust 失败")

        # ------------------------------------------------ 1) 余额支付当场履约
        print("1) 余额支付：mode=balance / status=fulfilled / 额度到账 / 钱包扣款")
        w_before = float(wallet(client, uh).get("balance") or 0)
        q_before = int(acct(client, uh).get("balance") or 0)
        o_before = orders(client, uh)

        r = checkout(client, uh, kind="quota_package", target_id=acc_pkg, channel="balance")
        check("余额支付返回 200", r.status_code == 200, r.text[:200])
        body = r.json() if r.status_code == 200 else {}
        check("mode=balance", body.get("mode") == "balance", str(body)[:200])
        check("ok=true", body.get("ok") is True, str(body)[:200])
        check("status=fulfilled", body.get("status") == "fulfilled", str(body)[:200])
        order_id = int(body.get("order_id") or 0)
        check("带回 order_id", order_id > 0, str(body)[:200])
        check("带回 order_no", bool(body.get("order_no")), str(body)[:200])
        check(
            f"金额 {ACC_PACK_PRICE:.2f}（非代理不打折）",
            near(body.get("amount"), ACC_PACK_PRICE),
            str(body.get("amount")),
        )
        check("message 说明已用余额支付", "余额" in (body.get("message") or ""), body.get("message"))

        q_after = int(acct(client, uh).get("balance") or 0)
        check(f"账户共享额度 +{ACC_PACK_MESSAGES}",
              q_after == q_before + ACC_PACK_MESSAGES, f"{q_before} → {q_after}")
        w_after = float(wallet(client, uh).get("balance") or 0)
        check("钱包按 amount 扣款",
              near(w_after, w_before - float(body.get("amount") or 0)),
              f"{w_before} → {w_after}，amount={body.get('amount')}")

        o_after = orders(client, uh)
        check("订单数 +1", len(o_after) == len(o_before) + 1,
              f"{len(o_before)} → {len(o_after)}")
        detail = client.get(f"/api/v1/billing/orders/{order_id}", headers=uh)
        check("订单详情可读", detail.status_code == 200, detail.text[:200])
        d = detail.json() if detail.status_code == 200 else {}
        check("订单落库为 fulfilled", d.get("status") == "fulfilled", str(d)[:200])
        check("订单 paid_at/fulfilled_at 有值",
              bool(d.get("paid_at")) and bool(d.get("fulfilled_at")), str(d)[:200])
        check("订单 kind=quota_package", d.get("kind") == "quota_package", str(d)[:200])

        # ------------------------------------------------ 2) 余额不足 402 且不建单
        print("2) 余额不足 → 402，且不留 pending 半成品订单")
        check("把余额调到 1 元（不够买 30 元的包）",
              set_balance(client, su, uh, buyer_id, 1.0), "adjust 失败")
        check("余额确认是 1.00", near(wallet(client, uh).get("balance"), 1.0),
              str(wallet(client, uh).get("balance")))

        o_all_before = orders(client, uh)
        o_pending_before = orders(client, uh, status="pending")
        q_before_poor = int(acct(client, uh).get("balance") or 0)

        r = checkout(client, uh, kind="quota_package", target_id=bot_pkg, bot_id=bot_id,
                     channel="balance")
        check("余额不足返回 402", r.status_code == 402, f"{r.status_code} / {r.text[:200]}")
        check("detail 带差额/余额不足", ("余额不足" in r.text) or ("差" in r.text), r.text[:200])

        o_all_after = orders(client, uh)
        o_pending_after = orders(client, uh, status="pending")
        check("订单总数没变（没建半成品单）",
              len(o_all_after) == len(o_all_before),
              f"{len(o_all_before)} → {len(o_all_after)}")
        check("pending 订单数没变",
              len(o_pending_after) == len(o_pending_before),
              f"{len(o_pending_before)} → {len(o_pending_after)}")
        check("额度没动", int(acct(client, uh).get("balance") or 0) == q_before_poor,
              str(acct(client, uh).get("balance")))
        check("余额没被扣", near(wallet(client, uh).get("balance"), 1.0),
              str(wallet(client, uh).get("balance")))

        # 补回余额，后面还要买
        check("把余额补回 100 元", set_balance(client, su, uh, buyer_id, 100.0), "adjust 失败")

        # ------------------------------------------------ 3) 扫码 / 人工
        print("3) 扫码支付：本机 yipay 未配置 → mode=manual 且订单 pending")
        q_before_qr = int(acct(client, uh).get("balance") or 0)
        r = checkout(client, uh, kind="quota_package", target_id=acc_pkg, channel="alipay")
        check("扫码下单返回 200", r.status_code == 200, r.text[:200])
        pay = r.json() if r.status_code == 200 else {}
        mode = pay.get("mode")
        check("mode 是 qrcode/jump/manual 之一", mode in ("qrcode", "jump", "manual"), str(pay)[:200])
        if mode == "qrcode":
            check("qrcode 模式带 qr_text", bool(pay.get("qr_text")), str(pay)[:200])
        elif mode == "jump":
            check("jump 模式带 pay_url", bool(pay.get("pay_url")), str(pay)[:200])
        else:
            check("manual 模式给人工确认提示", bool(pay.get("message")), str(pay)[:200])
        scan_order = int(pay.get("order_id") or 0)
        check("扫码单带回 order_id", scan_order > 0, str(pay)[:200])
        check(
            f"金额 {ACC_PACK_PRICE:.2f}",
            near(pay.get("amount"), ACC_PACK_PRICE),
            str(pay.get("amount")),
        )
        sd = client.get(f"/api/v1/billing/orders/{scan_order}", headers=uh)
        sdata = sd.json() if sd.status_code == 200 else {}
        check("扫码订单是 pending", sdata.get("status") == "pending", str(sdata)[:200])
        check("扫码还没到账（额度不动）",
              int(acct(client, uh).get("balance") or 0) == q_before_qr,
              str(acct(client, uh).get("balance")))

        # wxpay 走同一条路：至少不能 500
        r_wx = checkout(client, uh, kind="quota_package", target_id=acc_pkg, channel="wxpay")
        check("微信通道也能下单（200）", r_wx.status_code == 200,
              f"{r_wx.status_code} / {r_wx.text[:200]}")
        wx_body = {}
        if r_wx.status_code == 200:
            try:
                wx_body = r_wx.json() or {}
            except ValueError:
                wx_body = {}
        wx_order = int(wx_body.get("order_id") or 0)
        if wx_order:
            client.post(f"/api/v1/admin/billing/orders/{wx_order}/cancel", headers=su)

        # ------------------------------------------------ 4) 代理升级走同一个 checkout
        print("4) agent_upgrade 也走 checkout（余额支付当场变代理）")
        r = client.post(
            "/api/v1/admin/billing/agent/levels",
            json={
                "name": f"直付代理{uuid.uuid4().hex[:4]}",
                "discount": AGENT_DISCOUNT,
                "price": 20,
                "commission_rate": AGENT_COMMISSION,
            },
            headers=su,
        )
        check("创建 8 折代理等级", r.status_code == 201, r.text[:200])
        level_id = int((r.json() or {}).get("id") or 0) if r.status_code == 201 else 0
        if level_id:
            created_levels.append(level_id)

        w_before_up = float(wallet(client, uh).get("balance") or 0)
        r = checkout(client, uh, kind="agent_upgrade", target_id=level_id, channel="balance")
        check("升级代理返回 200", r.status_code == 200, r.text[:200])
        up = r.json() if r.status_code == 200 else {}
        check("升级也是当场履约",
              up.get("mode") == "balance" and up.get("status") == "fulfilled", str(up)[:200])
        check("扣了 20 元升级价", near(wallet(client, uh).get("balance"), w_before_up - 20),
              f"{w_before_up} → {wallet(client, uh).get('balance')}")
        me = client.get("/api/v1/auth/me", headers=uh).json() or {}
        check("买家角色变 agent", me.get("role") == "agent", str(me)[:200])

        # ------------------------------------------------ 5) 代理折扣 8 折
        print("5) 代理折扣：checkout 返回的 amount 是原价 8 折")
        expect = round(ACC_PACK_PRICE * AGENT_DISCOUNT, 2)  # 36 * 0.8 = 28.8
        w_before_dis = float(wallet(client, uh).get("balance") or 0)
        q_before_dis = int(acct(client, uh).get("balance") or 0)
        r = checkout(client, uh, kind="quota_package", target_id=acc_pkg, channel="balance")
        check("代理下单 200", r.status_code == 200, r.text[:200])
        dis = r.json() if r.status_code == 200 else {}
        check(f"amount 是 8 折 {expect:.2f}", near(dis.get("amount"), expect), str(dis.get("amount")))
        check("钱包按 8 折金额扣款",
              near(wallet(client, uh).get("balance"), w_before_dis - expect),
              f"{w_before_dis} → {wallet(client, uh).get('balance')}，期望扣 {expect}")
        check(f"额度照加 {ACC_PACK_MESSAGES}",
              int(acct(client, uh).get("balance") or 0) == q_before_dis + ACC_PACK_MESSAGES,
              f"{q_before_dis} → {acct(client, uh).get('balance')}")
        dis_order = int(dis.get("order_id") or 0)
        dis_detail = client.get(f"/api/v1/billing/orders/{dis_order}", headers=uh).json() if dis_order else {}
        check("订单原价仍记 36", near(dis_detail.get("amount"), ACC_PACK_PRICE),
              str(dis_detail.get("amount")))
        check("订单 discount=0.8", near(dis_detail.get("discount"), AGENT_DISCOUNT, 0.001),
              str(dis_detail.get("discount")))
        check("订单 final_amount 是 8 折",
              near(dis_detail.get("final_amount"), expect), str(dis_detail.get("final_amount")))

        # ------------------------------------------------ 6) 额度包不过期（对外口径）
        print("6) 额度包不过期：expires_at 恒为 null / expired 恒为 false")
        # 买一个专属包，让机器人池也有余量
        r = checkout(client, uh, kind="quota_package", target_id=bot_pkg, bot_id=bot_id,
                     channel="balance")
        check("代理买专属包 200", r.status_code == 200, r.text[:200])
        check("专属包也是 8 折（24）", near((r.json() or {}).get("amount"), round(BOT_PACK_PRICE * 0.8, 2)),
              str((r.json() or {}).get("amount")))

        a = acct(client, uh)
        check("/billing/quota expires_at is None", a.get("expires_at") is None, str(a)[:200])
        check("/billing/quota expired is False", a.get("expired") is False, str(a)[:200])
        bq = bot_quota(client, uh, bot_id)
        check("/bots/{id}/quota quota_expires_at is None",
              bq.get("quota_expires_at") is None, str(bq)[:200])
        check("/bots/{id}/quota account_quota_expires_at is None",
              bq.get("account_quota_expires_at") is None, str(bq)[:200])
        check("专属额度确实加了", int(bq.get("quota") or 0) >= BOT_PACK_MESSAGES, str(bq)[:200])

        # ------------------------------------------------ 7) 库里没再写、也不再判定
        print("7) 库里两列是 NULL；改成过去时间也不再判定")
        exp = run_db(read_pool_expiry(buyer_id, appid))
        check("bots.quota_expires_at 没被写", exp.get("bot_expires") is None, str(exp))
        check("account_quotas.expires_at 没被写", exp.get("account_expires") is None, str(exp))

        past = utcnow() - timedelta(days=3)
        run_db(set_pool_expiry(buyer_id, appid, past))
        a2 = acct(client, uh)
        check("塞了过去的有效期后 expired 仍 False", a2.get("expired") is False, str(a2)[:200])
        check("塞了过去的有效期后 expires_at 仍 None",
              a2.get("expires_at") is None, str(a2)[:200])
        p = charge_probe(appid)
        check("过期字段不再拦扣费（专属池照扣）",
              p["allowed"] and p["pool"] == "bot", str(p)[:300])
        check("快照里的 expired 也是 False", p["expired"] is False, str(p)[:300])
        run_db(set_pool_expiry(buyer_id, appid, None))

        # ------------------------------------------------ 8) 幂等：同一订单确认两次
        print("8) 人工确认 pending 订单 → 额度 +N；再 confirm 一次被拒、额度不重复加")
        # 确认到账会从余额扣这单的钱，先把余额补够（这是「钱包付账」的正常前置）
        check("确认前把余额补到 200", set_balance(client, su, uh, buyer_id, 200.0), "adjust 失败")
        q_before_confirm = int(acct(client, uh).get("balance") or 0)
        r = client.post(f"/api/v1/admin/billing/orders/{scan_order}/confirm", headers=su)
        check("确认扫码单 200", r.status_code == 200, r.text[:200])
        check("确认后 fulfilled", (r.json() or {}).get("status") == "fulfilled", r.text[:200])
        q_after_confirm = int(acct(client, uh).get("balance") or 0)
        check(f"确认后账户额度 +{ACC_PACK_MESSAGES}",
              q_after_confirm == q_before_confirm + ACC_PACK_MESSAGES,
              f"{q_before_confirm} → {q_after_confirm}")

        r = client.post(f"/api/v1/admin/billing/orders/{scan_order}/confirm", headers=su)
        check("重复确认被拒（400）", r.status_code == 400, f"{r.status_code} / {r.text[:200]}")
        check("重复确认后额度没变",
              int(acct(client, uh).get("balance") or 0) == q_after_confirm,
              str(acct(client, uh).get("balance")))

        # 余额支付那条单已经 fulfilled，再确认也不该重复加
        r = client.post(f"/api/v1/admin/billing/orders/{order_id}/confirm", headers=su)
        check("已履约的余额单再确认被拒（400）", r.status_code == 400, r.text[:200])
        check("余额单额度也没重复加",
              int(acct(client, uh).get("balance") or 0) == q_after_confirm,
              str(acct(client, uh).get("balance")))

        # ------------------------------------------------ 9) 口径联动
        print("9) 钱包/工作台口径跟着走")
        check("钱包 account_quota == /billing/quota.balance",
              int(wallet(client, uh).get("account_quota") or 0) == q_after_confirm,
              f"{wallet(client, uh).get('account_quota')} vs {q_after_confirm}")
        counts = (client.get("/api/v1/workbench", headers=uh).json() or {}).get("counts") or {}
        check("工作台 counts.account_quota 同步",
              int(counts.get("account_quota") or 0) == q_after_confirm, str(counts)[:200])
        check("checkout 幂等账单：fulfilled 订单都只有一条",
              len([o for o in orders(client, uh, status="fulfilled")
                   if int(o.get("id") or 0) == scan_order]) == 1,
              str(len(orders(client, uh, status="fulfilled"))))
    finally:
        print("\n清理测试数据")
        bad: list[str] = []
        for pid in created_packages:
            dr = client.delete(f"/api/v1/admin/billing/packages/{pid}", headers=su)
            if dr.status_code not in (200, 204, 404):
                bad.append(f"package#{pid}:{dr.status_code}")
        for bid in created_bots:
            dr = client.delete(f"/api/v1/bots/{bid}", headers=uh)
            if dr.status_code not in (200, 204, 404):
                bad.append(f"bot#{bid}:{dr.status_code}")
        if bad:
            print(f"  [NOTE] 有几条没删掉（不影响断言，但下次跑前该手动清）：{bad}")
        failures = run_db(wipe_test_data(created_users, created_bots, created_levels))
        if failures:
            print(f"  [NOTE] 有几张表没清干净（不影响断言）：{failures}")
        else:
            print("  已清理：账号、机器人、额度包、代理等级、订单流水、分成")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
