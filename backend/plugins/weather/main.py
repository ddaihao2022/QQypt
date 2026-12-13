"""天气助手 —— 零配置，问一句就能查。

    /天气 北京       当前天气 + 未来 3 天
    /天气 上海 5      未来 5 天（最多 7 天）
    /天气            默认北京

数据来自 Open-Meteo（免费、无需 key）：
- 地理编码：https://geocoding-api.open-meteo.com/v1/search
- 预报：https://api.open-meteo.com/v1/forecast

为什么不吃系统代理：服务器上常挂 VPN，走代理会让「连不上」这类报错变得没法排查。
库里按城市缓存 10 分钟，一个群连着问同一个城市不会把上游打爆。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from ypt_plugin import Plugin, text

def _version(default: str = "1.0.1") -> str:
    """版本号只维护在 manifest.json 里，自检显示才和市场上一致。"""
    try:
        base = os.environ.get("YPT_PLUGIN_DIR") or os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "manifest.json"), encoding="utf-8") as fh:
            return str(json.load(fh).get("version") or default)
    except Exception:  # noqa: BLE001
        return default


app = Plugin(name="天气助手", version=_version())

DEFAULT_CITY = "北京"
CACHE_TTL = 600  # 秒
MAX_DAYS = 7

_CACHE: dict[str, tuple[float, str]] = {}

#: WMO 天气码 → 中文
WEATHER_CODES = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "米雪",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "小阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴伴冰雹",
}


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_json(url: str, timeout: float = 8.0):
    req = urllib.request.Request(url, headers={"User-Agent": "ypt-weather/1.0"})
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def geocode(city: str):
    """城市名 → (名称, 纬度, 经度, 国家)。拿不到返回 None。"""
    query = urllib.parse.urlencode({"name": city, "count": 1, "language": "zh", "format": "json"})
    data = _get_json(f"https://geocoding-api.open-meteo.com/v1/search?{query}")
    results = data.get("results") or []
    if not results:
        return None
    hit = results[0]
    name = hit.get("name") or city
    admin = hit.get("admin1") or ""
    country = hit.get("country") or ""
    label = "·".join(x for x in (name, admin, country) if x)
    return label, float(hit["latitude"]), float(hit["longitude"])


def forecast(lat: float, lon: float, days: int) -> dict:
    query = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": days,
        }
    )
    return _get_json(f"https://api.open-meteo.com/v1/forecast?{query}")


def build_report(city: str, days: int) -> str:
    cached = _CACHE.get(city)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]

    place = geocode(city)
    if place is None:
        return f"没找到「{city}」这个城市，换个说法试试（例如「北京」「Shanghai」）"
    label, lat, lon = place

    data = forecast(lat, lon, days)
    current = data.get("current") or {}
    daily = data.get("daily") or {}

    code = current.get("weather_code")
    lines = [
        f"{label}",
        f"现在 {current.get('temperature_2m')}°C（体感 {current.get('apparent_temperature')}°C）"
        f" {WEATHER_CODES.get(code, f'天气码 {code}')}",
        f"湿度 {current.get('relative_humidity_2m')}% · 风速 {current.get('wind_speed_10m')} km/h",
        "",
        "未来几天：",
    ]

    dates = daily.get("time") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    codes = daily.get("weather_code") or []
    rains = daily.get("precipitation_probability_max") or []
    for i, day in enumerate(dates):
        rain = f" 降水 {rains[i]}%" if i < len(rains) and rains[i] is not None else ""
        lines.append(
            f"· {day}  {lows[i]}~{highs[i]}°C  "
            f"{WEATHER_CODES.get(codes[i] if i < len(codes) else None, '-')}{rain}"
        )
    lines.append("")
    lines.append("数据：Open-Meteo（免费公开接口）")
    report = "\n".join(lines)
    _CACHE[city] = (time.time(), report)
    return report


def handle(msg, ctx) -> dict | None:
    body = (msg.text or "").strip()
    if not body:
        return None

    parts = body.split()
    cmd = parts[0].lower()
    if cmd not in ("/天气", "/weather", "/气温"):
        # 关键词触发（正文里带「天气」）也认，但要避开「天气预报员」这类词
        if "天气" not in body or len(body) > 40:
            return None
        rest = body.replace("天气", " ", 1).strip()
        parts = ["/天气"] + (rest.split() if rest else [])
        cmd = "/天气"

    args = parts[1:]
    days = 3
    city_parts = []
    for token in args:
        if token.isdigit():
            days = max(1, min(MAX_DAYS, int(token)))
        else:
            city_parts.append(token)
    city = " ".join(city_parts).strip() or DEFAULT_CITY

    if len(city) > 30:
        return text("城市名太长了，给个名字就行")

    try:
        return text(build_report(city, days))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        ctx.log(f"天气接口失败：{exc!r}", level="error")
        return text(
            "天气接口连不上（Open-Meteo 偶尔会慢）。\n"
            "稍等十几秒再试，或者换个城市；连续失败说明这台机器出网有问题。"
        )
    except (KeyError, ValueError) as exc:
        ctx.log(f"天气数据解析失败：{exc!r}", level="error")
        return text("天气接口返回了预期外的数据，稍后再试。")


# 注册顺序有讲究：SDK 的 _match() 按注册先后遍历，on_message 是无条件兜底，
# 所以 on_test 必须写在它前面，否则控制台「发测试消息」会被兜底吃掉（返回空）。
@app.on_test
def on_test(msg, ctx):
    return text(
        f"{app.name} v{app.version} 自检\n"
        f"· 用法：/天气 北京、/天气 上海 5\n"
        f"· 数据源：Open-Meteo（无需 key）\n"
        f"· 缓存 {CACHE_TTL // 60} 分钟，现有 {len(_CACHE)} 个城市"
    )


@app.on_message
def on_message(msg, ctx):
    return handle(msg, ctx)


@app.on_error
def on_error(exc, msg, ctx):
    ctx.log(f"处理器异常：{exc!r}", level="error")
    return text("这次没查到，稍后再试；格式是「/天气 城市」。")


if __name__ == "__main__":
    app.run()
