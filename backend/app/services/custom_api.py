"""自定义 API 规则引擎：匹配 → 拼请求 → 发 HTTP → 渲染回复。

几个关键决定，写在这里免得后人踩：

1. **占位符是「白名单替换」**：只替换已知的 token，其余 `{...}` 原样保留——
   用户在文案里打 `{笑}` 这种不该被吃掉。
2. **响应里的 `{json#a.b[0].c}`** 走「先 JSON 解析、再按路径取」；取不到就返回空串，
   不抛异常。解析失败时才降级到 `{全部文本}`。
3. **列表结果**：同一个模板里出现 `{json#fruits}` 且它解析成数组时，模板会**按元素各渲染一条**，
   配合 `【序号】` 给出 1..N。这样「多结果分隔符」才有意义——它只在把数组塞进单条消息时用来拼接。
4. **判错**只看两个事实：HTTP 状态码 ≥ 400，或者响应根本没法解析成 JSON 而模板又要求 json。
   不做「用户自定义条件树」——截图里的开关就到此为止，多做一层只会让排障更难。
5. **不做重试**：用户配的是他自己的接口，重试只会放大对方的压力；失败原因会写进 `last_error`。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.models.api_rule import CustomApiRule
from app.models.bot import Bot
from app.models.event import EventSource
from app.services.qq_api import QQApiError, QQBotApi

logger = logging.getLogger(__name__)

_METHODS = {"GET", "POST"}
_HTTP_TIMEOUT_MAX = 60
_HTTP_TIMEOUT_MIN = 1
_RAW_EXCERPT = 2000


# ---------------------------------------------------------------- 数据结构


@dataclass(slots=True)
class RunResult:
    matched: bool = False
    reason: str = ""
    method: str = "GET"
    url: str = ""
    headers: dict = field(default_factory=dict)
    body: str | None = None
    status: int | None = None
    elapsed_ms: int = 0
    raw_excerpt: str = ""
    replies: list[str] = field(default_factory=list)
    error: str | None = None
    #: 前导/后续消息（用同一批变量渲染好）
    before: str | None = None
    after: str | None = None
    variables: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "ok": self.matched and self.error is None,
            "matched": self.matched,
            "reason": self.reason,
            "request": {
                "method": self.method,
                "url": self.url,
                "headers": self.headers,
                "body": self.body,
            },
            "status": self.status,
            "elapsed_ms": self.elapsed_ms,
            "raw_excerpt": self.raw_excerpt,
            "replies": self.replies,
            "before": self.before,
            "after": self.after,
            "error": self.error,
        }


# ---------------------------------------------------------------- 配置解析


def parse_triggers(rule) -> dict:
    try:
        data = json.loads(rule.triggers or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}

    kinds = data.get("kinds") or ["command"]
    if isinstance(kinds, str):
        kinds = [kinds]

    commands = []
    for item in data.get("commands") or []:
        if isinstance(item, str):
            commands.append({"keyword": item, "match_type": "exact"})
            continue
        if not isinstance(item, dict):
            continue
        keyword = (item.get("keyword") or "").strip()
        if not keyword:
            continue
        mode = item.get("match_type") or "exact"
        if mode not in ("exact", "fuzzy", "button"):
            mode = "exact"
        commands.append({"keyword": keyword, "match_type": mode})

    return {
        "kinds": [k for k in kinds if k in ("command", "event", "schedule")],
        "commands": commands,
        "event_types": [str(t) for t in (data.get("event_types") or [])],
        "cron": (data.get("cron") or None),
    }


def parse_headers(rule) -> dict:
    try:
        data = json.loads(rule.headers_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------- 指令匹配


def match_command(rule, text: str, button_data: str | None = None) -> dict | None:
    """返回 {"keyword", "match_type", "args": [...], "user_input": str} 或 None。"""
    triggers = parse_triggers(rule)
    if "command" not in triggers["kinds"]:
        return None

    sep = (rule.arg_separator or "#").strip() or "#"

    for cmd in triggers["commands"]:
        keyword, mode = cmd["keyword"], cmd["match_type"]

        if mode == "button":
            # 按钮回传值精确相等（QQ 的 button action.data 就是我们在键盘里写的那串）
            if button_data and button_data.strip() == keyword:
                return {"keyword": keyword, "match_type": mode, "args": [], "user_input": ""}
            continue

        if mode == "fuzzy":
            if keyword in text:
                return {
                    "keyword": keyword,
                    "match_type": mode,
                    "args": [],
                    "user_input": text,
                }
            continue

        # exact：整句等于关键词，或「关键词 + 分隔符 + 参数」
        if text == keyword:
            return {"keyword": keyword, "match_type": mode, "args": [], "user_input": ""}
        prefix = keyword + sep
        if text.startswith(prefix):
            rest = text[len(prefix):]
            args = [a for a in rest.split(sep)] if rest else []
            return {
                "keyword": keyword,
                "match_type": mode,
                "args": args,
                "user_input": rest,
            }

    return None


# ---------------------------------------------------------------- 变量与模板


def build_vars(bot: Bot, msg, cmd: dict, target: str | None) -> dict[str, str]:
    args = cmd.get("args") or []
    digits = next((a for a in args if a.strip().isdigit()), "")
    return {
        "{用户输入}": cmd.get("user_input") or msg.content or "",
        "{数字参数}": digits,
        "{参数1}": args[0] if len(args) > 0 else "",
        "{参数2}": args[1] if len(args) > 1 else "",
        "{用户ID}": getattr(msg, "user_openid", None) or "",
        "{群ID}": getattr(msg, "group_openid", None) or target or "",
        "{机器人QQ}": bot.bot_appid or "",
        "{当前时间}": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "{当前时间戳}": str(int(time.time())),
    }


def substitute(template: str | None, variables: dict[str, str]) -> str:
    """只替换白名单 token，其它 `{...}` 原样保留。"""
    if not template:
        return ""
    out = template
    for key, value in variables.items():
        if key in out:
            out = out.replace(key, value)
    return out


def json_path(data: Any, path: str) -> Any:
    """极简路径取值：a.b[0].c，取不到返回 None。"""
    current = data
    for raw_part in (path or "").split("."):
        part = raw_part.strip()
        if not part:
            continue
        name, _, indices = part.partition("[")
        if name:
            if not isinstance(current, dict):
                return None
            current = current.get(name)
        for idx in _indexes(indices):
            if isinstance(current, list):
                if idx < 0 or idx >= len(current):
                    return None
                current = current[idx]
            elif isinstance(current, dict) and str(idx) in current:
                current = current[str(idx)]
            else:
                return None
    return current


def _indexes(chunk: str):
    import re as _re

    return [int(m) for m in _re.findall(r"\[(-?\d+)\]", "[" + chunk)]


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)



def render_replies(
    template: str,
    variables: dict[str, str],
    data: Any,
    raw_text: str,
    result_separator: str,
) -> list[str]:
    """把回复模板渲染成 1..N 条待发消息。"""
    import re as _re

    tmpl = substitute(template or "", variables)
    if not tmpl.strip():
        return []

    tokens = _re.findall(r"\{json#([^}]+)\}", tmpl)

    # 找第一个「解析成数组」的 token，用它做逐条渲染
    list_token, list_values = None, None
    for token in tokens:
        value = json_path(data, token.strip())
        if isinstance(value, list):
            list_token, list_values = token, value
            break

    if list_token and list_values:
        out: list[str] = []
        for i, item in enumerate(list_values, start=1):
            one = tmpl
            for token in tokens:
                if token == list_token:
                    one = one.replace(f"{{json#{token}}}", _stringify(item))
                else:
                    one = one.replace(
                        f"{{json#{token}}}", _stringify(json_path(data, token.strip()))
                    )
            one = one.replace("【序号】", str(i)).replace("{全部文本}", raw_text or "")
            one = one.strip()
            if one:
                out.append(one)
        return out

    rendered = tmpl
    for token in tokens:
        rendered = rendered.replace(
            f"{{json#{token}}}", _stringify(json_path(data, token.strip()))
        )
    rendered = rendered.replace("{全部文本}", raw_text or "")
    rendered = rendered.replace("【序号】", "1")
    rendered = rendered.strip()
    return [rendered] if rendered else []


# ---------------------------------------------------------------- 单次执行


def _excerpt(text: str) -> str:
    text = text or ""
    return text if len(text) <= _RAW_EXCERPT else text[:_RAW_EXCERPT] + "…"


def looks_like_error(rule, status: int | None, data: Any, raw: str) -> str | None:
    """判错：状态码 >= 400，或响应不是合法 JSON（而模板又需要 json）。"""
    if status is None:
        return "请求没有拿到响应"
    if status >= 400:
        return f"接口返回 HTTP {status}"
    if rule.error_enabled:
        needs_json = "{json#" in (rule.reply_template or "")
        if needs_json and data is None and raw.strip():
            return "响应不是合法 JSON"
    return None


async def run_rule(
    rule,
    bot: Bot,
    msg,
    *,
    dry_run: bool = False,
    text: str | None = None,
    button_data: str | None = None,
) -> RunResult:
    """执行一条规则。``dry_run=True`` 表示只试跑（不往 QQ 发消息）。"""
    result = RunResult()

    body_text = text if text is not None else (msg.content or "")
    cmd = match_command(rule, body_text, button_data=button_data)
    if cmd is None:
        # 事件触发 / 定时触发不走指令匹配，由调用方直接调用并传 text=""
        triggers = parse_triggers(rule)
        if "command" in triggers["kinds"] and "event" not in triggers["kinds"]:
            result.reason = "指令不匹配"
            return result
        cmd = {"keyword": "", "match_type": "event", "args": [], "user_input": ""}

    result.matched = True
    target = (
        getattr(msg, "group_openid", None)
        or getattr(msg, "user_openid", None)
        or getattr(msg, "channel_id", None)
    )
    variables = build_vars(bot, msg, cmd, target)

    method = (rule.http_method or "GET").upper()
    if method not in _METHODS:
        method = "GET"
    url = substitute(rule.url_template or "", variables).strip()
    headers = {
        str(k): substitute(str(v), variables) for k, v in parse_headers(rule).items()
    }
    body_template = (rule.body_template or "").strip()
    body = substitute(body_template, variables) if body_template else None

    result.method, result.url, result.headers, result.body = method, url, headers, body
    if not url:
        result.error = "规则没有配置请求 URL"
        result.reason = "URL 为空"
        return result

    timeout = min(max(int(rule.timeout_seconds or 10), _HTTP_TIMEOUT_MIN), _HTTP_TIMEOUT_MAX)
    started = time.perf_counter()

    data: Any = None
    raw = ""
    status: int | None = None
    try:
        async with httpx.AsyncClient(
            timeout=timeout, trust_env=settings.HTTP_TRUST_ENV
        ) as client:
            if method == "GET":
                resp = await client.get(url, headers=headers)
            else:
                post_headers = {"Content-Type": "application/json", **headers}
                resp = await client.post(url, headers=post_headers, content=body or "")
            status = resp.status_code
            raw = resp.text or ""
            try:
                data = resp.json()
            except ValueError:
                data = None
    except httpx.TimeoutException:
        result.error = f"请求超时（{timeout}s）"
        result.reason = "超时"
    except httpx.HTTPError as exc:
        result.error = f"请求失败：{exc}"
        result.reason = "请求失败"
    except Exception as exc:  # noqa: BLE001
        logger.warning("自定义 API 规则 %s 请求异常：%s", rule.id, exc)
        result.error = f"请求异常：{exc}"
        result.reason = "请求异常"

    result.status = status
    result.elapsed_ms = int((time.perf_counter() - started) * 1000)
    result.raw_excerpt = _excerpt(raw)
    result.variables = variables

    if result.error is None:
        result.error = looks_like_error(rule, status, data, raw)

    if result.error:
        # 判错时用失败回复；没配就什么都不发，让 last_error 说明原因
        if rule.error_enabled and (rule.error_reply or "").strip():
            result.replies = render_replies(
                rule.error_reply, variables, data, raw, rule.result_separator or "\n"
            )
        return result

    result.replies = render_replies(
        rule.reply_template or "",
        variables,
        data,
        raw,
        rule.result_separator or "\n",
    )
    if not result.replies:
        result.reason = "模板渲染为空"

    # 前导/后续消息：与主回复同一批变量，且只在真的匹配成功时才发
    sep = rule.result_separator or "\n"
    if rule.before_enabled and (rule.before_template or "").strip():
        rendered = render_replies(rule.before_template, variables, data, raw, sep)
        result.before = rendered[0] if rendered else None
    if rule.after_enabled and (rule.after_template or "").strip():
        rendered = render_replies(rule.after_template, variables, data, raw, sep)
        result.after = rendered[0] if rendered else None
    return result


# ---------------------------------------------------------------- 调度入口


async def find_rule(session, bot_id: int, msg, text: str, button_data: str | None = None):
    """按优先级找第一条命中的规则。"""
    rows = (
        await session.execute(
            select(CustomApiRule)
            .where(CustomApiRule.bot_id == bot_id, CustomApiRule.enabled.is_(True))
            .order_by(CustomApiRule.priority.desc(), CustomApiRule.id.asc())
        )
    ).scalars().all()

    for rule in rows:
        triggers = parse_triggers(rule)
        if not triggers["kinds"]:
            continue
        scene_ok = rule.scene in (None, "", "all") or rule.scene == msg.scene
        if not scene_ok:
            continue

        is_event_rule = "event" in triggers["kinds"] and msg.event_type in triggers["event_types"]
        is_command_rule = "command" in triggers["kinds"] and match_command(
            rule, text, button_data=button_data
        )
        if is_event_rule or is_command_rule:
            return rule
    return None


def to_replies(rule, rendered: list[str], msg) -> list:
    """把渲染结果变成 dispatcher 认识的 Reply 列表。"""
    from app.services.dispatcher import Reply

    kind = (rule.reply_kind or "text").lower()
    quote = {"message_id": msg.msg_id} if (rule.quote_reply and msg.msg_id) else None

    out = []
    for text in rendered:
        if kind == "markdown":
            out.append(Reply(kind="markdown", content=text, markdown={"content": text}, reference=quote))
        elif kind == "card":
            out.append(
                Reply(
                    kind="card",
                    content=text,
                    card={"type": "tuwen", "content": {"title": "", "description": text}},
                    reference=quote,
                )
            )
        else:
            out.append(Reply(kind="text", content=text, reference=quote))
    return out


async def schedule_recall(bot: Bot, msg, qq_msg_id: str | None, seconds: int) -> None:
    """发出后 N 秒撤回。失败只记日志——撤回失败不影响消息已送达的事实。"""
    if not qq_msg_id or seconds <= 0:
        return
    await asyncio.sleep(seconds)
    from app.core.crypto import decrypt_secret

    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))
    try:
        if msg.scene == "group" and msg.group_openid:
            await api.recall_group_message(msg.group_openid, qq_msg_id)
        elif msg.scene == "c2c" and msg.user_openid:
            await api.recall_c2c_message(msg.user_openid, qq_msg_id)
    except QQApiError as exc:
        logger.info("撤回失败（%s）：[%s] %s", qq_msg_id, exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001
        logger.info("撤回异常（%s）：%s", qq_msg_id, exc)


SOURCE = EventSource.CUSTOM_API
