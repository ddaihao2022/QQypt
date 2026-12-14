"""批次 C 资金体系测试：钱包、订单、卡密、配额包、代理、插件付费。

完整跑一遍「下单 → 确认到账 → 交付」，并验证余额不足、折扣、分成。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/billing_test.py
"""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import sys
import uuid
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0

#: 本次跑出来的插件：收尾只清这一个（历史目录里混着市场在售的插件，绝不能扫目录删）
created_plugin_id: int | None = None
created_plugin_slug: str | None = None


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra[:300]}")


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


async def publish_plugin(plugin_id: int, price: float) -> None:
    """把插件改成已上架 + 定价（测试里直接改库，省掉审核流程）。"""
    from app.db.base import AsyncSessionLocal
    from app.models.plugin import Plugin, PluginStatus

    async with AsyncSessionLocal() as session:
        row = await session.get(Plugin, plugin_id)
        if row is not None:
            row.status = PluginStatus.ONLINE
            row.price = price
            row.is_free = price <= 0
            await session.commit()


def login(client: httpx.Client, username: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    return {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}


def build_zip(slug: str) -> bytes:
    manifest = {
        "id": slug,
        "name": "付费测试插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "triggers": {"commands": ["/p"]},
    }
    main_py = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    req = json.loads(line)\n"
        "    sys.stdout.write(json.dumps({'id': req.get('id'), 'reply': None}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", main_py)
    return buf.getvalue()


def balance_of(client: httpx.Client, headers: dict) -> float:
    r = client.get("/api/v1/billing/wallet", headers=headers)
    return float((r.json() or {}).get("balance") or 0)


async def delete_plugin_rows(plugin_id: int) -> None:
    """删掉本次造的插件与关联行。plugins 没有删除接口，只能在库里收尾。"""
    from sqlalchemy import text

    from app.db.base import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        for sql in (
            "DELETE FROM plugin_installs WHERE plugin_id = :pid",
            "DELETE FROM plugin_ratings WHERE plugin_id = :pid",
            "DELETE FROM plugin_reviews WHERE plugin_id = :pid",
            "DELETE FROM plugin_proxies WHERE plugin_id = :pid",
            "DELETE FROM plugin_feedbacks WHERE plugin_id = :pid",
            "DELETE FROM plugins WHERE id = :pid",
        ):
            try:
                await session.execute(text(sql), {"pid": plugin_id})
                await session.commit()
            except Exception:  # noqa: BLE001 - 收尾失败不该盖住真正的断言结果
                await session.rollback()


def cleanup_created_plugin() -> str:
    """只清「这次生成的 slug」目录 + plugins 行，历史残留一概不碰。"""
    global created_plugin_id, created_plugin_slug
    notes: list[str] = []
    if created_plugin_id:
        run_db(delete_plugin_rows(created_plugin_id))
        notes.append(f"plugins#{created_plugin_id}")
    if created_plugin_slug:
        from app.core.config import settings

        root = Path(settings.PLUGIN_DIR)
        if not root.is_absolute():
            root = Path(__file__).resolve().parents[1] / root
        target = root / created_plugin_slug
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            notes.append(str(target))
    return "、".join(notes)


def main() -> int:
    # 断言失败也要把这次造的插件收掉，否则每跑一次就多一个 paid-xxxx 目录
    try:
        return _run()
    finally:
        done = cleanup_created_plugin()
        if done:
            print(f"\n（已清理本次造的插件：{done}）")


def _run() -> int:
    global created_plugin_id, created_plugin_slug

    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("0) 准备管理员与用户")
    su_name = f"pay_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": su_name, "password": PASSWORD})
    run_db(promote(su_name))
    su = login(client, su_name)

    user_name = f"buyer_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": user_name, "password": PASSWORD})
    uh = login(client, user_name)

    appid = f"1110{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "买家机器人"},
        headers=uh,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    print("1) 管理员配置商品")
    r = client.post(
        "/api/v1/admin/billing/packages",
        json={"name": "十万条包", "messages": 100000, "price": 30, "days": 30},
        headers=su,
    )
    check("创建配额包", r.status_code == 201, r.text)
    package_id = r.json().get("id") if r.status_code == 201 else None

    r = client.post(
        "/api/v1/admin/billing/agent/levels",
        json={
            # 等级名有唯一约束，加随机后缀保证测试可重复跑
            "name": f"金牌代理{uuid.uuid4().hex[:4]}",
            "discount": 0.8,
            "price": 50,
            "commission_rate": 0.2,
        },
        headers=su,
    )
    check("创建代理等级", r.status_code == 201, r.text)
    level_id = r.json().get("id") if r.status_code == 201 else None

    r = client.post(
        "/api/v1/admin/billing/agent/cards",
        json={"count": 2, "amount": 100, "type": "balance"},
        headers=su,
    )
    check("生成卡密", r.status_code == 201 and len(r.json()) == 2, r.text[:300])
    cards = r.json() if r.status_code == 201 else []
    card_code = cards[0]["code"] if cards else None

    r = client.get("/api/v1/billing/packages", headers=uh)
    check("用户能看到配额包", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])
    r = client.get("/api/v1/billing/agent/levels", headers=uh)
    check("用户能看到代理等级", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])

    print("2) 卡密兑换")
    check("初始余额 0", balance_of(client, uh) == 0.0, str(balance_of(client, uh)))
    if card_code:
        r = client.post("/api/v1/billing/cards/redeem", json={"code": card_code}, headers=uh)
        check("兑换成功", r.status_code == 200 and r.json()["ok"] is True, r.text[:200])
        check("余额变成 100", balance_of(client, uh) == 100.0, str(balance_of(client, uh)))

        r = client.post("/api/v1/billing/cards/redeem", json={"code": card_code}, headers=uh)
        check("同一张卡不能重复用（400）", r.status_code == 400, r.text[:200])

    r = client.get("/api/v1/billing/ledger", headers=uh)
    check("流水里有充值记录", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])

    print("3) 充值订单（下单 → 确认到账）")
    r = client.post(
        "/api/v1/billing/orders", json={"kind": "recharge", "amount": 50}, headers=uh
    )
    check("创建充值订单", r.status_code == 201, r.text)
    order_id = r.json().get("id") if r.status_code == 201 else None
    check("初始状态 pending", r.json().get("status") == "pending", r.text[:200])

    if order_id:
        r = client.post(f"/api/v1/billing/orders/{order_id}/pay", json={"provider": "manual"}, headers=uh)
        check("发起支付返回人工确认指引", r.status_code == 200 and r.json()["mode"] == "manual",
              r.text[:200])
        check("支付后余额还没变", balance_of(client, uh) == 100.0, str(balance_of(client, uh)))

        r = client.post(f"/api/v1/admin/billing/orders/{order_id}/confirm", headers=su)
        check("管理员确认到账", r.status_code == 200 and r.json()["status"] == "fulfilled",
              r.text[:200])
        check("余额变成 150", balance_of(client, uh) == 150.0, str(balance_of(client, uh)))

        r = client.post(f"/api/v1/admin/billing/orders/{order_id}/confirm", headers=su)
        check("重复确认被拒（400）", r.status_code == 400, r.text[:200])

    print("4) 配额包")
    if package_id:
        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": package_id, "bot_id": bot_id},
            headers=uh,
        )
        check("创建配额包订单", r.status_code == 201, r.text)
        qp_order = r.json().get("id") if r.status_code == 201 else None
        check("金额是 30", float(r.json().get("final_amount", 0)) == 30.0, r.text[:200])

        before_quota = client.get(f"/api/v1/bots/{bot_id}", headers=uh).json().get("quota")
        r = client.post(f"/api/v1/admin/billing/orders/{qp_order}/confirm", headers=su)
        check("确认后交付", r.status_code == 200 and r.json()["status"] == "fulfilled", r.text[:200])
        after_quota = client.get(f"/api/v1/bots/{bot_id}", headers=uh).json().get("quota")
        check("机器人额度 +100000", after_quota == before_quota + 100000,
              f"{before_quota} → {after_quota}")
        check("余额扣到 120", balance_of(client, uh) == 120.0, str(balance_of(client, uh)))

    print("5) 插件付费与作者分成")
    slug = f"paid-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_zip(slug), "application/zip")},
        headers=uh,
    )
    check("上传插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None
    if plugin_id:
        # 记下来给收尾用（只删这一个 slug）
        created_plugin_id = plugin_id
        created_plugin_slug = slug

    if plugin_id:
        run_db(publish_plugin(plugin_id, 20.0))

        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "plugin", "target_id": plugin_id},
            headers=uh,
        )
        check("创建插件订单", r.status_code == 201, r.text)
        p_order = r.json().get("id") if r.status_code == 201 else None
        check("金额是 20", float(r.json().get("final_amount", 0)) == 20.0, r.text[:200])

        before = balance_of(client, uh)
        r = client.post(f"/api/v1/admin/billing/orders/{p_order}/confirm", headers=su)
        check("插件订单交付", r.status_code == 200, r.text[:200])
        # 作者就是买家：扣 20 → 分成 70% = 14 → 净 -6
        check("净支出 6（扣20返14）", abs(balance_of(client, uh) - (before - 6)) < 0.01,
              f"{before} → {balance_of(client, uh)}")

        r = client.get(f"/api/v1/plugins/installed?bot_id={bot_id}", headers=uh)
        check("插件已安装到机器人",
              any(i["plugin_id"] == plugin_id for i in (r.json() or [])), r.text[:200])

        r = client.get("/api/v1/billing/ledger", headers=uh)
        kinds = [x["kind"] for x in (r.json() or [])]
        check("流水里有消费与分成", "consume" in kinds and "commission" in kinds, str(kinds[:8]))

    print("6) 代理升级与折扣")
    if level_id:
        before = balance_of(client, uh)
        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "agent_upgrade", "target_id": level_id},
            headers=uh,
        )
        check("创建升级订单", r.status_code == 201, r.text)
        up_order = r.json().get("id") if r.status_code == 201 else None
        check("升级价 50", float(r.json().get("final_amount", 0)) == 50.0, r.text[:200])

        r = client.post(f"/api/v1/admin/billing/orders/{up_order}/confirm", headers=su)
        check("确认升级", r.status_code == 200, r.text[:200])

        r = client.get("/api/v1/auth/me", headers=uh)
        check("角色变成 agent", r.json().get("role") == "agent", r.text[:200])

        # 折扣生效：配额包 30 元 → 0.8 折后 24
        if package_id:
            r = client.post(
                "/api/v1/billing/orders",
                json={"kind": "quota_package", "target_id": package_id, "bot_id": bot_id},
                headers=uh,
            )
            check("代理下单打 8 折（24 元）", abs(float(r.json().get("final_amount", 0)) - 24.0) < 0.01,
                  r.text[:200])
            # 取消掉，不影响后面
            client.post(f"/api/v1/admin/billing/orders/{r.json()['id']}/cancel", headers=su)

    print("7) 余额不足")
    cur = balance_of(client, uh)
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={"user_id": None, "amount": 0, "description": "占位"},
        headers=su,
    )
    # 先查自己的 user id
    r = client.get("/api/v1/admin/users", headers=su, params={"q": user_name})
    buyer_id = ((r.json().get("items") or [{}])[0]).get("id")
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={"user_id": buyer_id, "amount": -(cur - 1), "description": "测试扣到只剩 1 元"},
        headers=su,
    )
    check("管理员调账成功", r.status_code == 200, r.text[:200])
    check("余额调成 1", abs(balance_of(client, uh) - 1.0) < 0.01, str(balance_of(client, uh)))

    if package_id:
        r = client.post(
            "/api/v1/billing/orders",
            json={"kind": "quota_package", "target_id": package_id, "bot_id": bot_id},
            headers=uh,
        )
        poor_order = r.json().get("id")
        r = client.post(f"/api/v1/admin/billing/orders/{poor_order}/confirm", headers=su)
        check("余额不足确认失败（400）", r.status_code == 400, r.text[:200])
        check("提示里说了余额不足", "余额不足" in r.text, r.text[:200])
        check("余额没被扣", abs(balance_of(client, uh) - 1.0) < 0.01, str(balance_of(client, uh)))

    print("8) 权限与校验")
    r = client.get("/api/v1/admin/billing/orders", headers=uh)
    check("普通用户看后台订单 403", r.status_code == 403, r.text[:200])
    r = client.post(
        "/api/v1/admin/billing/adjust",
        json={"user_id": buyer_id, "amount": 100},
        headers=uh,
    )
    check("普通用户调账 403", r.status_code == 403, r.text[:200])
    r = client.post(
        "/api/v1/billing/orders", json={"kind": "recharge", "amount": -5}, headers=uh
    )
    check("负数充值被拒（422）", r.status_code == 422, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
