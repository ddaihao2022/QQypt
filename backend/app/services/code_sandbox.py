"""用户在线函数。

用户在后台写一个 ``handle(ctx)`` 函数，机器人收到匹配的消息时平台在隔离子进程里跑它。

隔离手段（本机可落地，不依赖容器）：
- 独立子进程 + ``-I`` 隔离模式（不读用户 site-packages、不读 PYTHONPATH、不写 .pyc）；
- 干净的 cwd 与最小化环境变量，拿不到平台的 ``.env``；
- 硬超时，超时直接 kill；
- stdout 只认最后一行 JSON，输出超长截断，避免刷爆日志；
- 用户代码拿不到数据库会话，只能用 ``ctx`` 里给的字段。

> 上生产后这些函数应迁进一次性容器（runtime=container 的插件同理），
> 那一步才有真正的内存与文件系统级别的隔离。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

_RUNNER_HEAD = '''
# -*- coding: utf-8 -*-
import json, sys

def _ypt_emit(obj):
    sys.stdout.write("\\n__YPT_RESULT__" + json.dumps(obj, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

'''

_RUNNER_TAIL = '''

def _ypt_main():
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        data = {}

    ctx = {
        "event": data.get("event") or {},
        "content": (data.get("event") or {}).get("content", ""),
        "scene": (data.get("event") or {}).get("scene", ""),
        "author": (data.get("event") or {}).get("author"),
        "config": data.get("config") or {},
        "bot": data.get("bot") or {},
    }

    handler = globals().get("handle")
    if not callable(handler):
        _ypt_emit({"error": "代码里没有定义 handle(ctx)"})
        return

    try:
        result = handler(ctx)
    except Exception as exc:
        _ypt_emit({"error": "%s: %s" % (type(exc).__name__, exc)})
        return

    if result is None:
        _ypt_emit({"reply": None})
    elif isinstance(result, str):
        _ypt_emit({"reply": {"kind": "text", "content": result}})
    elif isinstance(result, dict):
        _ypt_emit({"reply": result})
    else:
        _ypt_emit({"reply": {"kind": "text", "content": str(result)}})


_ypt_main()
'''

_MAX_OUTPUT = 256 * 1024


async def run_user_code(
    code: str,
    *,
    payload: dict,
    timeout_seconds: float = 5.0,
) -> dict:
    """在一次性子进程里跑用户代码。

    返回 ``{"reply": dict|None}`` 或 ``{"error": str}``，不抛异常。
    """
    if not code or not code.strip():
        return {"error": "代码为空"}

    workdir = tempfile.mkdtemp(prefix="ypt-func-")
    script_path = Path(workdir) / "entry.py"
    script_path.write_text(_RUNNER_HEAD + code + _RUNNER_TAIL, encoding="utf-8")

    env = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),  # Windows 下缺这个 Python 起不来
        "TEMP": workdir,
        "TMP": workdir,
    }

    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(script_path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=workdir,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(json.dumps(payload, ensure_ascii=False).encode()),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        return {"error": f"执行超时（>{timeout_seconds}s）"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"启动失败：{exc}"}
    finally:
        try:
            script_path.unlink(missing_ok=True)
            os.rmdir(workdir)
        except OSError:
            pass

    text = (stdout or b"")[:_MAX_OUTPUT].decode("utf-8", "replace")
    for line in reversed(text.splitlines()):
        if line.startswith("__YPT_RESULT__"):
            try:
                return json.loads(line[len("__YPT_RESULT__"):])
            except json.JSONDecodeError:
                break

    err = (stderr or b"")[:_MAX_OUTPUT].decode("utf-8", "replace").strip()
    if err:
        logger.info("用户函数无返回，stderr：%s", err[:500])
    return {"error": err.splitlines()[-1][:300] if err else "没有拿到执行结果"}


# ---------------------------------------------------------------- 事件匹配


def _triggers_match(triggers: dict, content: str) -> bool:
    if not triggers:
        return False
    if triggers.get("all_messages"):
        return True
    commands = [c for c in (triggers.get("commands") or []) if c]
    if commands and any(content.startswith(c) for c in commands):
        return True
    keywords = [k for k in (triggers.get("keywords") or []) if k]
    if keywords and any(k in content for k in keywords):
        return True
    return False


async def run_user_functions(session, bot, msg):
    """按优先级跑用户在线函数，第一个给出回复的胜出。"""
    from sqlalchemy import select

    from app.models.function import UserFunction
    from app.services.dispatcher import Reply

    rows = (
        await session.execute(
            select(UserFunction)
            .where(UserFunction.bot_id == bot.id, UserFunction.enabled.is_(True))
            .order_by(UserFunction.priority.desc(), UserFunction.id.asc())
        )
    ).scalars().all()

    if not rows:
        return None

    event = {
        "type": "message",
        "scene": msg.scene,
        "event_type": msg.event_type,
        "content": msg.content,
        "msg_id": msg.msg_id,
        "group_openid": msg.group_openid,
        "user_openid": msg.user_openid,
        "channel_id": msg.channel_id,
        "author": msg.author_name,
    }
    bot_info = {"appid": bot.bot_appid, "name": bot.bot_name, "id": bot.id}

    for fn in rows:
        try:
            triggers = json.loads(fn.triggers or "{}")
        except (TypeError, ValueError):
            triggers = {}
        if not _triggers_match(triggers, msg.content):
            continue

        try:
            config = json.loads(fn.config_json or "{}")
        except (TypeError, ValueError):
            config = {}

        result = await run_user_code(
            fn.code,
            payload={"event": event, "config": config, "bot": bot_info},
            timeout_seconds=(fn.timeout_ms or 5000) / 1000,
        )

        if result.get("error"):
            logger.warning("在线函数 %s 执行失败：%s", fn.name, result["error"])
            continue

        reply = result.get("reply")
        if not reply:
            continue
        if isinstance(reply, str):
            return Reply(kind="text", content=reply)
        kind = reply.get("kind") or "text"
        if kind == "markdown":
            return Reply(kind="markdown", markdown=reply.get("markdown"),
                         keyboard=reply.get("keyboard"))
        if kind == "ark":
            return Reply(kind="ark", ark=reply.get("ark"))
        if kind == "media":
            return Reply(kind="media", media=reply.get("media"),
                         content=reply.get("content") or "")
        if reply.get("content"):
            return Reply(kind="text", content=str(reply["content"]))

    return None
