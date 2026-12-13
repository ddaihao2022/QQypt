"""翻译助手 —— 借你自己的（或任意一家）OpenAI 兼容接口做翻译。

    /翻译 你好世界              中文→英文、英文→中文自动判断
    /翻译 英文 你好世界          指定目标语言
    /翻译 日文 今天天气不错

设计上跟「AI 助手」不同：这里**不注入 system**，把「翻成什么语言、只输出译文」
写在同一条 user 消息里。翻译是个确定性任务，不需要人设，也不需要站点口径。

配置只有三个，默认指向易发云中心，填个 key 就能用；换成 OpenAI / 任意中转站也行。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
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


app = Plugin(name="翻译助手", version=_version())

DEFAULT_BASE = "https://ai.38yun.cn"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
MAX_CHARS = 2000
TIMEOUT = 18.0

#: 常见目标语言（用户写中文或英文都认）
LANGUAGES = {
    "英文": "English", "英语": "English", "en": "English",
    "中文": "Simplified Chinese", "汉语": "Simplified Chinese", "zh": "Simplified Chinese",
    "日文": "Japanese", "日语": "Japanese", "ja": "Japanese",
    "韩文": "Korean", "韩语": "Korean", "ko": "Korean",
    "法文": "French", "法语": "French", "fr": "French",
    "德文": "German", "德语": "German", "de": "German",
    "俄文": "Russian", "俄语": "Russian", "ru": "Russian",
    "西班牙语": "Spanish", "es": "Spanish",
    "葡萄牙语": "Portuguese", "pt": "Portuguese",
    "繁体": "Traditional Chinese", "繁体中文": "Traditional Chinese",
}


class Settings:
    __slots__ = ("api_base", "api_key", "model")

    def __init__(self, config):
        base = str(config.get("api_base") or DEFAULT_BASE).strip().rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        self.api_base = base
        self.api_key = str(config.get("api_key") or "").strip()
        self.model = str(config.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def detect_target(content: str) -> str:
    """没指定目标语言时：含中文就翻英文，否则翻中文。"""
    if re.search(r"[\u4e00-\u9fff]", content):
        return "English"
    return "Simplified Chinese"


def call_model(cfg: Settings, content: str, target: str) -> tuple[bool, str]:
    prompt = (
        f"把下面的内容翻译成{target}。只输出译文本身，不要解释、不要加引号、不要重复原文：\n\n"
        f"{content}"
    )
    payload = {
        "model": cfg.model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "stream": False,
    }
    req = urllib.request.Request(
        f"{cfg.api_base}/v1/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {cfg.api_key}")
    req.add_header("User-Agent", "ypt-translate/1.0")

    started = time.time()
    try:
        with _opener().open(req, timeout=TIMEOUT) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:160]
        except Exception:  # noqa: BLE001
            pass
        if exc.code in (401, 403):
            return False, "密钥被拒了（401/403）。到插件配置里检查「接口密钥」，顺便看额度。"
        if exc.code == 404:
            return False, f"模型不存在（404）：{cfg.model}。换一个模型名再试。"
        if exc.code in (429, 503):
            return False, f"上游限流或排队（{exc.code}），等十几秒再试，或换个模型。"
        return False, f"接口报错（{exc.code}）：{detail or '无内容'}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, f"连不上接口（{time.time() - started:.0f}s）：{type(exc).__name__}。检查 Base URL 出网。"

    try:
        data = json.loads(body)
        choices = data.get("choices") or []
        content_out = ((choices[0].get("message") or {}).get("content") or "").strip()
    except (json.JSONDecodeError, AttributeError, IndexError):
        return False, "接口返回的不是预期结构，换个模型试试。"
    if not content_out:
        return False, "模型没给出译文（可能被上游截断），再试一次。"
    return True, content_out


def handle(msg, ctx) -> dict | None:
    body = (msg.text or "").strip()
    if not body:
        return None

    parts = body.split(None, 1)
    cmd = parts[0].lower()
    if cmd not in ("/翻译", "/trans", "/translate", "/译"):
        return None
    rest = (parts[1].strip() if len(parts) > 1 else "")
    if not rest:
        return text(
            "用法：/翻译 你好世界\n"
            "或指定语言：/翻译 英文 你好世界、/翻译 日文 今天天气不错\n"
            f"支持：{'、'.join(list(LANGUAGES)[:10])}…"
        )

    cfg = Settings(ctx.config)
    if not cfg.api_key:
        return text(
            "还没配接口密钥，翻译功能用不了。\n"
            "去插件配置里填「接口密钥」（默认地址就是 https://ai.38yun.cn，也可以换别家）。"
        )

    # 第一个词如果是语言就当成目标语言
    first, _, remainder = rest.partition(" ")
    target = LANGUAGES.get(first.lower()) or LANGUAGES.get(first)
    if target:
        content = remainder.strip()
        if not content:
            return text("语言写对了，但没给要翻译的内容。")
    else:
        content = rest
        target = detect_target(content)

    if len(content) > MAX_CHARS:
        return text(f"一次最多翻 {MAX_CHARS} 字，你给了 {len(content)} 字。分几段来吧。")

    ctx.log(f"翻译 {len(content)} 字 → {target}")
    ok, result = call_model(cfg, content, target)
    if not ok:
        ctx.log(f"翻译失败：{result[:120]}", level="error")
        return text(result)
    return text(result)


# 注册顺序有讲究：SDK 的 _match() 按注册先后遍历，on_message 是无条件兜底，
# 所以 on_test 必须写在它前面，否则控制台「发测试消息」会被兜底吃掉（返回空）。
@app.on_test
def on_test(msg, ctx):
    cfg = Settings(ctx.config)
    return text(
        f"{app.name} v{app.version} 自检\n"
        f"· 接口：{cfg.api_base}/v1/chat/completions\n"
        f"· 模型：{cfg.model}\n"
        f"· 密钥：{'已配置' if cfg.api_key else '未配置 —— 填上才能翻译'}\n"
        f"· 用法：/翻译 你好世界、/翻译 英文 你好世界"
    )


@app.on_message
def on_message(msg, ctx):
    return handle(msg, ctx)


@app.on_error
def on_error(exc, msg, ctx):
    ctx.log(f"处理器异常：{exc!r}", level="error")
    return text("这次没翻成，稍后再试；格式是「/翻译 内容」。")


if __name__ == "__main__":
    app.run()
