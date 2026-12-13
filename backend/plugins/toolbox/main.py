"""实用工具箱 —— 零配置，装上就能用。

命令一览（全部同步执行，不依赖外部 key）：
    /ip 8.8.8.8      IP 归属地（ip-api.com，免费额度够群聊用）
    /时间 东京        各时区当前时间
    /roll 2d6         掷骰子（默认 1d6）
    /choose 火锅 烤肉  帮你选一个
    /base64 文本      编码；`/unbase64 文本` 解码
    /md5 文本         摘要；`/sha256 文本` 也行
    /uuid 3           生成几个 UUID
    /密码 20           生成随机密码
    /ping             存活检查

设计取舍：
- 只用标准库，插件进程随平台 python 跑，不装依赖；
- 除 `/ip` 外全部本地计算，断网也能用；
- 外部请求一律不吃系统代理（服务器上常挂 VPN，走代理会让报错变得莫名其妙）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from ypt_plugin import Plugin, button, keyboard, markdown, text

def _version(default: str = "1.0.1") -> str:
    """版本号只维护在 manifest.json 里，自检显示才和市场上一致。"""
    try:
        base = os.environ.get("YPT_PLUGIN_DIR") or os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "manifest.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("version") or default)
    except Exception:  # noqa: BLE001
        return default


app = Plugin(name="实用工具箱", version=_version())

#: 常用时区（固定偏移，夏令时差异最多 1 小时，群聊够用）
TIMEZONES: dict[str, int] = {
    "北京": 8, "上海": 8, "香港": 8, "台北": 8, "新加坡": 8, "广州": 8, "深圳": 8,
    "东京": 9, "首尔": 9, "悉尼": 10,
    "曼谷": 7, "迪拜": 4, "莫斯科": 3,
    "巴黎": 1, "柏林": 1, "伦敦": 0, "雷克雅未克": 0,
    "纽约": -5, "华盛顿": -5, "多伦多": -5,
    "洛杉矶": -8, "旧金山": -8, "西雅图": -8,
    "圣保罗": -3,
}

MAX_INPUT = 200
#: IP/域名查询里不接受这些字符（空格、引号、分号、尖括号）
IP_BAD_CHARS = set('"\' ;<>')


def _opener():
    """不吃系统代理：这台机器上常挂着 VPN，走代理会把错误变得没法排查。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_json(url: str, timeout: float = 6.0):
    req = urllib.request.Request(url, headers={"User-Agent": "ypt-toolbox/1.0"})
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _split(msg) -> tuple[str, str]:
    body = (msg.text or "").strip()
    if not body:
        return "", ""
    parts = body.split(None, 1)
    return parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")


# ---------------------------------------------------------------- 各命令


def do_ip(arg: str) -> dict:
    query = (arg or "").strip()
    if not query:
        return text("用法：/ip 8.8.8.8\n也可以 /ip 域名（会先解析）")
    if len(query) > 64 or any(ch in IP_BAD_CHARS for ch in query):
        return text("地址不太对，给个 IP 或域名就行")

    # 域名先解析成本地 IP，ip-api 对域名也支持，但解析失败时要能说清楚
    try:
        data = _get_json(
            f"http://ip-api.com/json/{urllib.parse.quote(query)}"
            "?lang=zh-CN&fields=status,message,country,regionName,city,isp,query,timezone"
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return text(f"查询失败：{type(exc).__name__}（ip-api 偶尔限速，稍后再试）\n{exc}")
    except json.JSONDecodeError:
        return text("查询失败：接口返回的不是 JSON，可能被限速了，稍后再试")

    if data.get("status") != "success":
        return text(f"没查到：{data.get('message') or '地址无效'}")

    lines = [
        f"{data.get('query')}",
        f"· 国家/地区：{data.get('country') or '-'}",
        f"· 省/州：{data.get('regionName') or '-'}",
        f"· 城市：{data.get('city') or '-'}",
        f"· 运营商：{data.get('isp') or '-'}",
        f"· 时区：{data.get('timezone') or '-'}",
    ]
    return text("\n".join(lines))


def do_time(arg: str) -> dict:
    city = (arg or "北京").strip()
    offset = TIMEZONES.get(city)
    if offset is None:
        known = "、".join(list(TIMEZONES)[:12])
        return text(f"没有「{city}」的时区。常用：{known}…\n（也可以 /时间 全部 看清单）")
    now = time.time()
    utc = time.gmtime(now)
    local = time.gmtime(now + offset * 3600)
    fmt = "%Y-%m-%d %H:%M:%S"
    return text(
        f"{city}（UTC{offset:+d}）\n"
        f"· 当地时间：{time.strftime(fmt, local)}\n"
        f"· UTC：{time.strftime(fmt, utc)}"
    )


def do_time_all() -> dict:
    now = time.time()
    rows = []
    for city, offset in TIMEZONES.items():
        rows.append(f"{city} UTC{offset:+d}  {time.strftime('%H:%M', time.gmtime(now + offset * 3600))}")
    return text("各时区当前时间（不含夏令时）：\n" + "\n".join(rows))


def do_roll(arg: str) -> dict:
    spec = (arg or "1d6").strip().lower().replace(" ", "")
    count, sides = 1, 6
    if "d" in spec:
        left, _, right = spec.partition("d")
        try:
            count = int(left or 1)
            sides = int(right or 6)
        except ValueError:
            return text("用法：/roll 2d6（2 个 6 面骰）")
    else:
        try:
            sides = int(spec)
        except ValueError:
            return text("用法：/roll 2d6")

    if not (1 <= count <= 10) or not (2 <= sides <= 1000):
        return text("范围：1~10 个骰子，每颗 2~1000 面")
    rolls = [random.randint(1, sides) for _ in range(count)]
    if count == 1:
        return text(f"🎲 {rolls[0]}（1d{sides}）")
    return text(f"🎲 {' + '.join(map(str, rolls))} = {sum(rolls)}（{count}d{sides}）")


def do_choose(arg: str) -> dict:
    options = [x for x in (arg or "").replace("，", " ").replace(",", " ").split() if x]
    if len(options) < 2:
        return text("给我至少两个选项，用空格分开：/choose 火锅 烤肉 麻辣烫")
    if len(options) > 20:
        options = options[:20]
    picked = random.choice(options)
    return text(f"选「{picked}」吧（{len(options)} 选 1）")


def do_base64(arg: str, decode: bool = False) -> dict:
    value = (arg or "").strip()
    if not value:
        return text("用法：/base64 文本 或 /unbase64 aGVsbG8=")
    if len(value) > MAX_INPUT:
        return text(f"最多 {MAX_INPUT} 个字符")
    if decode:
        # b64decode(validate=False) 会把 "!!!" 静默解成乱码，先自己把字符集卡一遍
        if not re.fullmatch(r"[A-Za-z0-9+/=_-]+", value):
            return text("解不出来：这不是合法的 base64")
        try:
            raw = base64.b64decode(value + "=" * (-len(value) % 4), validate=False)
            return text(raw.decode("utf-8"))
        except UnicodeDecodeError:
            return text("解出来了但不是文本（可能是二进制数据）")
        except Exception:  # noqa: BLE001
            return text("解不出来：这不是合法的 base64")
    return text(base64.b64encode(value.encode("utf-8")).decode())


def do_hash(arg: str, algo: str = "md5") -> dict:
    value = (arg or "").strip()
    if not value:
        return text(f"用法：/{algo} 文本")
    if len(value) > MAX_INPUT:
        return text(f"最多 {MAX_INPUT} 个字符")
    digest = hashlib.new(algo, value.encode("utf-8")).hexdigest()
    return text(f"{algo}: {digest}")


def do_uuid(arg: str) -> dict:
    try:
        count = int((arg or "1").strip() or 1)
    except ValueError:
        count = 1
    count = max(1, min(10, count))
    return text("\n".join(secrets.token_hex(16) for _ in range(count)))


def do_password(arg: str) -> dict:
    try:
        length = int((arg or "16").strip() or 16)
    except ValueError:
        length = 16
    length = max(8, min(64, length))
    alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%^&*-_"
    return text("".join(secrets.choice(alphabet) for _ in range(length)))


HELP = (
    "实用工具箱（全部零配置）：\n"
    "· /ip 8.8.8.8 —— IP 归属地 / 运营商\n"
    "· /时间 东京 —— 各时区当前时间（/时间 全部 看清单）\n"
    "· /roll 2d6 —— 掷骰子\n"
    "· /choose 火锅 烤肉 —— 帮你选一个\n"
    "· /base64 文本 / /unbase64 xxx —— 编解码\n"
    "· /md5 文本 / /sha256 文本 —— 摘要\n"
    "· /uuid 3 —— 生成 UUID\n"
    "· /密码 20 —— 生成随机密码\n"
    "· /ping —— 存活检查"
)


def dispatch(msg, ctx) -> dict | None:
    cmd, arg = _split(msg)
    if not cmd:
        return None

    if cmd in ("/ping", "ping"):
        return text("pong")

    if cmd in ("/help", "/帮助", "/工具"):
        # 只发纯文本：平台的 text 分支不带键盘，而 markdown 在多数群里没权限，
        # 带按钮反而可能整条发不出去（要按钮就把下面这行换成 markdown(...)）
        return text(HELP)

    if cmd == "/ip":
        return do_ip(arg)
    if cmd in ("/时间", "/time"):
        if arg.strip() in ("全部", "all", "列表"):
            return do_time_all()
        return do_time(arg)
    if cmd in ("/roll", "/骰子", "/dice"):
        return do_roll(arg)
    if cmd in ("/choose", "/选", "/pick"):
        return do_choose(arg)
    if cmd in ("/base64", "/b64"):
        return do_base64(arg)
    if cmd in ("/unbase64", "/unb64"):
        return do_base64(arg, decode=True)
    if cmd == "/md5":
        return do_hash(arg, "md5")
    if cmd == "/sha256":
        return do_hash(arg, "sha256")
    if cmd in ("/uuid", "/guid"):
        return do_uuid(arg)
    if cmd in ("/密码", "/password", "/pwd"):
        return do_password(arg)

    return None


# 注册顺序有讲究：SDK 的 _match() 按注册先后遍历，on_message 是无条件兜底，
# 所以 on_test 必须写在它前面，否则控制台「发测试消息」会被兜底吃掉（返回空）。
@app.on_test
def on_test(msg, ctx):
    return text(
        f"{app.name} v{app.version} 自检\n"
        f"· 命令：/ip /时间 /roll /choose /base64 /md5 /uuid /密码 /ping /帮助\n"
        f"· 外部依赖：只有 /ip 走 ip-api.com，其余全本地计算\n"
        f"· 时区表 {len(TIMEZONES)} 个城市"
    )


@app.on_message
def on_message(msg, ctx):
    return dispatch(msg, ctx)


@app.on_error
def on_error(exc, msg, ctx):
    ctx.log(f"处理器异常：{exc!r}", level="error")
    return text("这条没处理成功，换 /帮助 看看能用的命令。已记日志。")


if __name__ == "__main__":
    app.run()
