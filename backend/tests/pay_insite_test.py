"""站内支付（V2 /api/pay/create）回归。

用一个本地假网关，验证「充值一步下单 + 拿二维码/跳转」这条链路，
不打真实易支付（避免每次跑回归都产生真订单）。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/pay_insite_test.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:8000"
ADMIN = ("daiyu", "ddaihao2022")
PASSWORD = "Passw0rd!2026"
TEST_KEY = "insitetestkey2026abcdef"

ok_count = 0
fail_count = 0

#: 假网关收到的最后一次请求参数
last_params: dict[str, str] = {}


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name}  {str(extra)[:300]}")


class GatewayHandler(BaseHTTPRequestHandler):
    """模拟易支付 V2：/api/pay/create 返回二维码或跳转。"""

    def log_message(self, *_args):  # 安静点
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode()
        params = {k: v[0] for k, v in parse_qs(body).items()}
        last_params.clear()
        last_params.update(params)

        channel = params.get("type")
        if channel == "alipay":
            payload = {"code": 0, "trade_no": f"MOCK_{uuid.uuid4().hex[:8]}",
                       "pay_type": "qrcode", "pay_info": "https://qr.alipay.com/mock-alipay"}
        elif channel == "wxpay":
            payload = {"code": 0, "trade_no": f"MOCK_{uuid.uuid4().hex[:8]}",
                       "pay_type": "jump", "pay_info": "https://pay.example.com/wx/mock"}
        else:
            payload = {"code": 1001, "msg": f"不支持的通道 {channel}"}

        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def md5_sign(params: dict, key: str) -> str:
    items = [
        f"{name}={params[name]}"
        for name in sorted(params)
        if name not in ("sign", "sign_type") and params[name] not in (None, "")
    ]
    return hashlib.md5(("&".join(items) + key).encode()).hexdigest()


def db_read_key(name: str) -> str | None:
    """直接读库拿明文密钥（接口只回显打码值，测试要能还原）。"""

    async def _read():
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.admin import SystemConfig

        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(select(SystemConfig).where(SystemConfig.key == name))
            ).scalar_one_or_none()
            return None if row is None else row.value

    return run_db(_read())


def db_write_key(name: str, value: str | None) -> None:
    async def _write():
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.admin import SystemConfig

        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(select(SystemConfig).where(SystemConfig.key == name))
            ).scalar_one_or_none()
            if value is None:
                if row is not None:
                    await session.delete(row)
            elif row is None:
                session.add(SystemConfig(key=name, value=value, description="测试写入"))
            else:
                row.value = value
            await session.commit()

    run_db(_write())


def main() -> int:
    server = HTTPServer(("127.0.0.1", 0), GatewayHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    gateway = f"http://127.0.0.1:{port}"

    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 管理员登录 + 把网关指到假服务")
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    check("管理员登录", r.status_code == 200, r.text[:160])
    admin = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    original = client.get("/api/v1/admin/config", headers=admin).json()
    backup = {
        "yipay_gateway": original.get("yipay_gateway") or "",
        "yipay_pid": original.get("yipay_pid") or "",
        "yipay_channel": original.get("yipay_channel") or "alipay",
        "yipay_return_url": original.get("yipay_return_url") or "",
        "yipay_platform_public_key": original.get("yipay_platform_public_key") or "",
    }
    original_key = db_read_key("yipay_key")
    db_write_key("yipay_key", TEST_KEY)
    r = client.patch("/api/v1/admin/config", json={
        "yipay_gateway": gateway,
        "yipay_pid": "1005",
        "yipay_channel": "alipay",
    }, headers=admin)
    check("配置写入", r.status_code == 200, r.text[:160])
    check("私钥已配置（只回显打码）",
          bool((r.json() or {}).get("yipay_merchant_private_key_masked")),
          str((r.json() or {}).get("yipay_merchant_private_key_masked"))[:80])

    print("1) 注册一个普通用户")
    username = f"insite_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    check("注册成功", r.status_code == 201, r.text[:200])
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    check("登录成功", r.status_code == 200, r.text[:160])
    user = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    print("2) 充值：一步拿到支付宝二维码")
    r = client.post("/api/v1/billing/recharge", json={"amount": 1.23, "channel": "alipay"},
                    headers=user)
    check("充值 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    data = r.json() if r.status_code == 200 else {}
    check("模式是二维码", data.get("mode") == "qrcode", str(data)[:200])
    check("二维码内容来自网关", data.get("qr_text") == "https://qr.alipay.com/mock-alipay",
          str(data.get("qr_text")))
    check("金额正确", abs(float(data.get("amount") or 0) - 1.23) < 1e-6, str(data.get("amount")))
    order = data.get("order") or {}
    check("订单通道落库", order.get("channel") == "alipay", str(order)[:200])
    check("订单支付方式落库", order.get("pay_mode") == "qrcode", str(order)[:200])
    check("订单状态 pending", order.get("status") == "pending", str(order.get("status")))

    print("3) 假网关收到的请求参数")
    check("带 sign 且 sign_type=RSA", bool(last_params.get("sign")) and last_params.get("sign_type") == "RSA",
          str(last_params)[:200])
    check("带 pid / money / out_trade_no",
          last_params.get("pid") == "1005" and last_params.get("money") == "1.23"
          and last_params.get("out_trade_no") == order.get("order_no"), str(last_params)[:200])
    check("带 notify_url 与 timestamp",
          "/api/v1/pay/yipay/notify" in (last_params.get("notify_url") or "")
          and (last_params.get("timestamp") or "").isdigit(), str(last_params)[:200])
    check("method=web / device=pc",
          last_params.get("method") == "web" and last_params.get("device") == "pc",
          str(last_params)[:200])

    print("4) 订单详情可查")
    order_id = order.get("id")
    r = client.get(f"/api/v1/billing/orders/{order_id}", headers=user)
    check("详情 200", r.status_code == 200, r.text[:160])
    check("详情带二维码原文", (r.json() or {}).get("pay_info") == "https://qr.alipay.com/mock-alipay",
          str(r.json())[:200])

    print("5) 续付：换成微信 → 网关给跳转链接")
    r = client.post(f"/api/v1/billing/orders/{order_id}/pay-intent",
                    json={"provider": "yipay", "channel": "wxpay"}, headers=user)
    check("续付 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    d2 = r.json() if r.status_code == 200 else {}
    check("模式是跳转", d2.get("mode") == "jump", str(d2)[:200])
    check("跳转链接来自网关", d2.get("pay_url") == "https://pay.example.com/wx/mock", str(d2.get("pay_url")))
    check("订单通道已改成 wxpay", (d2.get("order") or {}).get("channel") == "wxpay",
          str(d2.get("order"))[:160])

    print("6) 参数校验与越权")
    r = client.post("/api/v1/billing/recharge", json={"amount": 0, "channel": "alipay"}, headers=user)
    check("金额 0 被拒（422）", r.status_code == 422, str(r.status_code))
    r = client.post("/api/v1/billing/recharge", json={"amount": 10, "channel": "paypal"}, headers=user)
    check("未知通道被拒（422）", r.status_code == 422, str(r.status_code))

    other = f"insite_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    oh = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    r = client.get(f"/api/v1/billing/orders/{order_id}", headers=oh)
    check("别人看不到这笔订单（404）", r.status_code == 404, str(r.status_code))
    r = client.post(f"/api/v1/billing/orders/{order_id}/pay-intent",
                    json={"provider": "yipay", "channel": "alipay"}, headers=oh)
    check("别人不能续付（404）", r.status_code == 404, str(r.status_code))

    print("7) 模拟网关回调 → 订单履约、余额入账")
    before_wallet = client.get("/api/v1/billing/wallet", headers=user).json()
    before_balance = float(before_wallet.get("balance") or 0)

    notice = {
        "pid": "1005",
        "trade_no": d2.get("trade_no") or "MOCK_TRADE",
        "out_trade_no": order.get("order_no"),
        "type": "wxpay",
        "name": order.get("title") or "账户充值",
        "money": f"{float(order.get('final_amount') or 1.23):.2f}",
        "trade_status": "TRADE_SUCCESS",
    }
    notice["sign"] = md5_sign(notice, TEST_KEY)
    notice["sign_type"] = "MD5"
    r = client.post("/api/v1/pay/yipay/notify", data=notice)
    check("回调被接受（success）", r.status_code == 200 and "success" in r.text.lower(),
          f"{r.status_code} {r.text[:160]}")

    r = client.get(f"/api/v1/billing/orders/{order_id}", headers=user)
    check("订单已履约", (r.json() or {}).get("status") == "fulfilled",
          str((r.json() or {}).get("status")))
    after_wallet = client.get("/api/v1/billing/wallet", headers=user).json()
    delta = round(float(after_wallet.get("balance") or 0) - before_balance, 2)
    check("余额已到账", abs(delta - 1.23) < 1e-6, f"delta={delta}")

    print("8) 还原网关配置与商户密钥")
    client.patch("/api/v1/admin/config", json=backup, headers=admin)
    db_write_key("yipay_key", original_key)
    after = client.get("/api/v1/admin/config", headers=admin).json()
    check("网关已还原", (after.get("yipay_gateway") or "") == (backup.get("yipay_gateway") or ""),
          str(after.get("yipay_gateway")))
    check("密钥已还原", db_read_key("yipay_key") == original_key,
          str(db_read_key("yipay_key"))[:8])

    server.shutdown()
    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
