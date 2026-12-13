"""邮件模板与 MIME 结构回归（不需要 SMTP）。

跑法（backend 目录）：
    python tests/mail_template_test.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import mail_templates  # noqa: E402
from app.services.mailer import build_message  # noqa: E402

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
    print("1) 验证码邮件")
    code_mail = mail_templates.render_code_email(
        app="QQ机器人SaaS平台",
        email="daiyubot@163.com",
        code="482913",
        action="注册账号",
        ttl_minutes=10,
        site_url="https://qqbot.sparkmaker.online",
    )
    check("主题里带验证码", "482913" in code_mail.subject, code_mail.subject)
    check("主题里带有效期", "10" in code_mail.subject, code_mail.subject)
    check("HTML 是完整文档", code_mail.html.startswith("<!DOCTYPE html>"), code_mail.html[:40])
    check("HTML 字数合理（>3KB，说明不是占位）", len(code_mail.html) > 3000, len(code_mail.html))
    check("验证码逐字间隔显示", "4 8 2 9 1 3" in code_mail.html)
    check("纯文本也有码（老客户端兜底）", "482913" in code_mail.text, code_mail.text[:80])
    check("带收件邮箱提示", "daiyubot@163.com" in code_mail.html)
    check("带平台入口", "qqbot.sparkmaker.online" in code_mail.html)
    check("用 table 布局（邮件客户端兼容）", "<table" in code_mail.html and "<div style=\"display:grid" not in code_mail.html)
    check("没有外链样式表", "<link" not in code_mail.html and "stylesheet" not in code_mail.html)

    print("2) 重置密码邮件")
    reset_mail = mail_templates.render_reset_email(
        app="QQ机器人SaaS平台",
        username="daiyu",
        link="https://qqbot.sparkmaker.online/login?reset_token=abc123",
        ttl_minutes=30,
        site_url="https://qqbot.sparkmaker.online",
    )
    check("主题里带「重置」", "重置" in reset_mail.subject, reset_mail.subject)
    check("HTML 里有按钮链接", 'href="https://qqbot.sparkmaker.online/login?reset_token=abc123"' in reset_mail.html)
    check("HTML 里有可复制的原始链接", "reset_token=abc123" in reset_mail.html)
    check("纯文本里有链接", "reset_token=abc123" in reset_mail.text)
    check("带用户名", "daiyu" in reset_mail.text, reset_mail.text[:60])

    print("3) 用户输入转义（防 HTML 注入）")
    evil = mail_templates.render_code_email(
        app="A",
        email="<script>alert(1)</script>@x.com",
        code="123456",
        action="注册账号",
        ttl_minutes=5,
    )
    check("邮箱里的标签被转义", "<script>" not in evil.html and "&lt;script&gt;" in evil.html)
    evil_user = mail_templates.render_reset_email(
        app="A",
        username='<img src=x onerror="alert(1)">',
        link="https://x.com/a?b=1&c=2",
        ttl_minutes=5,
    )
    check("用户名里的标签被转义", "<img" not in evil_user.html)
    check("链接里的 & 被转义", "b=1&amp;c=2" in evil_user.html)

    print("4) MIME 结构：multipart/alternative（text + html）")
    msg = build_message(
        "daiyubot@163.com", code_mail.subject, code_mail.text, code_mail.html
    )
    check("是 multipart/alternative", msg.get_content_type() == "multipart/alternative",
          msg.get_content_type())
    parts = list(msg.iter_parts())
    check("恰好两个 part", len(parts) == 2, len(parts))
    types = [p.get_content_type() for p in parts]
    check("第一个是纯文本", types[0] == "text/plain", types)
    check("第二个是 HTML", types[1] == "text/html", types)
    check("UTF-8 编码", (parts[1].get_content_charset() or "").lower() == "utf-8",
          parts[1].get_content_charset())
    check("HTML 内容能取回", "482913" in parts[1].get_content())
    check("标注为系统通知", msg["Auto-Submitted"] == "auto-generated", msg["Auto-Submitted"])

    text_only = build_message("a@b.com", "s", "hello")
    check("不给 HTML 时只发纯文本", text_only.get_content_type() == "text/plain",
          text_only.get_content_type())

    print("5) 无 SMTP 时不假装发送")
    import asyncio

    from app.core.config import settings
    from app.services.mailer import send_mail

    saved = settings.SMTP_HOST
    try:
        settings.SMTP_HOST = ""
        ok, reason = asyncio.run(send_mail("a@b.com", "s", "b"))
        check("返回 (False, SMTP 未配置)", ok is False and "未配置" in reason, reason)
    finally:
        settings.SMTP_HOST = saved

    # 留两份预览文件，方便直接在浏览器里看效果
    out = Path(__file__).resolve().parents[2] / ".build"
    out.mkdir(exist_ok=True)
    (out / "mail-preview-code.html").write_text(code_mail.html, encoding="utf-8")
    (out / "mail-preview-reset.html").write_text(reset_mail.html, encoding="utf-8")
    print(f"\n预览已写入 {out}\\mail-preview-*.html")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
