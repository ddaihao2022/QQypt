"""易支付（epay V1）支付通道测试。

不依赖真实易支付站：签名自己算、回调自己造。
验证链：后台配置 → 下单 → 拿收银台链接（含正确签名）→ 伪造回调 →
        验签/金额/状态三重校验 → 订单履约 → 幂等 → 同步跳转。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/pay_test.py
"""
from __future__ import annotations
import os

import sys
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.core.payments import yipay_sign  # noqa: E402


def db_config(key: str) -> str | None:
    """直连库读一条系统配置。

    为什么不用 HTTP：``yipay_key`` 在接口上只回显打码值（这是对的），
    但本脚本要「改之前先记住、跑完原样放回」，所以只能绕过接口读真值。
    只在本机测试脚本里这么干，业务代码不这么写。
    """
    import asyncio

    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.admin import SystemConfig

    async def _read():
        async with AsyncSessionLocal() as s:
            row = (
                await s.execute(select(SystemConfig).where(SystemConfig.key == key))
            ).scalar_one_or_none()
            return None if row is None else row.value

    return run_db(_read())


def db_restore_key(value: str | None) -> None:
    """把 yipay_key 写回原值（跑完收尾用）。"""
    import asyncio

    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.admin import SystemConfig

    async def _write():
        async with AsyncSessionLocal() as s:
            row = (
                await s.execute(select(SystemConfig).where(SystemConfig.key == "yipay_key"))
            ).scalar_one_or_none()
            if value is None:
                # 原本就没有这行配置：删掉测试期间新建的行，恢复到「不存在」
                if row is not None:
                    await s.delete(row)
            elif row is None:
                s.add(SystemConfig(key="yipay_key", value=value, description="易支付商户密钥"))
            else:
                row.value = value
            await s.commit()

    run_db(_write())

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
PID = "1001"
KEY = "epaytestkey2026abcdef"
GATEWAY = "https://pay.example.com"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra[:400]}")


def notify_params(order_no: str, money: str, *, trade_status: str = "TRADE_SUCCESS", key: str = KEY) -> dict:
    params = {
        "pid": PID,
        "trade_no": f"EP{int(time_now())}",
        "out_trade_no": order_no,
        "type": "alipay",
        "name": "余额充值",
        "money": money,
        "trade_status": trade_status,
    }
    params["sign"] = yipay_sign(params, key)
    params["sign_type"] = "MD5"
    return params


def time_now() -> float:
    import time

    return time.time()


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 管理员登录并配置易支付")
    r = client.post("/api/v1/auth/login", json={"username": os.environ.get("YPT_ADMIN_USER", "daiyu"), "password": os.environ.get("YPT_ADMIN_PASS", "ddaihao2022")})
    check("管理员登录", r.status_code == 200, r.text[:200])
    admin = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    # 先备份线上配置：这个脚本会改易支付设置，跑完必须原样放回去。
    # 密钥用直连库读（接口只给打码值），末尾 db_restore_key 写回。
    original = client.get("/api/v1/admin/config", headers=admin).json()
    backup = {
        "yipay_gateway": original.get("yipay_gateway") or "",
        "yipay_pid": original.get("yipay_pid") or "",
        "yipay_channel": original.get("yipay_channel") or "alipay",
        "yipay_return_url": original.get("yipay_return_url") or "",
        "yipay_platform_public_key": original.get("yipay_platform_public_key") or "",
    }
    original_key = db_config("yipay_key")

    r = client.patch(
        "/api/v1/admin/config",
        json={
            "yipay_gateway": GATEWAY,
            "yipay_pid": PID,
            "yipay_key": KEY,
            "yipay_channel": "alipay",
        },
        headers=admin,
    )
    check("写入易支付配置", r.status_code == 200, r.text[:300])
    cfg = r.json() if r.status_code == 200 else {}
    check("回显网关/PID", cfg.get("yipay_gateway") == GATEWAY and cfg.get("yipay_pid") == PID, str(cfg))
    check("密钥只回显打码值", "****" in (cfg.get("yipay_key_masked") or ""), str(cfg.get("yipay_key_masked")))
    check("回显里没有明文密钥", KEY not in str(cfg), "密钥泄漏")

    print("1) 新用户下单并选易支付")
    username = f"pay_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    token = client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    ).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    wallet = client.get("/api/v1/billing/wallet", headers=h).json()
    providers = {p["key"]: p for p in wallet.get("providers") or []}
    check("渠道列表含易支付", "yipay" in providers, str(list(providers)))
    check("易支付已标记可用", providers.get("yipay", {}).get("available") is True, str(providers.get("yipay")))
    check("人工确认仍在", "manual" in providers, str(list(providers)))

    r = client.post("/api/v1/billing/orders", json={"kind": "recharge", "amount": 12.34}, headers=h)
    check("下单 201", r.status_code == 201, r.text[:300])
    order = r.json() if r.status_code == 201 else {}
    order_id, order_no = order.get("id"), order.get("order_no")
    check("金额正确", abs(float(order.get("final_amount", 0)) - 12.34) < 0.01, str(order))

    r = client.post(f"/api/v1/billing/orders/{order_id}/pay", json={"provider": "yipay"}, headers=h)
    check("发起易支付 200", r.status_code == 200, r.text[:300])
    pay = r.json() if r.status_code == 200 else {}
    check("返回 redirect 模式", pay.get("mode") == "redirect", str(pay.get("mode")))
    pay_url = pay.get("pay_url") or ""
    check("收银台链接指向 submit.php", "/submit.php?" in pay_url, pay_url[:120])

    query = {k: v[0] for k, v in parse_qs(urlparse(pay_url).query).items()}
    check("带 pid", query.get("pid") == PID, str(query.get("pid")))
    check("带 out_trade_no", query.get("out_trade_no") == order_no, str(query.get("out_trade_no")))
    check("金额两位小数", query.get("money") == "12.34", str(query.get("money")))
    check("notify_url 指向本平台回调", "/api/v1/pay/yipay/notify" in (query.get("notify_url") or ""), str(query.get("notify_url")))
    check(
        "链接签名可被自己验过",
        yipay_sign(query, KEY) == query.get("sign"),
        f"{query.get('sign')} != {yipay_sign(query, KEY)}",
    )

    print("2) 回调校验：签错 / 钱不对 / 状态不对 都必须拒")
    bad = notify_params(order_no, "12.34", key="wrong-key")
    r = client.get("/api/v1/pay/yipay/notify", params=bad)
    check("签名错 → 400", r.status_code == 400, r.text[:200])

    short = notify_params(order_no, "0.01")
    r = client.get("/api/v1/pay/yipay/notify", params=short)
    check("金额不符 → 400", r.status_code == 400, r.text[:200])

    pending = notify_params(order_no, "12.34", trade_status="WAIT_BUYER_PAY")
    r = client.get("/api/v1/pay/yipay/notify", params=pending)
    check("未成功状态 → 400", r.status_code == 400, r.text[:200])

    r = client.get("/api/v1/pay/yipay/notify", params={"out_trade_no": "NOT_EXIST"})
    check("缺签名 → 400", r.status_code == 400, r.text[:200])

    check("上面几次都不该改状态", client.get("/api/v1/billing/orders", headers=h).json()[0]["status"] == "pending")

    print("3) 正常回调 → 履约")
    good = notify_params(order_no, "12.34")
    r = client.get("/api/v1/pay/yipay/notify", params=good)
    check("回调 200", r.status_code == 200, r.text[:200])
    check("响应体是 success", r.text.strip() == "success", r.text[:80])

    orders = client.get("/api/v1/billing/orders", headers=h).json()
    check("订单已履约", orders[0]["status"] == "fulfilled", str(orders[0]["status"]))
    check("订单渠道记为 yipay", orders[0].get("provider") == "yipay", str(orders[0].get("provider")))

    balance = client.get("/api/v1/billing/wallet", headers=h).json()["balance"]
    check("余额到账 12.34", abs(float(balance) - 12.34) < 0.01, str(balance))

    ledger = client.get("/api/v1/billing/ledger", headers=h).json()
    check("流水里有这笔充值", any(abs(float(x["amount"]) - 12.34) < 0.01 for x in ledger), str(ledger[:2]))

    print("4) 重复回调幂等")
    r = client.get("/api/v1/pay/yipay/notify", params=good)
    check("重复回调仍回 success", r.status_code == 200 and r.text.strip() == "success", f"{r.status_code} {r.text[:80]}")
    balance2 = client.get("/api/v1/billing/wallet", headers=h).json()["balance"]
    check("余额没有被重复加", abs(float(balance2) - float(balance)) < 0.001, f"{balance} -> {balance2}")

    print("5) POST 表单回调（有些站用 POST）")
    r2 = client.post("/api/v1/billing/orders", json={"kind": "recharge", "amount": 5}, headers=h)
    order2 = r2.json()
    client.post(f"/api/v1/billing/orders/{order2['id']}/pay", json={"provider": "yipay"}, headers=h)
    form = notify_params(order2["order_no"], "5.00")
    r = client.post("/api/v1/pay/yipay/notify", data=form)
    check("POST 表单回调成功", r.status_code == 200 and r.text.strip() == "success", f"{r.status_code} {r.text[:120]}")
    balance3 = client.get("/api/v1/billing/wallet", headers=h).json()["balance"]
    check("第二笔也到账", abs(float(balance3) - (float(balance) + 5)) < 0.01, str(balance3))

    print("6) 同步跳转只要 302 到前端，不改状态")
    r = client.get("/api/v1/pay/yipay/return", params={"out_trade_no": order_no}, follow_redirects=False)
    check("return 返回 302", r.status_code in (302, 307), str(r.status_code))
    check("跳转地址带订单号", order_no in (r.headers.get("location") or ""), str(r.headers.get("location")))

    print("7) V2（RSA）回调：用平台公钥验签")
    # 现场生成一对 RSA 密钥模拟「易支付平台」：私钥签名、公钥配到平台里
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    pub_b64 = "".join(pub_pem.decode().splitlines()[1:-1])  # 去掉 BEGIN/END 行

    r = client.patch(
        "/api/v1/admin/config",
        json={"yipay_platform_public_key": pub_b64},
        headers=admin,
    )
    check("写入平台公钥", r.status_code == 200, r.text[:200])

    r2 = client.post("/api/v1/billing/orders", json={"kind": "recharge", "amount": 3}, headers=h)
    order3 = r2.json()
    client.post(f"/api/v1/billing/orders/{order3['id']}/pay", json={"provider": "yipay"}, headers=h)

    from app.core.payments import yipay_sign_payload

    params = {
        "pid": PID,
        "trade_no": "RSA2026",
        "out_trade_no": order3["order_no"],
        "type": "alipay",
        "name": "余额充值",
        "money": "3.00",
        "trade_status": "TRADE_SUCCESS",
    }
    signature = private_key.sign(
        yipay_sign_payload(params).encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    import base64

    params["sign"] = base64.b64encode(signature).decode()
    params["sign_type"] = "RSA"

    r = client.get("/api/v1/pay/yipay/notify", params=params)
    check("RSA 回调验签通过", r.status_code == 200 and r.text.strip() == "success", f"{r.status_code} {r.text[:160]}")
    orders = client.get("/api/v1/billing/orders", headers=h).json()
    check("RSA 订单也履约了", any(o["order_no"] == order3["order_no"] and o["status"] == "fulfilled" for o in orders), str(orders[0]))

    # 篡改一个字段，RSA 必须报错
    tampered = dict(params, money="3.01")
    r = client.get("/api/v1/pay/yipay/notify", params=tampered)
    check("RSA 签名被篡改 → 400", r.status_code == 400, r.text[:160])

    # 收尾：清掉这对临时公钥，别留在线上配置里
    client.patch("/api/v1/admin/config", json={"yipay_platform_public_key": ""}, headers=admin)

    print("8) 未配置时不该假装能付")
    client.patch(
        "/api/v1/admin/config",
        json={"yipay_gateway": "", "yipay_pid": "", "yipay_key": ""},
        headers=admin,
    )
    r2 = client.post("/api/v1/billing/orders", json={"kind": "recharge", "amount": 1}, headers=h)
    r = client.post(f"/api/v1/billing/orders/{r2.json()['id']}/pay", json={"provider": "yipay"}, headers=h)
    check("未配置 → 400 且提示去后台配", r.status_code == 400 and "未配置" in (r.json().get("detail") or ""), r.text[:200])
    wallet = client.get("/api/v1/billing/wallet", headers=h).json()
    yipay = next((p for p in wallet["providers"] if p["key"] == "yipay"), {})
    check("未配置时 available=false", yipay.get("available") is False, str(yipay))

    # 把线上配置原样放回去（网关/PID/通道/公钥走接口，密钥走直连库）
    restore = dict(backup)
    client.patch("/api/v1/admin/config", json=restore, headers=admin)
    db_restore_key(original_key)
    after = client.get("/api/v1/admin/config", headers=admin).json()
    check(
        "跑完把商户配置还原了",
        (after.get("yipay_gateway") or "") == (backup.get("yipay_gateway") or "")
        and db_config("yipay_key") == original_key,
        f"配置未还原：{after.get('yipay_gateway')}",
    )

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
