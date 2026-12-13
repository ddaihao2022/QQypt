"""交易通知邮件（到账 / 支付成功）回归。

跑法（backend 目录）：
    python tests/order_mail_test.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.services import mailer, mail_templates, order_mail  # noqa: E402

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


def main() -> int:
    print("1) 充值到账模板")
    recharge = mail_templates.render_paid_email(
        app="QQ机器人SaaS平台",
        username="daiyu",
        kind="recharge",
        title="账户充值 ¥50.00",
        amount=50.0,
        order_no="20261213010101ABCD",
        balance_after=128.5,
        channel="alipay",
        paid_at="2026-12-13 02:30",
        note="已入账 50.00 元",
        site_url="https://qqbot.sparkmaker.online",
    )
    check("主题写「充值成功 + 金额 + 余额」",
          "充值成功" in recharge.subject and "50.00" in recharge.subject
          and "128.50" in recharge.subject, recharge.subject)
    check("HTML 有订单号", "20261213010101ABCD" in recharge.html)
    check("HTML 有到账后余额", "128.50" in recharge.html)
    check("HTML 有支付方式的中文名", "支付宝" in recharge.html)
    check("HTML 有「查看钱包」按钮", "查看钱包" in recharge.html
          and 'href="https://qqbot.sparkmaker.online/wallet"' in recharge.html)
    check("纯文本含金额与余额", "50.00" in recharge.text and "128.50" in recharge.text,
          recharge.text[:120])
    check("纯文本不含 HTML 标签", "<table" not in recharge.text)

    print("2) 购买类（插件）模板")
    plugin = mail_templates.render_paid_email(
        app="QQ机器人SaaS平台",
        username="daiyu",
        kind="plugin",
        title="天气查询 插件",
        amount=9.9,
        order_no="20261213020202WXYZ",
        balance_after=118.6,
        channel="wxpay",
        paid_at="2026-12-13 02:31",
        note="已安装到机器人 18",
        site_url="https://qqbot.sparkmaker.online",
    )
    check("主题写「支付成功 + 商品名」",
          "支付成功" in plugin.subject and "天气查询" in plugin.subject, plugin.subject)
    check("HTML 有商品行", "商品" in plugin.html and "天气查询" in plugin.html)
    check("HTML 有交付结果", "已安装到机器人 18" in plugin.html)
    check("HTML 有微信支付", "微信支付" in plugin.html)
    check("不是充值文案", "到账后余额" not in plugin.html, plugin.html[:120])

    print("3) 转义")
    evil = mail_templates.render_paid_email(
        app="A",
        username="<b>x</b>",
        kind="recharge",
        title="充值",
        amount=1.0,
        order_no="NO1",
        balance_after=1.0,
    )
    check("用户名被转义", "<b>" not in evil.html and "&lt;b&gt;" in evil.html)

    print("4) notify_paid 的跳过规则")
    base = {
        "email": "a@b.com",
        "username": "u",
        "kind": "recharge",
        "title": "账户充值",
        "amount": 10.0,
        "order_no": "NO2",
        "balance_after": 10.0,
        "channel": "alipay",
        "paid_at": "2026-12-13 02:00",
        "note": "已入账 10.00 元",
    }
    check("金额为 0 不发", asyncio.run(order_mail.notify_paid({**base, "amount": 0})) is False)
    check("没有邮箱不发", asyncio.run(order_mail.notify_paid({**base, "email": ""})) is False)

    saved_host = settings.SMTP_HOST
    try:
        settings.SMTP_HOST = ""
        check("SMTP 未配置不发", asyncio.run(order_mail.notify_paid(base)) is False)

        print("5) 配置齐全时真的走发信（用假 sender 截获）")
        settings.SMTP_HOST = "smtp.example.com"
        captured: dict = {}

        async def fake_send(to, subject, body, html=None):
            captured.update(to=to, subject=subject, body=body, html=html)
            return True, "已发送"

        original = mailer.send_mail
        mailer.send_mail = fake_send  # order_mail 通过模块属性调用，能拦到
        try:
            sent = asyncio.run(order_mail.notify_paid(base))
        finally:
            mailer.send_mail = original

        check("返回已发送", sent is True, str(sent))
        check("收件人正确", captured.get("to") == "a@b.com", captured.get("to"))
        check("主题带平台与金额", "【" in (captured.get("subject") or "")
              and "10.00" in (captured.get("subject") or ""), captured.get("subject"))
        check("HTML 里有订单号", "NO2" in (captured.get("html") or ""))
        check("纯文本非空", bool((captured.get("body") or "").strip()))
    finally:
        settings.SMTP_HOST = saved_host

    # 留一份预览
    out = Path(__file__).resolve().parents[2] / ".build"
    out.mkdir(exist_ok=True)
    (out / "mail-preview-paid.html").write_text(recharge.html, encoding="utf-8")
    print(f"\n预览已写入 {out}\\mail-preview-paid.html")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
