"""示例插件：天气查询。

可以直接上传这个目录（或者改完再传）。演示四件事：

1. 命令 + 关键词两种触发方式；
2. 读用户在平台填的配置（``ctx.config``）；
3. 返回 markdown + 按钮；
4. 处理器抛异常时用 ``@app.on_error`` 兜底，并把原因写进插件控制台。

真实场景把 ``fetch_weather()`` 换成你自己的接口即可。
"""
from __future__ import annotations

import random

from ypt_plugin import Plugin, keyboard, button, log, markdown, text

app = Plugin(name="天气查询", version="1.0.0")

CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "西安"]
CONDITIONS = ["晴", "多云", "小雨", "阴", "阵雨"]


def fetch_weather(city: str) -> dict:
    """这里换成真实接口；示例用稳定伪随机，同一个城市结果一致。"""
    seed = sum(ord(ch) for ch in city)
    rnd = random.Random(seed)
    return {
        "city": city,
        "condition": rnd.choice(CONDITIONS),
        "temp": rnd.randint(8, 32),
        "humidity": rnd.randint(35, 90),
        "tip": rnd.choice(["适合出门", "记得带伞", "注意防晒", "早晚偏凉"]),
    }


def render(city: str, unit: str) -> str:
    w = fetch_weather(city)
    temp = w["temp"] if unit == "c" else round(w["temp"] * 9 / 5 + 32)
    symbol = "℃" if unit == "c" else "℉"
    return (
        f"### {w['city']} · {w['condition']}\n"
        f"- 温度：**{temp}{symbol}**\n"
        f"- 湿度：{w['humidity']}%\n"
        f"- 建议：{w['tip']}"
    )


@app.on_command("/weather", "/w")
def weather_command(msg, ctx):
    """``/weather 上海`` 或 ``/w``"""
    parts = (msg.content or "").split()
    city = parts[1] if len(parts) > 1 else ctx.config.get("default_city", "北京")
    unit = str(ctx.config.get("unit", "c")).lower()
    ctx.log(f"查询天气：{city}（unit={unit}）")
    return markdown(
        render(city, unit),
        keyboard([button("再看一个", data="/weather 上海", action_type=2)]),
    )


@app.on_keyword("天气")
def weather_keyword(msg, ctx):
    city = ctx.config.get("default_city", "北京")
    return text(f"{msg.author or '你'}想知道天气啊？试试 /weather {city}")


@app.on_command("/cities")
def cities(msg, ctx):
    return markdown("支持的示例城市：\n" + "\n".join(f"- {c}" for c in CITIES))


@app.on_error
def on_error(exc, msg, ctx):
    log(f"处理器异常：{exc}", level="error")
    return text("天气查询出了点问题，稍后再试～")


if __name__ == "__main__":
    app.run()
