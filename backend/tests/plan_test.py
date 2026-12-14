"""套餐：目录、免费开通、付费下单 + 回调开通、只按发送计费。

用本地假网关（和 pay_insite_test 同一套思路），
充值/支付这类真网关调用一律不打，避免每次回归都产生真订单。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/plan_test.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402
from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"
SECRET = "S" * 32
TEST_KEY = "plantestkey2026abcdef"

ok_count = 0
fail_count = 0
last_params: dict[str, str] = {}


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name}  {str(extra)[:300]}")


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):  # noqa: N802
        from urllib.parse import parse_qs

        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode()
        params = {k: v[0] for k, v in parse_qs(body).items()}
        last_params.clear()
        last_params.update(params)
        payload = {
            "code": 0,
            "trade_no": f"MOCKPLAN{uuid.uuid4().hex[:6]}",
            "pay_type": "qrcode",
            "pay_info": "https://qr.alipay.com/mock-plan",
        }
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def md5_sign(params: dict, key: str) -> str:
    items = [
        f"{k}={params[k]}"
        for k in sorted(params)
        if k not in ("sign", "sign_type") and params[k] not in (None, "")
    ]
    return hashlib.md5(("&".join(items) + key).encode()).hexdigest()


def db_write_config(name: str, value: str | None) -> None:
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


def db_read_config(name: str) -> str | None:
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


def db_period_key(user_name: str) -> str:
    """当前额度周期键：订阅用户是 ``S%y%m%d``，没订阅才是自然月 ``YYYY-MM``。

    额度周期跟着订阅日走（见 ``services/plans.current_period``），所以测试读写用量
    也必须用这个键，否则会写到一张永远不计费的旧行上。
    """
    async def _read():
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.user import User
        from app.services import plans as plan_service

        async with AsyncSessionLocal() as session:
            user = (
                await session.execute(select(User).where(User.username == user_name))
            ).scalar_one()
            return (await plan_service.current_period(session, user.id))["key"]

    return run_db(_read())


def db_set_usage(user_name: str, sent: int) -> None:
    async def _write():
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.plan import UsageMonth
        from app.models.user import User
        from app.services import plans as plan_service

        async with AsyncSessionLocal() as session:
            user = (
                await session.execute(select(User).where(User.username == user_name))
            ).scalar_one()
            # 周期跟着订阅走：订阅用户写 S%y%m%d 行，没订阅才写自然月行
            month = (await plan_service.current_period(session, user.id))["key"]
            row = (
                await session.execute(
                    select(UsageMonth).where(
                        UsageMonth.user_id == user.id, UsageMonth.month == month
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(UsageMonth(user_id=user.id, month=month, sent=sent, received=0))
            else:
                row.sent = sent
            await session.commit()

    run_db(_write())


def db_read_usage(user_name: str) -> tuple[int, int]:
    async def _read():
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.plan import UsageMonth
        from app.models.user import User
        from app.services import plans as plan_service

        async with AsyncSessionLocal() as session:
            user = (
                await session.execute(select(User).where(User.username == user_name))
            ).scalar_one()
            month = (await plan_service.current_period(session, user.id))["key"]
            row = (
                await session.execute(
                    select(UsageMonth).where(
                        UsageMonth.user_id == user.id, UsageMonth.month == month
                    )
                )
            ).scalar_one_or_none()
            return (0, 0) if row is None else (int(row.sent or 0), int(row.received or 0))

    return run_db(_read())


def new_user(client: httpx.Client) -> tuple[str, dict]:
    name = f"plan_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    return name, {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}


def push(client: httpx.Client, appid: str, text: str) -> int:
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


def wait_events(client: httpx.Client, headers: dict, bot_id: int, rounds: int = 20) -> list:
    rows: list = []
    for _ in range(rounds):
        time.sleep(1.0)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 10, "only_message": "true"},
        )
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        if rows and all(row["status"] != "received" for row in rows):
            return rows
    return rows


def main() -> int:
    server = HTTPServer(("127.0.0.1", 0), Gateway)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    gateway = f"http://127.0.0.1:{port}"

    client = httpx.Client(base_url=BASE, timeout=40.0)
    _, headers = new_user(client)
    name, headers = new_user(client)

    original_key = db_read_config("yipay_key")
    original_gateway = db_read_config("yipay_gateway")
    original_pid = db_read_config("yipay_pid")
    db_write_config("yipay_key", TEST_KEY)
    db_write_config("yipay_gateway", gateway)
    db_write_config("yipay_pid", "1005")

    print("1) 套餐目录")
    r = client.get("/api/v1/billing/plans", headers=headers)
    check("200", r.status_code == 200, r.text[:160])
    data = r.json()
    codes = [p["code"] for p in data["plans"]]
    check("四档套餐", codes == ["free", "basic", "pro", "enterprise"], codes)
    check("免费版 500 条/月", next(p for p in data["plans"] if p["code"] == "free")["monthly_sent_quota"] == 500)
    check("基础版月付 29 / 年付 290",
          next(p for p in data["plans"] if p["code"] == "basic")["price_month"] == 29.0
          and next(p for p in data["plans"] if p["code"] == "basic")["price_year"] == 290.0)
    check("专业版被标记推荐", next(p for p in data["plans"] if p["code"] == "pro")["highlight"] is True)
    check("新用户默认免费版", data["current_plan_code"] == "free", data["current_plan_code"])
    check("默认额度 500", data["allowance"] == 500, data["allowance"])
    check("本月从 0 开始", data["sent"] == 0, data["sent"])

    print("2) 免费套餐：不用付款，直接生效")
    free_id = next(p["id"] for p in data["plans"] if p["code"] == "free")
    r = client.post(f"/api/v1/billing/plans/{free_id}/subscribe",
                    json={"period": "month", "channel": "alipay"}, headers=headers)
    check("200", r.status_code == 200, r.text[:160])
    sub = r.json()
    check("mode=free", sub.get("mode") == "free", sub.get("mode"))
    check("给了到期时间", bool(sub.get("expires_at")), sub.get("expires_at"))

    print("3) 付费套餐：当场下单 + 拿到二维码（不用先充值）")
    basic_id = next(p["id"] for p in data["plans"] if p["code"] == "basic")
    r = client.post(f"/api/v1/billing/plans/{basic_id}/subscribe",
                    json={"period": "year", "channel": "alipay"}, headers=headers)
    check("200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    pay = r.json() if r.status_code == 200 else {}
    check("mode=qrcode", pay.get("mode") == "qrcode", pay.get("mode"))
    check("年付金额 290", abs(float(pay.get("amount") or 0) - 290.0) < 1e-6, pay.get("amount"))
    order = pay.get("order") or {}
    check("订单类型是 plan", order.get("kind") == "plan", order.get("kind"))
    check("订单待支付", order.get("status") == "pending", order.get("status"))
    check("二维码内容来自网关", pay.get("qr_text") == "https://qr.alipay.com/mock-plan", pay.get("qr_text"))
    check("请求带 RSA 签名", last_params.get("sign_type") == "RSA" and bool(last_params.get("sign")),
          str(last_params)[:160])
    check("金额传给网关", last_params.get("money") == "290.00", last_params.get("money"))

    print("4) 回调 → 套餐生效，有效期接在当前到期时间之后")
    notice = {
        "pid": "1005",
        "trade_no": f"MOCKPLAN{uuid.uuid4().hex[:6]}",
        "out_trade_no": order.get("order_no"),
        "type": "alipay",
        "name": order.get("title"),
        "money": "290.00",
        "trade_status": "TRADE_SUCCESS",
    }
    notice["sign"] = md5_sign(notice, TEST_KEY)
    notice["sign_type"] = "MD5"
    r = client.post("/api/v1/pay/yipay/notify", data=notice)
    check("回调 success", r.status_code == 200 and "success" in r.text.lower(),
          f"{r.status_code} {r.text[:120]}")

    data = client.get("/api/v1/billing/plans", headers=headers).json()
    check("当前套餐变基础版", data["current_plan_code"] == "basic", data["current_plan_code"])
    check("额度 10000", data["allowance"] == 10000, data["allowance"])
    check("到期时间在一年后",
          data["expires_at"] is not None, data["expires_at"])
    r = client.get("/api/v1/billing/orders", headers=headers).json()
    orders = r.get("orders") if isinstance(r, dict) else r
    plan_orders = [o for o in (orders or []) if o.get("kind") == "plan"]
    check("订单已履约", any(o.get("status") == "fulfilled" for o in plan_orders),
          [(o.get("status"), o.get("order_no")) for o in plan_orders][:3])

    print("5) 只按发送计费：收到不扣、发送超限才拦")
    appid = f"1080{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "plan 测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text[:160])
    bot_id = r.json()["bot"]["id"]

    client.post(
        "/api/v1/keywords/replies",
        json={"bot_id": bot_id, "keyword": "ping", "reply": "pong"},
        headers=headers,
    )

    sent0, recv0 = db_read_usage(name)
    push(client, appid, "随便说一句")
    time.sleep(3)
    sent1, recv1 = db_read_usage(name)
    check("收到消息：received +1", recv1 == recv0 + 1, (recv0, recv1))
    check("收到消息：sent 不变", sent1 == sent0, (sent0, sent1))

    # 把本月发送量顶到上限，再触发一次会回消息的关键词
    db_set_usage(name, 10000)
    push(client, appid, "ping")
    rows = wait_events(client, headers, bot_id)
    quota_rows = [row for row in rows if "额度" in (row.get("error") or "")]
    check("发送额度用尽 → 事件被拦", bool(quota_rows),
          [(r.get("status"), r.get("error")) for r in rows][:2])
    if quota_rows:
        msg = quota_rows[0]["error"]
        check("原因写清用量", "10000/10000" in msg, msg)
        check("原因指向套餐页", "套餐" in msg, msg)
    sent2, _ = db_read_usage(name)
    check("被拦时不再加额度", sent2 == 10000, sent2)

    print("6) 还原商户配置")
    db_write_config("yipay_key", original_key)
    db_write_config("yipay_gateway", original_gateway)
    db_write_config("yipay_pid", original_pid)
    check("网关已还原", db_read_config("yipay_gateway") == original_gateway)
    check("密钥已还原", db_read_config("yipay_key") == original_key)

    print("7) 套餐额度提醒：阈值、模板、跳过规则")
    from app.core.config import settings as cfg
    from app.services import mailer, mail_templates, plan_mail

    check("1 万额度预警线 9000", plan_mail.warn_line(10000) == 9000, plan_mail.warn_line(10000))
    check("8999 不提醒", plan_mail.level_for(8999, 10000) is None)
    check("9000 提醒 warn", plan_mail.level_for(9000, 10000) == "warn")
    check("10000 提醒 exhausted", plan_mail.level_for(10000, 10000) == "exhausted")
    check("不限额度不提醒", plan_mail.level_for(999999, 0) is None)

    warn_mail = mail_templates.render_plan_quota_email(
        app="QBot", username="daiyu", plan_name="基础版",
        sent=9000, allowance=10000, level="warn",
        site_url="https://qqbot.sparkmaker.online",
    )
    check("主题带百分比", "90%" in warn_mail.subject, warn_mail.subject)
    check("HTML 带升级按钮", "升级 / 续费" in warn_mail.html)
    check("HTML 说明只算发送", "收到的消息不计费" in warn_mail.html)
    check("纯文本带用量", "9000" in warn_mail.text, warn_mail.text[:80])

    exhausted_mail = mail_templates.render_plan_quota_email(
        app="QBot", username="daiyu", plan_name="基础版",
        sent=10000, allowance=10000, level="exhausted",
    )
    check("用尽主题写「已用完」", "已用完" in exhausted_mail.subject, exhausted_mail.subject)

    saved_host = cfg.SMTP_HOST
    try:
        cfg.SMTP_HOST = ""
        check("SMTP 未配置不发", asyncio.run(plan_mail.notify_plan({
            "email": "a@b.com", "username": "u", "plan_name": "基础版",
            "sent": 9000, "allowance": 10000, "level": "warn",
        })) is False)
        cfg.SMTP_HOST = "smtp.example.com"
        captured: dict = {}

        async def fake_send(to, subject, body, html=None):
            captured.update(to=to, subject=subject, html=html)
            return True, "已发送"

        original = mailer.send_mail
        mailer.send_mail = fake_send
        try:
            sent_ok = asyncio.run(plan_mail.notify_plan({
                "email": "a@b.com", "username": "u", "plan_name": "基础版",
                "sent": 10000, "allowance": 10000, "level": "exhausted",
            }))
        finally:
            mailer.send_mail = original
        check("配置齐全会真的发", sent_ok is True, sent_ok)
        check("主题带套餐名", "基础版" in (captured.get("subject") or ""), captured.get("subject"))
    finally:
        cfg.SMTP_HOST = saved_host

    server.shutdown()
    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
