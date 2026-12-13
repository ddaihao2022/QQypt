"""邮件模板（HTML + 纯文本双版本）。

为什么手写 table 布局
--------------------
邮件客户端（Outlook / QQ 邮箱 / 网易 / Gmail）对 CSS 的支持停留在 2010 年前后：
不支持 flex/grid，`<style>` 在部分客户端会被剥掉，外链 CSS 一律不加载。
所以这里只用 **table + 行内样式**，宽度固定 560px，颜色写死（不走 CSS 变量）。

设计沿用站点品牌：
    QQ Blue   #146BFF      主色 / 按钮
    Signal    #C9FF3D      一条强调线
    Cloud     #F4F7FB      页面底色
    Ink       #111827      正文

两个模板：
    render_code_email  —— 验证码（注册 / 绑定邮箱 / 重置密码共用）
    render_reset_email —— 找回密码的重置链接

所有用户输入都过 ``html.escape``，避免把邮箱/用户名原样注入 HTML。
"""
from __future__ import annotations

import html
from dataclasses import dataclass

BLUE = "#146BFF"
LIME = "#C9FF3D"
CLOUD = "#F4F7FB"
INK = "#111827"
MUTED = "#5B6472"
BORDER = "#DCE3EE"

FONT_STACK = (
    "'Noto Sans SC','PingFang SC','Microsoft YaHei','Helvetica Neue',Arial,sans-serif"
)
MONO_STACK = "'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace"

#: 应用下载/官网入口（页脚展示用，没有就不显示）
DEFAULT_SITE_LABEL = "QBot 机器人平台"


@dataclass
class RenderedMail:
    subject: str
    text: str
    html: str


def _esc(value: str | None) -> str:
    return html.escape((value or "").strip(), quote=True)


def _layout(*, app: str, title: str, preheader: str, body: str, footer_note: str, tag: str = "账号安全 · 自动通知") -> str:
    """所有模板共用的骨架：底色 + 品牌头 + 卡片 + 页脚。

    注意几个兼容性取舍：
    - 头部不用「定高 td + 圆角色块」那套，改成一行 table（点 + 字），
      Outlook / LibreOffice 这类渲染器都能正确显示；
    - 预标题用 font-size:0 + 同底色，即使渲染器无视 display:none 也看不见；
    - 卡片用两行拼：顶部一条荧光绿 + 白色内容区，圆角在支持的客户端里生效。
    """
    safe_app = _esc(app)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="x-apple-disable-message-reformatting" />
<title>{_esc(title)}</title>
</head>
<body style="margin:0;padding:0;background:{CLOUD};-webkit-font-smoothing:antialiased;">
  <!-- 收件箱预览文字：正常客户端看不到（font-size:0 + 与底色相同） -->
  <div style="display:none;font-size:0;line-height:0;max-height:0;max-width:0;opacity:0;
              overflow:hidden;color:{CLOUD};mso-hide:all;">{_esc(preheader)}</div>

  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
         style="background:{CLOUD};">
    <tr>
      <td align="center" style="padding:26px 12px 30px 12px;">
        <table role="presentation" width="560" cellpadding="0" cellspacing="0" border="0"
               style="width:560px;max-width:100%;">

          <!-- 卡片：荧光绿描边当品牌头，避免「独立色条 + 卡片」在部分客户端里错位 -->
          <tr>
            <td style="background:#ffffff;border:1px solid {BORDER};border-top:4px solid {LIME};
                       border-radius:16px;padding:22px 30px 26px 30px;
                       font-family:{FONT_STACK};font-size:14px;line-height:1.75;color:{INK};">

              <!-- 品牌行用普通 div（不套嵌套表格）：所有邮件客户端与 HTML 渲染器都认 -->
              <div style="font-family:{FONT_STACK};font-size:12px;font-weight:700;
                          color:{MUTED};letter-spacing:0.2px;padding-bottom:10px;
                          border-bottom:1px solid #EDF1F7;margin-bottom:18px;">
                {safe_app} · {_esc(tag)}
              </div>

              {body}
            </td>
          </tr>

          <!-- 页脚 -->
          <tr>
            <td style="padding:16px 4px 0 4px;font-family:{FONT_STACK};font-size:11.5px;
                       line-height:1.85;color:{MUTED};">
              {footer_note}
              <br />
              这是系统发出的通知邮件，请勿直接回复。
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def _code_block(code: str) -> str:
    """验证码：等宽、加大字距，屏幕上一眼能读，也方便选中复制。"""
    spaced = " ".join(list(code)) if code.isdigit() else code
    return f"""
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:22px 0 6px 0;">
        <tr>
          <td align="center"
              style="background:{CLOUD};border:1px solid {BORDER};border-radius:14px;
                     padding:18px 10px;">
            <div style="font-family:{MONO_STACK};font-size:34px;font-weight:700;
                        letter-spacing:8px;color:{BLUE};line-height:1.2;
                        padding-left:8px;">{_esc(spaced)}</div>
            <div style="font-family:{FONT_STACK};font-size:11.5px;color:{MUTED};
                        margin-top:6px;">验证码（区分用途，请勿转发）</div>
          </td>
        </tr>
      </table>
    """


def _button(url: str, label: str) -> str:
    """邮件按钮：table 实现的「胶囊」，不依赖 padding/line-height 的浏览器差异。"""
    safe_url = _esc(url)
    return f"""
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="margin:22px 0 6px 0;">
        <tr>
          <td align="center" bgcolor="{BLUE}"
              style="background:{BLUE};border-radius:999px;">
            <a href="{safe_url}" target="_blank" rel="noopener"
               style="display:inline-block;padding:13px 30px;font-family:{FONT_STACK};
                      font-size:14.5px;font-weight:700;color:#ffffff;text-decoration:none;
                      border-radius:999px;">{_esc(label)}</a>
          </td>
        </tr>
      </table>
    """


def render_code_email(
    *,
    app: str,
    email: str,
    code: str,
    action: str,
    ttl_minutes: int,
    site_url: str = "",
) -> RenderedMail:
    """验证码邮件（注册 / 绑定邮箱 / 重置密码）。"""
    safe_email = _esc(email)
    subject = f"【{app}】{action}验证码：{code}（{ttl_minutes} 分钟内有效）"

    body = f"""
      <div style="font-size:22px;font-weight:800;letter-spacing:-0.6px;color:{INK};
                  line-height:1.3;">{_esc(action)}</div>
      <p style="margin:12px 0 0 0;color:{MUTED};">
        你好，你正在{_esc(action)}，请使用下面的验证码完成验证：
      </p>
      {_code_block(code)}
      <p style="margin:14px 0 0 0;color:{MUTED};font-size:13px;">
        验证码 <strong style="color:{INK};">{ttl_minutes} 分钟</strong>内有效，且只能使用一次。
        收件邮箱：<strong style="color:{INK};">{safe_email}</strong>
      </p>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:20px 0 0 0;">
        <tr>
          <td style="border-left:3px solid {LIME};padding:8px 0 8px 12px;
                     font-size:12.5px;color:{MUTED};line-height:1.7;">
            如果这不是你本人的操作，忽略这封邮件即可，你的账号不会发生任何变化。
            若频繁收到此类邮件，建议尽快修改密码。
          </td>
        </tr>
      </table>
    """

    footer = (
        f"本邮件由 {_esc(app)} 自动发送。"
        + (f'<br />平台入口：<a href="{_esc(site_url)}" style="color:{BLUE};'
           f'text-decoration:none;">{_esc(site_url)}</a>' if site_url else "")
    )

    text = (
        f"{action}\n\n"
        f"验证码：{code}\n"
        f"有效期：{ttl_minutes} 分钟，仅可使用一次\n"
        f"收件邮箱：{email}\n\n"
        "如果不是你本人操作，忽略本邮件即可。\n"
        f"—— {app}\n"
    )

    return RenderedMail(
        subject=subject,
        text=text,
        html=_layout(
            app=app,
            title=f"{action}验证码",
            preheader=f"你的验证码是 {code}，{ttl_minutes} 分钟内有效。",
            body=body,
            footer_note=footer,
        ),
    )


def render_reset_email(
    *,
    app: str,
    username: str,
    link: str,
    ttl_minutes: int,
    site_url: str = "",
) -> RenderedMail:
    """找回密码：一个按钮 + 一行可复制的原始链接。"""
    safe_user = _esc(username)
    safe_link = _esc(link)
    subject = f"【{app}】重置密码（{ttl_minutes} 分钟内有效）"

    body = f"""
      <div style="font-size:22px;font-weight:800;letter-spacing:-0.6px;color:{INK};
                  line-height:1.3;">重置登录密码</div>
      <p style="margin:12px 0 0 0;color:{MUTED};">
        你好 {safe_user}，我们收到了重置密码的请求。点下面的按钮设置一个新密码：
      </p>
      {_button(link, "设置新密码")}
      <p style="margin:8px 0 0 0;font-size:12.5px;color:{MUTED};">
        按钮打不开？把下面这条链接复制到浏览器：
      </p>
      <div style="margin-top:6px;padding:10px 12px;background:{CLOUD};
                  border:1px solid {BORDER};border-radius:10px;
                  font-family:{MONO_STACK};font-size:11.5px;color:{MUTED};
                  word-break:break-all;line-height:1.6;">{safe_link}</div>
      <p style="margin:14px 0 0 0;color:{MUTED};font-size:13px;">
        链接 <strong style="color:{INK};">{ttl_minutes} 分钟</strong>内有效，且只能使用一次。
        链接打开后请勿转发给他人。
      </p>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:20px 0 0 0;">
        <tr>
          <td style="border-left:3px solid {LIME};padding:8px 0 8px 12px;
                     font-size:12.5px;color:{MUTED};line-height:1.7;">
            如果这不是你本人的操作，忽略这封邮件即可，原密码依然可用。
          </td>
        </tr>
      </table>
    """

    footer = (
        f"本邮件由 {_esc(app)} 自动发送。"
        + (f'<br />平台入口：<a href="{_esc(site_url)}" style="color:{BLUE};'
           f'text-decoration:none;">{_esc(site_url)}</a>' if site_url else "")
    )

    text = (
        f"你好 {username}：\n\n"
        f"我们收到了重置 {app} 密码的请求，请打开下面的链接设置新密码"
        f"（{ttl_minutes} 分钟内有效，且只能用一次）：\n\n"
        f"{link}\n\n"
        "如果这不是你本人操作，忽略这封邮件即可，原密码依然可用。\n"
    )

    return RenderedMail(
        subject=subject,
        text=text,
        html=_layout(
            app=app,
            title="重置密码",
            preheader=f"重置链接 {ttl_minutes} 分钟内有效，请尽快完成。",
            body=body,
            footer_note=footer,
        ),
    )


KIND_LABELS = {
    "recharge": "账户充值",
    "plugin": "插件购买",
    "quota_package": "配额包购买",
    "trial": "试用开通",
    "agent_upgrade": "代理升级",
}

CHANNEL_LABELS = {
    "alipay": "支付宝",
    "wxpay": "微信支付",
    "qqpay": "QQ 钱包",
    "manual": "人工确认",
    "yipay": "在线支付",
}


def _kv_rows(rows: list[tuple[str, str]]) -> str:
    """标签/值两列信息表：订单号、金额、时间这类，一眼对齐。"""
    body = ""
    for label, value in rows:
        body += f"""
          <tr>
            <td style="padding:7px 0;font-size:12.5px;color:{MUTED};white-space:nowrap;
                       vertical-align:top;">{_esc(label)}</td>
            <td style="padding:7px 0;font-size:13px;color:{INK};text-align:right;
                       word-break:break-all;">{_esc(value)}</td>
          </tr>
        """
    return f"""
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:18px 0 6px 0;border-top:1px solid #EDF1F7;">
        {body}
      </table>
    """


def render_paid_email(
    *,
    app: str,
    username: str,
    kind: str,
    title: str,
    amount: float,
    order_no: str,
    balance_after: float | None,
    channel: str = "",
    paid_at: str = "",
    note: str = "",
    site_url: str = "",
) -> RenderedMail:
    """到账 / 支付成功通知。

    充值和购买共用一套版式，差别只在标题、金额说明，以及充值多一行「到账后余额」。
    """
    is_recharge = kind == "recharge"
    kind_label = KIND_LABELS.get(kind, "订单")

    if is_recharge:
        heading = "充值成功"
        preheader = f"已到账 ¥{amount:.2f}，当前余额 ¥{(balance_after or 0):.2f}。"
        subject = (
            f"【{app}】充值成功 ¥{amount:.2f}，余额 ¥{(balance_after or 0):.2f}"
        )
        intro = "你充值的金额已经到账，可以直接用余额开通插件、配额包或代理服务。"
    else:
        heading = "支付成功"
        preheader = f"「{title}」已开通，扣款 ¥{amount:.2f}。"
        subject = f"【{app}】支付成功：{title}"
        intro = f"「{title}」已经开通，以下是这笔订单的明细。"

    rows: list[tuple[str, str]] = [("订单号", order_no)]
    if is_recharge:
        rows.append(("充值金额", f"¥ {amount:.2f}"))
        rows.append(("到账后余额", f"¥ {(balance_after or 0):.2f}"))
    else:
        rows.append(("商品", title))
        rows.append(("支付金额", f"¥ {amount:.2f}"))
        if balance_after is not None:
            rows.append(("当前余额", f"¥ {balance_after:.2f}"))
    if channel:
        rows.append(("支付方式", CHANNEL_LABELS.get(channel, channel)))
    if paid_at:
        rows.append(("完成时间", paid_at))
    if note:
        rows.append(("交付结果", note))

    body = f"""
      <div style="font-size:22px;font-weight:800;letter-spacing:-0.6px;color:{INK};
                  line-height:1.3;">{_esc(heading)}</div>
      <p style="margin:12px 0 0 0;color:{MUTED};">你好 {_esc(username)}，{_esc(intro)}</p>

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:20px 0 4px 0;">
        <tr>
          <td align="center" style="background:{CLOUD};border:1px solid {BORDER};
                     border-radius:14px;padding:18px 10px;">
            <div style="font-family:{FONT_STACK};font-size:12px;color:{MUTED};
                        letter-spacing:2px;">{_esc(kind_label)}</div>
            <div style="font-family:{FONT_STACK};font-size:34px;font-weight:800;
                        color:{BLUE};line-height:1.25;margin-top:4px;">
              ¥ {amount:.2f}
            </div>
          </td>
        </tr>
      </table>

      {_kv_rows(rows)}
      {_button(f"{site_url}/wallet" if site_url else "", "查看钱包") if site_url else ""}

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:18px 0 0 0;">
        <tr>
          <td style="border-left:3px solid {LIME};padding:8px 0 8px 12px;
                     font-size:12.5px;color:{MUTED};line-height:1.7;">
            这是系统自动发出的交易通知，无需回复。如对订单有疑问，请带上订单号联系客服。
          </td>
        </tr>
      </table>
    """

    footer = (
        f"本邮件由 {_esc(app)} 自动发送。"
        + (f'<br />平台入口：<a href="{_esc(site_url)}" style="color:{BLUE};'
           f'text-decoration:none;">{_esc(site_url)}</a>' if site_url else "")
    )

    text_lines = [
        heading,
        "",
        f"你好 {username}，{intro}",
        "",
        f"订单号：{order_no}",
    ]
    if is_recharge:
        text_lines += [f"充值金额：¥{amount:.2f}", f"到账后余额：¥{(balance_after or 0):.2f}"]
    else:
        text_lines += [f"商品：{title}", f"支付金额：¥{amount:.2f}"]
        if balance_after is not None:
            text_lines.append(f"当前余额：¥{balance_after:.2f}")
    if channel:
        text_lines.append(f"支付方式：{CHANNEL_LABELS.get(channel, channel)}")
    if paid_at:
        text_lines.append(f"完成时间：{paid_at}")
    if note:
        text_lines.append(f"交付结果：{note}")
    text_lines += ["", f"—— {app}", ""]

    return RenderedMail(
        subject=subject,
        text="\n".join(text_lines),
        html=_layout(
            app=app,
            title=heading,
            preheader=preheader,
            body=body,
            footer_note=footer,
            tag="交易通知",
        ),
    )


def render_quota_email(
    *,
    app: str,
    username: str,
    bot_name: str,
    used: int,
    quota: int,
    level: str = "warn",
    site_url: str = "",
) -> RenderedMail:
    """消息配额预警 / 用尽通知。

    ``level``：``warn``（快用完）/ ``exhausted``（已用尽，事件开始不处理）。
    """
    percent = int(round(used / quota * 100)) if quota else 0
    exhausted = level == "exhausted"
    heading = "消息配额已用尽" if exhausted else "消息配额快用完了"

    if exhausted:
        subject = f"【{app}】{bot_name} 消息配额已用尽（{used}/{quota}）"
        preheader = f"{bot_name} 配额已满，新消息将不再处理。"
        intro = (
            f"机器人「{bot_name}」的消息配额已经用完，"
            "之后收到的消息只会记录下来、不再触发回复和插件。"
            "充值余额或购买配额包后立即恢复。"
        )
    else:
        subject = f"【{app}】{bot_name} 配额已用 {percent}%（{used}/{quota}）"
        preheader = f"{bot_name} 配额剩余 {max(0, quota - used)} 条，建议提前补充。"
        intro = (
            f"机器人「{bot_name}」的消息配额已经用到 {percent}%，"
            f"还剩 {max(0, quota - used)} 条。用完之后新消息将不再处理。"
        )

    body = f"""
      <div style="font-size:22px;font-weight:800;letter-spacing:-0.6px;color:{INK};
                  line-height:1.3;">{_esc(heading)}</div>
      <p style="margin:12px 0 0 0;color:{MUTED};">你好 {_esc(username)}，{_esc(intro)}</p>

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:20px 0 4px 0;">
        <tr>
          <td align="center" style="background:{CLOUD};border:1px solid {BORDER};
                     border-radius:14px;padding:18px 10px;">
            <div style="font-family:{FONT_STACK};font-size:12px;color:{MUTED};
                        letter-spacing:2px;">配额使用</div>
            <div style="font-family:{FONT_STACK};font-size:30px;font-weight:800;
                        color:{'#e11d48' if exhausted else BLUE};line-height:1.3;
                        margin-top:4px;">{used} / {quota}</div>
            <div style="font-family:{FONT_STACK};font-size:11.5px;color:{MUTED};
                        margin-top:4px;">已用 {percent}%</div>
          </td>
        </tr>
      </table>

      {_kv_rows([("机器人", bot_name), ("已用 / 总量", f"{used} / {quota}")])}
      {_button(f"{site_url}/billing" if site_url else "", "去充值 / 买配额包") if site_url else ""}

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:18px 0 0 0;">
        <tr>
          <td style="border-left:3px solid {LIME};padding:8px 0 8px 12px;
                     font-size:12.5px;color:{MUTED};line-height:1.7;">
            不想要这类提醒？把机器人的配额调大、或在后台关掉配额限制即可。
          </td>
        </tr>
      </table>
    """

    footer = (
        f"本邮件由 {_esc(app)} 自动发送。"
        + (f'<br />平台入口：<a href="{_esc(site_url)}" style="color:{BLUE};'
           f'text-decoration:none;">{_esc(site_url)}</a>' if site_url else "")
    )

    text = (
        f"{heading}\n\n"
        f"你好 {username}：\n\n{intro}\n\n"
        f"机器人：{bot_name}\n"
        f"配额：{used} / {quota}（{percent}%）\n\n"
        f"—— {app}\n"
    )

    return RenderedMail(
        subject=subject,
        text=text,
        html=_layout(
            app=app,
            title=heading,
            preheader=preheader,
            body=body,
            footer_note=footer,
            tag="配额提醒",
        ),
    )


def render_plan_quota_email(
    *,
    app: str,
    username: str,
    plan_name: str,
    sent: int,
    allowance: int,
    level: str = "warn",
    site_url: str = "",
) -> RenderedMail:
    """套餐月度发送额度提醒：``warn`` 将尽 / ``exhausted`` 用尽。"""
    percent = int(round(sent / allowance * 100)) if allowance else 0
    exhausted = level == "exhausted"
    heading = "本月发送额度已用完" if exhausted else "本月发送额度快用完了"

    if exhausted:
        subject = f"【{app}】{plan_name}本月额度已用完（{sent}/{allowance}）"
        preheader = "额度已满，机器人将不再发送消息，升级或续费后恢复。"
        intro = (
            f"你当前的「{plan_name}」本月发送额度已经用完，"
            "机器人收到消息仍会记录，但不会回复，也不会触发插件与 API 规则。"
            "升级套餐或续费后立刻恢复。"
        )
    else:
        subject = f"【{app}】{plan_name}额度已用 {percent}%（{sent}/{allowance}）"
        preheader = f"还剩 {max(0, allowance - sent)} 条，用完后将停止发送。"
        intro = (
            f"你当前的「{plan_name}」本月已发送 {sent} 条，占额度的 {percent}%，"
            f"还剩 {max(0, allowance - sent)} 条。用完之后机器人会停止发送。"
        )

    body = f"""
      <div style="font-size:22px;font-weight:800;letter-spacing:-0.6px;color:{INK};
                  line-height:1.3;">{_esc(heading)}</div>
      <p style="margin:12px 0 0 0;color:{MUTED};">你好 {_esc(username)}，{_esc(intro)}</p>

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:20px 0 4px 0;">
        <tr>
          <td align="center" style="background:{CLOUD};border:1px solid {BORDER};
                     border-radius:14px;padding:18px 10px;">
            <div style="font-family:{FONT_STACK};font-size:12px;color:{MUTED};
                        letter-spacing:2px;">本月发送</div>
            <div style="font-family:{FONT_STACK};font-size:30px;font-weight:800;
                        color:{'#e11d48' if exhausted else BLUE};line-height:1.3;
                        margin-top:4px;">{sent} / {allowance}</div>
            <div style="font-family:{FONT_STACK};font-size:11.5px;color:{MUTED};
                        margin-top:4px;">已用 {percent}%</div>
          </td>
        </tr>
      </table>

      {_kv_rows([("当前套餐", plan_name), ("本月已发 / 额度", f"{sent} / {allowance}")])}
      {_button(f"{site_url}/billing/plans" if site_url else "", "升级 / 续费") if site_url else ""}

      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="margin:18px 0 0 0;">
        <tr>
          <td style="border-left:3px solid {LIME};padding:8px 0 8px 12px;
                     font-size:12.5px;color:{MUTED};line-height:1.7;">
            只统计「机器人发出的消息」；收到的消息不计费。额度每月 1 日（UTC）自动重置。
          </td>
        </tr>
      </table>
    """

    footer = (
        f"本邮件由 {_esc(app)} 自动发送。"
        + (f'<br />平台入口：<a href="{_esc(site_url)}" style="color:{BLUE};'
           f'text-decoration:none;">{_esc(site_url)}</a>' if site_url else "")
    )

    text = (
        f"{heading}\n\n"
        f"你好 {username}：\n\n{intro}\n\n"
        f"当前套餐：{plan_name}\n"
        f"本月发送：{sent} / {allowance}（{percent}%）\n\n"
        f"—— {app}\n"
    )

    return RenderedMail(
        subject=subject,
        text=text,
        html=_layout(
            app=app,
            title=heading,
            preheader=preheader,
            body=body,
            footer_note=footer,
            tag="套餐提醒",
        ),
    )

