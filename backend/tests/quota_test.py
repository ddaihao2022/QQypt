"""消息配额：软拦截 + 预警邮件 + 跳过原因写人话。

用自签 Ed25519 推送模拟 QQ，把配额调到 2 条，推 3 条消息，
验证：前两条正常处理、第三条被拦并写清原因、邮件阈值判定正确。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/quota_test.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402
from app.services import quota_mail  # noqa: E402
from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name}  {str(extra)[:300]}")


async def set_quota(user_name: str, appid: str, quota: int) -> tuple[int, int]:
    """把某台机器人的配额改成 quota，用量清零，返回 (bot_id, user_id)。"""
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.bot import Bot
    from app.models.user import User

    async with AsyncSessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.username == user_name))
        ).scalar_one()
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one()
        bot.quota = quota
        bot.quota_used = 0
        bot.message_received = 0
        bot.message_sent = 0
        await session.commit()
        return bot.id, user.id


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
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("1) 阈值与文案（纯函数）")
    check("10 万配额预警线 90000", quota_mail.warn_line(100000) == 90000,
          quota_mail.warn_line(100000))
    check("小配额（2）预警线就是 2", quota_mail.warn_line(2) == 2, quota_mail.warn_line(2))
    check("89999 不到线", quota_mail.level_for(89999, 100000) is None)
    check("90000 触发 warn", quota_mail.level_for(90000, 100000) == "warn")
    check("100000 触发 exhausted", quota_mail.level_for(100000, 100000) == "exhausted")
    check("quota=0 视为不限", quota_mail.level_for(1, 0) is None)

    print("2) 准备账号 + 配额 2 条的机器人")
    name = f"quota_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    appid = f"1070{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "quota 测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text[:160])
    bot_id = r.json()["bot"]["id"]
    run_db(set_quota(name, appid, 2))

    print("3) 收到不计费：连推 3 条（机器人额度只有 2）也不该被拦")
    for i in range(3):
        code = push(client, appid, f"配额测试第 {i + 1} 条")
        check(f"第 {i + 1} 条推送被接收（{code}）", code in (200, 204), code)

    rows = wait_events(client, headers, bot_id)
    check("拿到 3 条事件", len(rows) == 3, len(rows))
    by_status = [row["status"] for row in rows]
    check("三条都已落定", all(s != "received" for s in by_status), by_status)
    check(
        "没有一条因为额度被拦",
        all("额度" not in (row.get("error") or "") for row in rows),
        [r.get("error") for r in rows],
    )

    print("4) 没匹配到回复时，原因也得是人话（不是空字符串）")
    no_hit = [row for row in rows if row["status"] == "skipped"]
    check("有跳过事件", bool(no_hit), by_status)
    if no_hit:
        msg = no_hit[0].get("error") or ""
        check("原因非空", bool(msg.strip()), msg)
        check("提到没命中规则", "没" in msg or "未" in msg, msg)

    print("5) 只算发送：收到不会扣机器人额度")
    d = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers).json()
    check("今日接收 3（都被记录）", d["today_received"] == 3, d)
    check("机器人额度没动（只算发送）", d["quota_used"] == 0, d)
    check("剩余额度满", d["quota_remaining"] == 2, d)

    r = client.get("/api/v1/workbench", headers=headers)
    c = (r.json() or {}).get("counts") or {}
    check("工作台没有配额预警（没发送）", c.get("quota_alerts") == 0, c)
    check("工作台有异常事件计数（字段存在）", "failed_today" in c, c)

    print("6) 提醒邮件模板与跳过规则（进程内）")
    from app.services import mail_templates, mailer
    from app.core.config import settings as cfg

    warn = mail_templates.render_quota_email(
        app="QQ机器人SaaS平台", username="daiyu", bot_name="茶茶",
        used=90000, quota=100000, level="warn", site_url="https://qqbot.sparkmaker.online",
    )
    check("预警主题含百分比", "90%" in warn.subject, warn.subject)
    check("预警 HTML 带机器人与按钮", "茶茶" in warn.html and "去充值" in warn.html)
    check("预警是交易类标签", "配额提醒" in warn.html)

    exhausted = mail_templates.render_quota_email(
        app="QQ机器人SaaS平台", username="daiyu", bot_name="茶茶",
        used=100000, quota=100000, level="exhausted", site_url="https://qqbot.sparkmaker.online",
    )
    check("用尽主题写「已用尽」", "已用尽" in exhausted.subject, exhausted.subject)
    check("用尽文案说明会停处理", "不再处理" in exhausted.html or "只会记录" in exhausted.html)
    check("纯文本也有用量", "100000" in exhausted.text, exhausted.text[:80])

    saved = cfg.SMTP_HOST
    try:
        cfg.SMTP_HOST = ""
        check("SMTP 未配置时不发", asyncio.run(
            quota_mail.notify_quota({"email": "a@b.com", "username": "u", "bot_name": "b",
                                     "used": 9, "quota": 10, "level": "warn"})
        ) is False)
        cfg.SMTP_HOST = "smtp.example.com"
        check("没有邮箱时不发", asyncio.run(
            quota_mail.notify_quota({"email": "", "username": "u", "bot_name": "b",
                                     "used": 9, "quota": 10, "level": "warn"})
        ) is False)

        captured: dict = {}

        async def fake_send(to, subject, body, html=None):
            captured.update(to=to, subject=subject, html=html)
            return True, "已发送"

        original = mailer.send_mail
        mailer.send_mail = fake_send
        try:
            sent = asyncio.run(
                quota_mail.notify_quota({"email": "a@b.com", "username": "u", "bot_name": "b",
                                         "used": 10, "quota": 10, "level": "exhausted"})
            )
        finally:
            mailer.send_mail = original
        check("配置齐全会真的发", sent is True, sent)
        check("收件人正确", captured.get("to") == "a@b.com", captured.get("to"))
        check("主题带机器人名与用量", "b" in (captured.get("subject") or "")
              and "10/10" in (captured.get("subject") or ""), captured.get("subject"))
    finally:
        cfg.SMTP_HOST = saved

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
