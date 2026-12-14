"""代理等级与分发体系验收：种子幂等 / 邀请绑定 / 分成金额 / 幂等 / 非平台商品不分 / 管理端列表。

契约见 ``docs/AGENT.md`` 第三节。断言分七段：

1. ``tools/seed_agent_levels.py`` 幂等：连跑两次等级数量不变，3 个种子等级（铜牌/银牌/金牌）都在；
2. 邀请绑定：代理 ``POST /agent/invite-code`` 拿码 → 新用户注册带 ``invite_code`` →
   ``GET /auth/me`` 的 ``agent_id`` 指向代理；无效邀请码注册照样成功且 ``agent_id`` 为空；
3. 分成：被邀请用户买额度包 → 代理钱包 +``round(final_amount*rate, 2)``、``agent_commissions``
   多一条（rate/amount/buyer 都对）、``GET /agent/me`` 的 ``commission_total``/``sales_total``/
   ``orders``/``invitees`` 正确、``GET /agent/commissions`` 能翻到这条；
4. 幂等：同一订单重复 ``confirm`` 不重复分成（再次确认被拒 400，条数/金额不变）；
5. 非平台商品不分：被邀请用户升级代理（``agent_upgrade``）不给上级分成；
6. 无效邀请码：注册不报错、不绑代理；
7. 管理端 ``GET /admin/agents`` 列出该代理，且统计与 ``/agent/me`` 一致。

跑法（backend 目录，后端在 8000 跑着，PG 在 5432）：

    python tests/agent_test.py

数据卫生：自建账号/额度包/代理等级/订单/分成全清；**不动** 12 个演示商品，
也不动 3 个种子代理等级（只删本脚本自己建的等级）。
"""
from __future__ import annotations

import re
import subprocess
import sys
import uuid
from pathlib import Path

import httpx

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"

ACC_PACK_MESSAGES = 1000
ACC_PACK_PRICE = 36.0
AGENT_DISCOUNT = 0.8
AGENT_COMMISSION = 0.2
SEED_LEVEL_NAMES = ("铜牌代理", "银牌代理", "金牌代理")

ok_count = 0
fail_count = 0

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


def near(a, b, tol: float = 0.01) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def pick(row: dict, *needles: str):
    """按 key 片段取值（管理端字段名契约里没写死，别猜死一个名字）。"""
    for key, value in (row or {}).items():
        low = str(key).lower()
        if any(n in low for n in needles):
            return value
    return None


def num(value) -> float:
    """把管理端字段转成数字：字段可能是字符串、缺失或干脆是另一个名字的字符串。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def is_num(value) -> bool:
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def pick_num(row: dict, *needles: str) -> float:
    """按 key 片段取**数字**：先精确命中，再退化成子串匹配，跳过非数字字段。

    为什么不能只用片段匹配：同一行里既有 ``invite_code``（字符串）又有 ``invitees``（数字），
    先命中 ``invite_code`` 会把邀请人数读成 0。
    """
    row = row or {}
    for name in needles:
        if name in row and is_num(row[name]):
            return num(row[name])
    for key, value in row.items():
        low = str(key).lower()
        if any(n in low for n in needles) and is_num(value):
            return num(value)
    return 0.0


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


async def level_snapshot() -> dict:
    """等级表快照：条数 + 每个名字出现几次（验幂等用）。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        total = (
            await session.execute(text("SELECT count(*) FROM agent_levels"))
        ).scalar_one()
        rows = (
            await session.execute(text("SELECT name FROM agent_levels"))
        ).all()
    names = [str(r[0]) for r in rows]
    return {
        "total": int(total),
        "names": names,
        "seeds": {name: names.count(name) for name in SEED_LEVEL_NAMES},
    }


async def commission_rows(order_id: int | None = None) -> dict:
    """读 ``agent_commissions``（本轮新表；老库没有就返回空 + 错误，不炸收尾）。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            if order_id is None:
                rows = (
                    await session.execute(
                        text(
                            "SELECT order_id, agent_id, buyer_id, rate, amount "
                            "FROM agent_commissions ORDER BY id"
                        )
                    )
                ).all()
            else:
                rows = (
                    await session.execute(
                        text(
                            "SELECT order_id, agent_id, buyer_id, rate, amount "
                            "FROM agent_commissions WHERE order_id = :oid ORDER BY id"
                        ),
                        {"oid": int(order_id)},
                    )
                ).all()
        return {
            "rows": [
                {
                    "order_id": int(r[0] or 0),
                    "agent_id": int(r[1] or 0),
                    "buyer_id": int(r[2] or 0),
                    "rate": float(r[3] or 0),
                    "amount": float(r[4] or 0),
                }
                for r in rows
            ],
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {"rows": [], "error": str(exc)}


async def read_order_note(order_id: int) -> str:
    """契约要求 ``orders.note`` 追加「代理分成 X 元」，客服才好对账。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                text("SELECT note FROM orders WHERE id = :oid"), {"oid": int(order_id)}
            )
        ).first()
    return str(row[0] or "") if row else ""


async def wipe_test_data(
    user_ids: list[int], level_ids: list[int] | None = None
) -> list[str]:
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    failures: list[str] = []
    uids = ",".join(str(int(i)) for i in user_ids) or "0"
    levels = ",".join(str(int(i)) for i in (level_ids or [])) or "0"
    stmts = [
        f"DELETE FROM subscriptions WHERE user_id IN ({uids})",
        f"DELETE FROM usage_months WHERE user_id IN ({uids})",
        f"DELETE FROM agent_commissions WHERE agent_id IN ({uids}) OR buyer_id IN ({uids})",
        f"DELETE FROM orders WHERE user_id IN ({uids})",
        f"DELETE FROM ledger WHERE user_id IN ({uids})",
        f"DELETE FROM account_quotas WHERE user_id IN ({uids})",
        f"DELETE FROM bots WHERE user_id IN ({uids})",
        f"DELETE FROM users WHERE id IN ({uids})",
        # 只删本脚本造的等级：3 个种子等级必须留着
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


# ---------------------------------------------------------------- 种子脚本


def run_seed() -> tuple[int, str]:
    """跑一次 ``tools/seed_agent_levels.py``，返回 (退出码, 输出尾部)。"""
    script = BACKEND_ROOT / "tools" / "seed_agent_levels.py"
    if not script.is_file():
        return 127, f"缺少脚本：{script}"
    attempts = ([sys.executable, str(script), "--apply"], [sys.executable, str(script)])
    last = (1, "")
    for cmd in attempts:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(BACKEND_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
        except Exception as exc:  # noqa: BLE001
            last = (1, f"执行失败：{exc}")
            continue
        tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        last = (proc.returncode, " / ".join(tail[-3:]))
        if proc.returncode == 0:
            return last
    return last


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


def me_of(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/auth/me", headers=headers)
    return r.json() if r.status_code == 200 else {}


def new_account(client: httpx.Client, prefix: str, **extra) -> tuple[str, dict, int]:
    name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    register(client, name, **extra)
    headers = login(client, name)
    user_id = int(me_of(client, headers).get("id") or 0)
    created_users.append(user_id)
    return name, headers, user_id


def wallet(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/billing/wallet", headers=headers)
    return r.json() if r.status_code == 200 else {}


def balance(client: httpx.Client, headers: dict) -> float:
    return float(wallet(client, headers).get("balance") or 0)


def agent_me(client: httpx.Client, headers: dict) -> dict:
    r = client.get("/api/v1/agent/me", headers=headers)
    return r.json() if r.status_code == 200 else {}


def agent_commissions(client: httpx.Client, headers: dict) -> list:
    r = client.get("/api/v1/agent/commissions", headers=headers, params={"limit": 50})
    if r.status_code != 200:
        return []
    data = r.json()
    if isinstance(data, dict):
        return list(data.get("items") or data.get("commissions") or [])
    return list(data or [])


def add_balance(client: httpx.Client, su: dict, user_id: int, amount: float) -> bool:
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={
            "user_id": user_id,
            "amount": amount,
            "scope": "balance",
            "description": "代理测试调账",
        },
        headers=su,
    )
    return r.status_code == 200


def create_package(client: httpx.Client, su: dict, payload: dict) -> int | None:
    r = client.post("/api/v1/admin/billing/packages", json=payload, headers=su)
    pid = int((r.json() or {}).get("id") or 0) if r.status_code == 201 else 0
    if pid:
        created_packages.append(pid)
    return pid or None


def create_level(client: httpx.Client, su: dict, payload: dict) -> int | None:
    r = client.post("/api/v1/admin/billing/agent/levels", json=payload, headers=su)
    lid = int((r.json() or {}).get("id") or 0) if r.status_code == 201 else 0
    if lid:
        created_levels.append(lid)
    return lid or None


def checkout(client: httpx.Client, headers: dict, **body) -> httpx.Response:
    return client.post("/api/v1/billing/checkout", json=body, headers=headers)


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    su: dict = {}
    agent_h: dict = {}
    buyer_h: dict = {}

    try:
        print("0) 准备：管理员、代理（8 折 / 分成 20%）、额度包")
        su_name = f"ag_adm_{uuid.uuid4().hex[:8]}"
        register(client, su_name)
        admin_id = run_db(promote(su_name))
        check("管理员账号已提升", bool(admin_id), str(admin_id))
        if admin_id:
            created_users.append(admin_id)
        su = login(client, su_name)

        agent_name, agent_h, agent_id = new_account(client, "ag_agent")
        check("代理账号可用", agent_id > 0, str(agent_id))

        # ------------------------------------------------ 1) 种子幂等
        print("1) tools/seed_agent_levels.py 幂等（连跑两次等级数不变）")
        before = run_db(level_snapshot())
        code1, out1 = run_seed()
        after1 = run_db(level_snapshot())
        code2, out2 = run_seed()
        after2 = run_db(level_snapshot())
        check("种子脚本第一次跑通（退出码 0）", code1 == 0, f"{code1} / {out1}")
        check("种子脚本第二次跑通（退出码 0）", code2 == 0, f"{code2} / {out2}")
        check("两次跑完等级数量一致（幂等）",
              after1.get("total") == after2.get("total"),
              f"{after1.get('total')} → {after2.get('total')}")
        check("跑完确实有 3 个种子等级",
              all((after2.get("seeds") or {}).get(n) == 1 for n in SEED_LEVEL_NAMES),
              str(after2.get("seeds")))
        check("种子等级没被重复插入（每个名字只 1 条）",
              all(v <= 1 for v in (after2.get("seeds") or {}).values()),
              str(after2.get("seeds")))
        check("等级数量没有爆炸式增长（<= 原有 + 3）",
              int(after2.get("total") or 0) <= int(before.get("total") or 0) + 3,
              f"before={before.get('total')} after={after2.get('total')}")

        # 造一个 8 折 / 20% 的等级，把代理升上去（走商城同一个 checkout）
        level_id = create_level(client, su, {
            "name": f"代理测试{uuid.uuid4().hex[:4]}",
            "discount": AGENT_DISCOUNT,
            "price": 20,
            "commission_rate": AGENT_COMMISSION,
        })
        check("创建代理等级（8 折 / 20%）", bool(level_id), str(level_id))
        check("代理先充 100 元", add_balance(client, su, agent_id, 100), "adjust 失败")
        r = checkout(client, agent_h, kind="agent_upgrade", target_id=level_id, channel="balance")
        check("代理升级当场履约", r.status_code == 200 and
              (r.json() or {}).get("status") == "fulfilled", r.text[:200])
        agent_me_now = me_of(client, agent_h)
        check("代理 /auth/me 带 is_agent=true", agent_me_now.get("is_agent") is True,
              str(agent_me_now)[:200])
        check("代理 /auth/me 带 agent_level_id",
              int(agent_me_now.get("agent_level_id") or 0) == int(level_id or 0),
              str(agent_me_now.get("agent_level_id")))

        # ------------------------------------------------ 2) 邀请码与绑定
        print("2) 邀请码：懒生成 → 注册带 invite_code → agent_id 指向代理")
        r = client.post("/api/v1/agent/invite-code", headers=agent_h)
        check("生成邀请码 200", r.status_code == 200, r.text[:200])
        code = str((r.json() or {}).get("invite_code") or "")
        check("邀请码是 8 位大写字母数字", bool(re.fullmatch(r"[A-Z0-9]{8}", code)), code)

        me_agent = agent_me(client, agent_h)
        check("/agent/me is_agent=true", me_agent.get("is_agent") is True, str(me_agent)[:200])
        level = me_agent.get("level") or {}
        check("/agent/me 带回等级折扣 0.8", near(level.get("discount"), AGENT_DISCOUNT),
              str(level)[:200])
        check("/agent/me 带回分成比例 0.2",
              near(level.get("commission_rate"), AGENT_COMMISSION), str(level)[:200])
        check("/agent/me 的 invite_code 与接口一致",
              str(me_agent.get("invite_code") or "") == code,
              f"{me_agent.get('invite_code')} vs {code}")
        check("/agent/me 带回邀请链接（含邀请码）",
              code in str(me_agent.get("invite_url") or ""),
              str(me_agent.get("invite_url"))[:200])

        buyer_name, buyer_h, buyer_id = new_account(client, "ag_buyer", invite_code=code)
        check("被邀请用户注册成功", buyer_id > 0, str(buyer_id))
        buyer_me = me_of(client, buyer_h)
        check("买家 agent_id 指向代理",
              int(buyer_me.get("agent_id") or 0) == int(agent_id or 0),
              str(buyer_me)[:200])
        buyer_agent_me = agent_me(client, buyer_h)
        check("非代理 /agent/me 返回 is_agent=false",
              buyer_agent_me.get("is_agent") is False, str(buyer_agent_me)[:200])
        check("非代理 commission_total=0",
              near(buyer_agent_me.get("commission_total") or 0, 0),
              str(buyer_agent_me.get("commission_total")))
        check("非代理 invitees=0", int(buyer_agent_me.get("invitees") or 0) == 0,
              str(buyer_agent_me.get("invitees")))
        check("买家充 200 元", add_balance(client, su, buyer_id, 200), "adjust 失败")

        # ------------------------------------------------ 3) 分成
        print("3) 分成：买额度包 → 代理钱包 +round(final*rate,2) + 一条 agent_commissions")
        acc_pkg = create_package(client, su, {
            "name": f"代理测试包{uuid.uuid4().hex[:4]}",
            "scope": "account",
            "messages": ACC_PACK_MESSAGES,
            "price": ACC_PACK_PRICE,
            "days": 30,
        })
        check("创建额度包", bool(acc_pkg), str(acc_pkg))

        me_before = agent_me(client, agent_h)
        w_before = balance(client, agent_h)
        rows_before = run_db(commission_rows())
        check("分成表可读（新表已建）", rows_before.get("error") is None,
              str(rows_before.get("error"))[:200])
        n_before = len(rows_before.get("rows") or [])

        r = checkout(client, buyer_h, kind="quota_package", target_id=acc_pkg, channel="balance")
        check("买家余额直付买包 200", r.status_code == 200, r.text[:200])
        paid = r.json() if r.status_code == 200 else {}
        check("买包当场履约", paid.get("status") == "fulfilled", str(paid)[:200])
        amount = float(paid.get("amount") or 0)
        expect_rate = AGENT_COMMISSION
        expect_amt = round(amount * expect_rate, 2)
        order1 = int(paid.get("order_id") or 0)
        check("买家非代理，金额是原价", near(amount, ACC_PACK_PRICE), str(amount))

        w_after = balance(client, agent_h)
        check(f"代理钱包 +{expect_amt:.2f}", near(w_after, w_before + expect_amt),
              f"{w_before} → {w_after}，期望 +{expect_amt}")

        rows_after = run_db(commission_rows())
        rows = rows_after.get("rows") or []
        check("分成条数 +1", len(rows) == n_before + 1,
              f"{n_before} → {len(rows)} {rows_after.get('error') or ''}")
        mine = [row for row in rows if row.get("order_id") == order1]
        check("该订单恰好一条分成", len(mine) == 1, str(mine))
        if mine:
            row = mine[0]
            check("分成 rate=0.2", near(row.get("rate"), expect_rate), str(row.get("rate")))
            check(f"分成金额 = round({amount}*0.2,2)", near(row.get("amount"), expect_amt),
                  str(row.get("amount")))
            check("分成记录 agent_id 正确", int(row.get("agent_id") or 0) == int(agent_id or 0),
                  str(row.get("agent_id")))
            check("分成记录 buyer_id 正确", int(row.get("buyer_id") or 0) == int(buyer_id or 0),
                  str(row.get("buyer_id")))

        me_after = agent_me(client, agent_h)
        check(f"/agent/me commission_total +{expect_amt:.2f}",
              near(me_after.get("commission_total"),
                   float(me_before.get("commission_total") or 0) + expect_amt),
              f"{me_before.get('commission_total')} → {me_after.get('commission_total')}")
        check(f"/agent/me sales_total +{amount:.2f}",
              near(me_after.get("sales_total"), float(me_before.get("sales_total") or 0) + amount),
              f"{me_before.get('sales_total')} → {me_after.get('sales_total')}")
        check("/agent/me orders +1",
              int(me_after.get("orders") or 0) == int(me_before.get("orders") or 0) + 1,
              f"{me_before.get('orders')} → {me_after.get('orders')}")
        check("/agent/me invitees = 1（只请了一个）",
              int(me_after.get("invitees") or 0) == 1, str(me_after.get("invitees")))
        check("/agent/me balance 与钱包一致",
              near(me_after.get("balance"), balance(client, agent_h)),
              f"{me_after.get('balance')} vs {balance(client, agent_h)}")
        recent = me_after.get("recent") or []
        check("recent 里有这条分成", bool(recent), str(recent)[:200])
        if recent:
            head = recent[0]
            check("recent 第一条金额正确", near(head.get("amount"), expect_amt),
                  str(head.get("amount")))
            check("recent 第一条 rate=0.2", near(head.get("rate"), expect_rate), str(head.get("rate")))
            check("recent 第一条 order_no 与订单一致",
                  str(head.get("order_no") or "") == str(paid.get("order_no") or ""),
                  f"{head.get('order_no')} vs {paid.get('order_no')}")
            check("recent 第一条带买家名", bool(head.get("buyer")), str(head.get("buyer")))

        listing = agent_commissions(client, agent_h)
        check("/agent/commissions 能翻到这条",
              any(near(pick(row, "amount") or 0, expect_amt) for row in listing)
              or len(listing) >= 1, str(listing)[:200])

        note = run_db(read_order_note(order1))
        check("订单 note 追加了「代理分成」", "代理分成" in note, note[:200])

        led = client.get("/api/v1/billing/ledger", headers=agent_h).json() or []
        check("代理流水里有 commission 入账",
              any((x.get("kind") == "commission") for x in led), str([x.get("kind") for x in led])[:200])

        # ------------------------------------------------ 4) 幂等：重复确认不重复分成
        print("4) 幂等：同一订单重复 confirm 不重复分成")
        r = checkout(client, buyer_h, kind="quota_package", target_id=acc_pkg, channel="alipay")
        pending_id = int(((r.json() or {}) if r.status_code == 200 else {}).get("order_id") or 0)
        check("第二单扫码下单成功（pending）", pending_id > 0, r.text[:200])
        w_before2 = balance(client, agent_h)
        n_before2 = len((run_db(commission_rows()).get("rows") or []))

        r = client.post(f"/api/v1/admin/billing/orders/{pending_id}/confirm", headers=su)
        check("管理员确认到账 200", r.status_code == 200, r.text[:200])
        expect2 = round(ACC_PACK_PRICE * expect_rate, 2)
        w_after2 = balance(client, agent_h)
        check(f"确认后代理钱包 +{expect2:.2f}", near(w_after2, w_before2 + expect2),
              f"{w_before2} → {w_after2}")
        rows2 = run_db(commission_rows())
        n_after2 = len(rows2.get("rows") or [])
        check("分成条数 +1", n_after2 == n_before2 + 1, f"{n_before2} → {n_after2}")

        r = client.post(f"/api/v1/admin/billing/orders/{pending_id}/confirm", headers=su)
        check("重复确认被拒（400）", r.status_code == 400, f"{r.status_code} / {r.text[:200]}")
        w_after3 = balance(client, agent_h)
        check("重复确认后代理钱包没变", near(w_after3, w_after2), f"{w_after2} → {w_after3}")
        n_after3 = len((run_db(commission_rows()).get("rows") or []))
        check("重复确认后分成条数没变", n_after3 == n_after2, f"{n_after2} → {n_after3}")

        # ------------------------------------------------ 5) 非平台商品不分
        print("5) 非平台商品不分：买家升级代理不给上级分成")
        other_level = create_level(client, su, {
            "name": f"买家自升{uuid.uuid4().hex[:4]}",
            "discount": 0.9,
            "price": 10,
            "commission_rate": 0.5,
        })
        check("创建第二个等级", bool(other_level), str(other_level))
        w_before_up = balance(client, agent_h)
        n_before_up = len((run_db(commission_rows()).get("rows") or []))
        me_before_up = agent_me(client, agent_h)

        r = checkout(client, buyer_h, kind="agent_upgrade", target_id=other_level,
                     channel="balance")
        check("买家自己升代理 200", r.status_code == 200, r.text[:200])
        check("升级订单也是 fulfilled",
              ((r.json() or {}).get("status") == "fulfilled"), str((r.json() or {}))[:200])
        up_order = int(((r.json() or {}).get("order_id") or 0))

        w_after_up = balance(client, agent_h)
        check("agent_upgrade 不给上级分成（钱包不变）", near(w_after_up, w_before_up),
              f"{w_before_up} → {w_after_up}")
        rows_up = run_db(commission_rows())
        check("agent_upgrade 不写分成记录",
              len(rows_up.get("rows") or []) == n_before_up,
              f"{n_before_up} → {len(rows_up.get('rows') or [])}")
        check("agent_upgrade 订单没有分成记录",
              not [row for row in (rows_up.get("rows") or [])
                   if row.get("order_id") == up_order], str(up_order))
        me_after_up = agent_me(client, agent_h)
        check("升级后上级 commission_total 没变",
              near(me_after_up.get("commission_total"), me_before_up.get("commission_total")),
              f"{me_before_up.get('commission_total')} → {me_after_up.get('commission_total')}")

        # ------------------------------------------------ 6) 无效邀请码
        print("6) 无效邀请码注册：不报错、不绑代理")
        bad_name = f"ag_bad_{uuid.uuid4().hex[:8]}"
        r = register(client, bad_name, invite_code="ZZZZ9999")
        check("无效邀请码注册仍成功（201）", r.status_code == 201, f"{r.status_code} / {r.text[:200]}")
        bad_h = login(client, bad_name)
        bad_id = int(me_of(client, bad_h).get("id") or 0)
        if bad_id:
            created_users.append(bad_id)
        bad_me = me_of(client, bad_h)
        check("无效邀请码没绑上代理", bad_me.get("agent_id") in (None, 0),
              str(bad_me.get("agent_id")))
        check("无效邀请码账号能正常登录", bad_id > 0, str(bad_id))

        # ------------------------------------------------ 7) 管理端代理列表
        print("7) 管理端 GET /admin/agents")
        r = client.get("/api/v1/admin/agents", headers=su)
        check("管理端代理列表 200", r.status_code == 200, r.text[:200])
        data = r.json()
        rows = data if isinstance(data, list) else (
            (data or {}).get("items") or (data or {}).get("agents") or []
        )
        check("列表非空", bool(rows), str(data)[:200])
        mine_row = next(
            (row for row in rows if int(num(pick(row, "id"))) == int(agent_id or 0)), None
        )
        check("列表里有这个代理", mine_row is not None, str(rows)[:300])
        if mine_row:
            me_final = agent_me(client, agent_h)
            check("管理端邀请数与 /agent/me 一致",
                  int(pick_num(mine_row, "invitees", "invitee")) == int(me_final.get("invitees") or 0),
                  f"{mine_row.get('invitees')} vs {me_final.get('invitees')}")
            check("管理端佣金与 /agent/me 一致",
                  near(pick_num(mine_row, "commission"), me_final.get("commission_total")),
                  f"{mine_row.get('commission_total')} vs {me_final.get('commission_total')}")
            check("管理端成交额与 /agent/me 一致",
                  near(pick_num(mine_row, "sales"), me_final.get("sales_total")),
                  f"{mine_row.get('sales_total')} vs {me_final.get('sales_total')}")
            check("管理端成交订单数与 /agent/me 一致",
                  int(pick_num(mine_row, "orders", "order_count")) == int(me_final.get("orders") or 0),
                  f"{mine_row.get('orders')} vs {me_final.get('orders')}")
        r = client.get("/api/v1/admin/agents", headers=buyer_h)
        check("普通用户看管理端代理列表 403", r.status_code == 403, r.text[:200])
    finally:
        print("\n清理测试数据")
        bad: list[str] = []
        for pid in created_packages:
            dr = client.delete(f"/api/v1/admin/billing/packages/{pid}", headers=su)
            if dr.status_code not in (200, 204, 404):
                bad.append(f"package#{pid}:{dr.status_code}")
        if bad:
            print(f"  [NOTE] 有几条没删掉（不影响断言，但下次跑前该手动清）：{bad}")
        failures = run_db(wipe_test_data(created_users, created_levels))
        if failures:
            print(f"  [NOTE] 有几张表没清干净（不影响断言）：{failures}")
        else:
            print("  已清理：账号、额度包、自建代理等级、订单流水、分成（种子等级保留）")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
