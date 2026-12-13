"""插件运行时。

一个插件就是目录里的 ``manifest.json`` + 代码。三种运行方式：

===========  =========================================  ==========================
runtime      怎么跑                                      什么时候用
===========  =========================================  ==========================
``process``  平台拉起子进程，stdio 行分隔 JSON 一问一答      插件要跑本地逻辑/依赖库
``http``     平台 POST 到插件自己的 URL                    插件托管在别处、多机复用
``container`` 预留：每插件一个容器                          不可信第三方插件（二期）
===========  =========================================  ==========================

**协议**（process 模式，一行一个 JSON）：

平台发：``{"id":"<uuid>","type":"message","bot":{...},"config":{...},"event":{...}}``
插件回：``{"id":"<uuid>","reply":{"kind":"text","content":"你好"} }``
        或 ``{"id":"<uuid>","reply":null}`` 表示「这条我不处理，交给下一个插件」

进程由平台托管：超时杀、崩了下次自动重启、闲置回收，插件代码永远不碰主进程。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.services.plugin_logs import log_buffer

logger = logging.getLogger(__name__)

MANIFEST_FILE = "manifest.json"
_IDLE_TIMEOUT = 600  # 秒，闲置这么久就回收子进程


# ---------------------------------------------------------------- manifest


@dataclass
class PluginManifest:
    id: str
    name: str
    version: str = "1.0.0"
    runtime: str = "process"
    entry: str = "main.py"
    command: list[str] = field(default_factory=list)
    endpoint: str = ""
    description: str = ""
    permissions: list[str] = field(default_factory=list)
    triggers: dict = field(default_factory=dict)
    config_schema: dict = field(default_factory=dict)
    timeout: int = 0

    @property
    def effective_timeout(self) -> float:
        return float(self.timeout or settings.PLUGIN_TIMEOUT_SECONDS)

    @classmethod
    def from_dict(cls, data: dict) -> "PluginManifest":
        if not data.get("id"):
            raise ValueError("manifest.json 缺少 id")
        return cls(
            id=str(data["id"]).strip(),
            name=data.get("name") or data["id"],
            version=str(data.get("version") or "1.0.0"),
            runtime=(data.get("runtime") or "process").lower(),
            entry=data.get("entry") or "main.py",
            command=list(data.get("command") or []),
            endpoint=data.get("endpoint") or "",
            description=data.get("description") or "",
            permissions=list(data.get("permissions") or []),
            triggers=dict(data.get("triggers") or {}),
            config_schema=dict(data.get("config_schema") or {}),
            timeout=int(data.get("timeout") or 0),
        )


def load_manifest(plugin_dir: str | Path) -> PluginManifest:
    path = Path(plugin_dir) / MANIFEST_FILE
    if not path.is_file():
        raise FileNotFoundError(f"插件目录缺少 {MANIFEST_FILE}：{plugin_dir}")
    return PluginManifest.from_dict(json.loads(path.read_text(encoding="utf-8")))


def plugin_root() -> Path:
    root = Path(settings.PLUGIN_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _build_command(manifest: PluginManifest, plugin_dir: Path) -> list[str]:
    if manifest.command:
        return manifest.command
    # 必须转绝对路径：子进程的 cwd 是插件目录，用相对路径会解析成
    # <plugin_dir>/plugins/<slug>/main.py 这种不存在的路径
    entry = (plugin_dir / manifest.entry).resolve()
    if entry.suffix == ".py":
        return [sys.executable, str(entry)]
    if entry.suffix in (".js", ".mjs", ".cjs"):
        return ["node", str(entry)]
    return [str(entry)]


# ---------------------------------------------------------------- 进程插件


class ProcessPlugin:
    """一个插件目录对应一个常驻子进程（按安装实例复用）。"""

    def __init__(self, install_id: int, manifest: PluginManifest, plugin_dir: Path):
        self.install_id = install_id
        self.manifest = manifest
        self.dir = plugin_dir
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self.last_used = time.time()
        # stdout 走队列（协议行由 call() 消费），stderr 直接进日志缓冲
        self._stdout_queue: asyncio.Queue[str] | None = None
        self._pumps: list[asyncio.Task] = []

    async def _ensure_proc(self) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc

        cmd = _build_command(self.manifest, self.dir)
        env = {
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "YPT_PLUGIN_ID": self.manifest.id,
            "YPT_PLUGIN_DIR": str(self.dir),
            "YPT_INSTALL_ID": str(self.install_id),
            # 把平台自带的 SDK 挂进插件的 import 路径，
            # 这样插件里写 `from ypt_plugin import Plugin` 就能用，不用 pip 安装
            "PYTHONPATH": os.pathsep.join(
                [
                    p
                    for p in (
                        str(Path(__file__).resolve().parents[2] / "sdk" / "python"),
                        os.environ.get("PYTHONPATH", ""),
                    )
                    if p
                ]
            ),
        }
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.dir),
            env=env,
            limit=4 * 1024 * 1024,
        )
        self._stdout_queue = asyncio.Queue(maxsize=200)
        self._pumps = [
            asyncio.create_task(self._pump_stdout()),
            asyncio.create_task(self._pump_stderr()),
        ]
        logger.info("插件进程已启动：%s (pid=%s)", self.manifest.id, self._proc.pid)
        log_buffer.append(
            self.install_id,
            "info",
            f"进程已启动 pid={self._proc.pid} cmd={' '.join(cmd)}",
            "system",
        )
        return self._proc

    async def _pump_stdout(self) -> None:
        """持续把 stdout 读进队列。

        注意：stdout 上是**协议行（JSON）**，不能当日志打出去，
        否则开发者会因为看到一堆 JSON 反而困惑；诊断信息走 stderr。
        """
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while True:
            try:
                line = await proc.stdout.readline()
            except (asyncio.CancelledError, ValueError):
                return
            if not line:
                log_buffer.append(self.install_id, "info", "stdout 已关闭（进程退出）", "system")
                return
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            if self._stdout_queue is not None:
                try:
                    self._stdout_queue.put_nowait(text)
                except asyncio.QueueFull:
                    log_buffer.append(
                        self.install_id, "warn", "响应队列已满，丢弃一行 stdout", "system"
                    )

    async def _pump_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        while True:
            try:
                line = await proc.stderr.readline()
            except (asyncio.CancelledError, ValueError):
                return
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip()
            if not text:
                continue
            low = text.lower()
            level = "error" if ("error" in low or "traceback" in low or "exception" in low) else "info"
            log_buffer.append(self.install_id, level, text, "stderr")

    async def call(self, payload: dict) -> dict | None:
        """发一次请求，等一行响应。异常一律吞掉并记日志，绝不影响主链路。"""
        async with self._lock:
            self.last_used = time.time()
            try:
                proc = await self._ensure_proc()
                assert proc.stdin and proc.stdout
                log_buffer.append(
                    self.install_id,
                    "info",
                    "收到请求 "
                    f"type={payload.get('type')} "
                    f"content={((payload.get('event') or {}).get('content') or '')[:80]}",
                    "system",
                )
                proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
                await proc.stdin.drain()

                if self._stdout_queue is None:
                    raise RuntimeError("插件响应队列未初始化")
                line = await asyncio.wait_for(
                    self._stdout_queue.get(), timeout=self.manifest.effective_timeout
                )
                if not line:
                    raise RuntimeError("插件进程提前退出，没有返回数据")
                data = json.loads(line)
                has_reply = bool(data.get("reply"))
                log_buffer.append(
                    self.install_id,
                    "info",
                    "返回 " + ("reply" if has_reply else "null（这条不处理）"),
                    "system",
                )
                return data.get("reply")
            except asyncio.TimeoutError:
                logger.warning("插件 %s 超时（%ss），终止进程", self.manifest.id,
                               self.manifest.effective_timeout)
                log_buffer.append(
                    self.install_id,
                    "error",
                    f"执行超时（>{self.manifest.effective_timeout}s），进程已终止",
                    "system",
                )
                await self.stop()
                return None
            except Exception as exc:  # noqa: BLE001
                logger.warning("插件 %s 调用失败：%s", self.manifest.id, exc)
                log_buffer.append(self.install_id, "error", f"调用失败：{exc}", "system")
                await self.stop()
                return None

    async def stop(self) -> None:
        for task in self._pumps:
            task.cancel()
        self._pumps = []
        self._stdout_queue = None

        if self._proc is None:
            return
        try:
            if self._proc.returncode is None:
                self._proc.kill()
                await self._proc.wait()
                log_buffer.append(self.install_id, "info", "进程已停止", "system")
        except ProcessLookupError:
            pass
        finally:
            self._proc = None

    def idle(self, now: float | None = None) -> bool:
        return (now or time.time()) - self.last_used > _IDLE_TIMEOUT


# ---------------------------------------------------------------- HTTP 插件


class HttpPlugin:
    def __init__(self, install_id: int, manifest: PluginManifest):
        self.install_id = install_id
        self.manifest = manifest

    async def call(self, payload: dict) -> dict | None:
        if not self.manifest.endpoint:
            return None
        import httpx

        started = time.time()
        log_buffer.append(
            self.install_id,
            "info",
            f"POST {self.manifest.endpoint}",
            "system",
        )
        try:
            async with httpx.AsyncClient(
                timeout=self.manifest.effective_timeout,
                trust_env=settings.HTTP_TRUST_ENV,
            ) as client:
                resp = await client.post(
                    self.manifest.endpoint,
                    json=payload,
                    headers={"X-YPT-Plugin": self.manifest.id, "X-YPT-Version": self.manifest.version},
                )
            elapsed = int((time.time() - started) * 1000)
            if resp.status_code >= 400:
                logger.warning("HTTP 插件 %s 返回 %s", self.manifest.id, resp.status_code)
                log_buffer.append(
                    self.install_id,
                    "error",
                    f"HTTP {resp.status_code}（{elapsed}ms）：{resp.text[:300]}",
                    "system",
                )
                return None
            log_buffer.append(self.install_id, "info", f"HTTP {resp.status_code}（{elapsed}ms）", "system")
            if not resp.content:
                return None
            body = resp.json()
            if isinstance(body, dict) and "reply" in body:
                return body["reply"]
            return body
        except Exception as exc:  # noqa: BLE001
            logger.warning("HTTP 插件 %s 调用失败：%s", self.manifest.id, exc)
            log_buffer.append(self.install_id, "error", f"请求失败：{exc}", "system")
            return None


# ---------------------------------------------------------------- 实例池

_instances: dict[int, ProcessPlugin | HttpPlugin] = {}


def _instance_matches(inst, manifest: PluginManifest) -> bool:
    """实例属于这个插件吗？

    安装记录被删掉后（比如删机器人时的级联删除），SQLite 会把空出来的
    rowid 复用给下一次安装 —— 只按下标取实例，新安装就会捡到上一条记录的
    进程和日志（表现为「刚装好的插件却回上一条插件的答案」）。所以这里必须
    核对 manifest.id，不能只看 id。
    """
    return getattr(getattr(inst, "manifest", None), "id", None) == manifest.id


async def ensure_instance(install_id: int, manifest: PluginManifest, plugin_dir: Path):
    """拿到属于这个插件的实例；发现 id 被复用就先清掉上一条的残留。"""
    inst = _instances.get(install_id)
    if inst is not None and not _instance_matches(inst, manifest):
        await reset_instance(install_id)
        log_buffer.clear(install_id)
    return _instance_for(install_id, manifest, plugin_dir)


def _instance_for(install_id: int, manifest: PluginManifest, plugin_dir: Path):
    inst = _instances.get(install_id)
    if inst is not None:
        return inst
    if manifest.runtime == "http":
        inst = HttpPlugin(install_id, manifest)
    else:
        inst = ProcessPlugin(install_id, manifest, plugin_dir)
    _instances[install_id] = inst
    return inst


async def reset_instance(install_id: int) -> bool:
    """停掉并移除某个安装实例的运行时（控制台的「重启」用）。"""
    inst = _instances.pop(install_id, None)
    if inst is None:
        return False
    if isinstance(inst, ProcessPlugin):
        await inst.stop()
    log_buffer.append(install_id, "info", "运行时实例已重置", "system")
    return True


async def get_instance(install_id: int, manifest: PluginManifest, plugin_dir: Path):
    """给控制台用：拿到（或懒创建）实例，不触发调用。"""
    return await ensure_instance(install_id, manifest, plugin_dir)


async def shutdown_all() -> None:
    for inst in list(_instances.values()):
        if isinstance(inst, ProcessPlugin):
            await inst.stop()
    _instances.clear()


# ---------------------------------------------------------------- 触发判定


def _wants(manifest: PluginManifest, content: str, scene: str) -> bool:
    """按 manifest.triggers 做一层廉价的前置过滤，省掉无谓的进程 IPC。"""
    triggers = manifest.triggers or {}
    if triggers.get("all_messages"):
        return True

    commands = [c for c in (triggers.get("commands") or []) if c]
    if commands and any(content.startswith(c) for c in commands):
        return True

    keywords = [k for k in (triggers.get("keywords") or []) if k]
    if keywords and any(k in content for k in keywords):
        return True

    scenes = triggers.get("scenes") or []
    if scenes and scene not in scenes:
        return False

    # 什么都没配：视为对全部消息感兴趣（插件自己判断）
    return not (commands or keywords or scenes)


# ---------------------------------------------------------------- 对外入口


async def run_plugin_chain(session, bot, msg):
    """让已安装插件按优先级依次处理，第一个返回非空 reply 的胜出。"""
    from app.models.plugin import Plugin, PluginInstall
    from app.services.dispatcher import Reply

    rows = (
        await session.execute(
            select(PluginInstall, Plugin)
            .join(Plugin, Plugin.id == PluginInstall.plugin_id)
            .where(PluginInstall.bot_id == bot.id, PluginInstall.enabled.is_(True))
            .order_by(Plugin.priority.desc(), PluginInstall.id.asc())
        )
    ).all()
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

    for install, plugin in rows:
        slug = getattr(plugin, "slug", None) or f"plugin-{plugin.id}"
        plugin_dir = plugin_root() / slug
        try:
            manifest = load_manifest(plugin_dir)
        except FileNotFoundError:
            logger.warning("插件 %s 的目录不存在或缺少 manifest：%s", plugin.name, plugin_dir)
            continue
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("插件 %s 的 manifest 非法：%s", plugin.name, exc)
            continue

        if not _wants(manifest, msg.content, msg.scene):
            continue

        try:
            config = json.loads(install.config_json or "{}")
        except (TypeError, ValueError):
            config = {}

        payload = {
            "id": str(uuid.uuid4()),
            "type": "message",
            "bot": bot_info,
            "config": config,
            "event": event,
        }

        instance = await ensure_instance(install.id, manifest, plugin_dir)
        raw_reply = await instance.call(payload)
        if not raw_reply:
            continue

        if isinstance(raw_reply, str):
            return Reply(kind="text", content=raw_reply)
        if not isinstance(raw_reply, dict):
            continue

        kind = raw_reply.get("kind") or "text"
        if kind == "markdown":
            return Reply(kind="markdown", markdown=raw_reply.get("markdown"),
                         keyboard=raw_reply.get("keyboard"))
        if kind == "card":
            return Reply(kind="card", card=raw_reply.get("card"))
        if kind == "ark":
            return Reply(kind="ark", ark=raw_reply.get("ark"))
        if kind == "media":
            return Reply(kind="media", media=raw_reply.get("media"),
                         content=raw_reply.get("content") or "")
        content = raw_reply.get("content")
        if content:
            return Reply(kind="text", content=str(content))

    return None
