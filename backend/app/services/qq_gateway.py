"""WebSocket 网关客户端。

QQ 官方的两种接入方式，平台都要支持：

====================  ==============================================  ==================
通道                   谁发起                                          适用
====================  ==============================================  ==================
``webhook``            QQ 主动 POST 到你的 HTTPS 回调（80/443/8080/8443）   服务器有公网域名
``websocket``          平台主动连 ``wss://api.bot.qq.com/websocket``        内网/NAT 后的机器
====================  ==============================================  ==================

同一个机器人同一时间只能用一种方式（在开放平台后台二选一），
所以这里是「按机器人起一个常驻连接」的设计，互不干扰。

连接维护流程（对着官方 OpCode 表实现）：
    connect → op10 Hello(心跳周期) → op2 Identify → op0 READY(拿 session_id)
            → 每周期 op1 Heartbeat(d=最新 s) → op0 Dispatch 事件
    断线 → op6 Resume(带 session_id+seq) 补发遗漏事件 → op0 RESUMED
    op7 服务端要求重连 / op9 会话失效（需重新 Identify）
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from urllib.parse import urlparse

from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.core.events import DEFAULT_INTENTS, describe_intents
from app.db.base import AsyncSessionLocal
from app.models.bot import Bot
from app.services.dispatcher import handle_event
from app.services.ingest import ingest_event
from app.services.qq_api import QQApiError, QQAuthError, QQBotApi

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- 状态

STATUS_OFFLINE = "offline"
STATUS_CONNECTING = "connecting"
STATUS_ONLINE = "online"
STATUS_RECONNECTING = "reconnecting"
STATUS_ERROR = "error"


class _Reconnect(Exception):
    """op7：服务端要求重连，保留会话。"""


class _InvalidSession(Exception):
    """op9：会话无效，必须重新 Identify。"""


#: 重试也不会自愈的凭据错误：AppID 被删/被冻结、AppID 与 Secret 不匹配。
#: 这类错误必须停下来（把原因写进 ws_last_error），否则每 60 秒重连一次，
#: 一个失效机器人就能把日志刷满。
FATAL_AUTH_CODES = {100007, 100016, 100017}
AUTH_FAILURE_HINT = "凭据无效（AppID/AppSecret 不匹配或应用已被删除），请到开放平台确认后重新绑定"

#: op7 重连之间的最小间隔（秒）。既保证「尽快重连」，又避免连续 op7 时空转。
RECONNECT_GRACE = 0.5


# ---------------------------------------------------------------- 单机器人连接


class BotGateway:
    def __init__(self, bot_id: int, appid: str, secret: str, intents: int):
        self.bot_id = bot_id
        self.appid = appid
        self.secret = secret
        self.intents = intents

        self.status = STATUS_OFFLINE
        self.last_error: str | None = None
        self.session_id: str | None = None
        self.seq: int | None = None
        self.connected_at: str | None = None

        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        # 事件处理并发上限：突发流量时保护自己的下游（转发、插件、发消息）
        self._sem = asyncio.Semaphore(32)

    # ------------------------------------------------------------ 生命周期

    async def run(self) -> None:
        self._stop.clear()
        backoff = 1.0

        while not self._stop.is_set():
            try:
                await self._set_status(STATUS_CONNECTING)
                await self._run_session()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except _Reconnect:
                # op7 是官方正常运维指令：保留 session、立刻重连，不算故障。
                # 但必须给一个极短的间隔——万一服务端连续下发 op7，
                # 不加间隔就是死循环空转（实测能把进程内存吃光）。
                await self._set_status(STATUS_RECONNECTING)
                backoff = 1.0
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=RECONNECT_GRACE)
                except asyncio.TimeoutError:
                    pass
                continue
            except QQAuthError as exc:
                # 凭据错误重试无意义，直接停：状态与原因留给前端展示
                await self._set_status(STATUS_ERROR, f"{AUTH_FAILURE_HINT}（原始错误：{exc}）")
                logger.error("[%s] 凭据校验失败，已停止重连：%s", self.appid, exc)
                break
            except QQApiError as exc:
                if exc.code in FATAL_AUTH_CODES:
                    await self._set_status(STATUS_ERROR, f"{AUTH_FAILURE_HINT}（原始错误：{exc}）")
                    logger.error("[%s] 凭据被拒（%s），已停止重连", self.appid, exc.code)
                    break
                await self._set_status(STATUS_ERROR, str(exc))
                logger.warning("[%s] 网关断开：%s", self.appid, exc)
            except _InvalidSession as exc:
                self.session_id = None
                self.seq = None
                await self._set_status(STATUS_ERROR, f"会话失效：{exc}")
            except Exception as exc:  # noqa: BLE001
                await self._set_status(STATUS_ERROR, str(exc) or type(exc).__name__)
                # websockets 关闭异常有时 str() 是空串，带上类型和 repr 才看得出来是 1006 还是 4914
                logger.warning("[%s] 网关断开：%s", self.appid, repr(exc))

            if self._stop.is_set():
                break

            await self._set_status(STATUS_RECONNECTING)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, 60.0)

        if self._stop.is_set():
            await self._set_status(STATUS_OFFLINE)

    async def stop(self) -> None:
        self._stop.set()
        for task in list(self._tasks):
            task.cancel()
        await self._set_status(STATUS_OFFLINE)

    # ------------------------------------------------------------ 一次连接

    async def _run_session(self) -> None:
        api = QQBotApi(self.appid, self.secret)
        token = await api.access_token()
        url = await self._gateway_url(api)

        from websockets.asyncio.client import connect as ws_connect

        async with ws_connect(
            url,
            max_size=8 * 1024 * 1024,
            ping_interval=None,      # 心跳自己管，别让库插手
            close_timeout=5,
            open_timeout=15,
        ) as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if hello.get("op") != 10:
                raise RuntimeError(f"网关没有下发 Hello，收到 op={hello.get('op')}")
            interval = float((hello.get("d") or {}).get("heartbeat_interval") or 45000) / 1000

            heartbeat = asyncio.create_task(self._heartbeat(ws, interval))
            self._tasks.add(heartbeat)

            try:
                if self.session_id is not None and self.seq is not None:
                    await ws.send(json.dumps({
                        "op": 6,
                        "d": {
                            "token": f"QQBot {token}",
                            "session_id": self.session_id,
                            "seq": self.seq,
                        },
                    }, ensure_ascii=False))
                else:
                    await ws.send(json.dumps({
                        "op": 2,
                        "d": {
                            "token": f"QQBot {token}",
                            "intents": self.intents,
                            "shard": [0, 1],
                            "properties": {
                                "$os": "linux",
                                "$browser": "ypt-platform",
                                "$device": "ypt-platform",
                            },
                        },
                    }, ensure_ascii=False))

                async for message in ws:
                    await self._handle(json.loads(message))
            finally:
                heartbeat.cancel()
                self._tasks.discard(heartbeat)

    async def _gateway_url(self, api: QQBotApi) -> str:
        """ASK /gateway/bot 拿 wss 地址，顺便读到官方建议的分片数。"""
        payload = await api.request("GET", "/gateway/bot")
        url = payload.get("url")
        if not url:
            raise RuntimeError(f"拿不到网关地址：{payload}")

        # 2026-08-10 起官方把全部接口统一到 api.bot.qq.com。
        # 但 /gateway/bot 有时仍返回老域名（只对存量应用有效），
        # 这里统一换成配置里的 host，免得新应用连到不认它的老区。
        parsed = urlparse(url)
        base = urlparse(settings.QQ_API_BASE_URL)
        if parsed.hostname and base.hostname and parsed.hostname != base.hostname:
            logger.info(
                "网关地址规范化：%s -> %s（官方已统一域名）", parsed.hostname, base.hostname
            )
            url = url.replace(f"://{parsed.hostname}", f"://{base.hostname}", 1)

        if not url.endswith("/"):
            url += "/"
        return url

    async def _heartbeat(self, ws, interval: float) -> None:
        beats = 0
        while True:
            await asyncio.sleep(interval)
            beats += 1
            try:
                await ws.send(json.dumps({"op": 1, "d": self.seq}, ensure_ascii=False))
            except Exception as exc:  # noqa: BLE001 - 连接已断，外层会重连
                # 别静默退出：心跳发不出去就是断连的真正原因，必须留痕
                logger.warning(
                    "[%s] 心跳发送失败（第 %d 次）：%s", self.appid, beats, exc
                )
                return

    # ------------------------------------------------------------ 报文处理

    async def _handle(self, payload: dict) -> None:
        op = payload.get("op")
        seq = payload.get("s")
        if isinstance(seq, int):
            self.seq = seq

        if op == 11:            # Heartbeat ACK
            return
        if op == 7:             # Reconnect，保留会话
            raise _Reconnect()
        if op == 9:             # Invalid Session
            raise _InvalidSession(payload.get("d"))
        if op != 0:
            return

        event_type = payload.get("t")
        if event_type == "READY":
            data = payload.get("d") or {}
            self.session_id = data.get("session_id")
            self.connected_at = asyncio.get_event_loop().time().__str__()
            await self._set_status(STATUS_ONLINE)
            logger.info("[%s] 网关已就绪，intents=%s", self.appid, self.intents)
            return
        if event_type == "RESUMED":
            await self._set_status(STATUS_ONLINE)
            logger.info("[%s] 会话已恢复，seq=%s", self.appid, self.seq)
            return

        # 真正的事件：入库后丢给分发器，不阻塞收包
        logger.info("[%s] 收到事件 %s (seq=%s)", self.appid, event_type, self.seq)
        task = asyncio.create_task(self._dispatch(payload))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _dispatch(self, payload: dict) -> None:
        async with self._sem:
            try:
                event_pk = await ingest_event(self.appid, payload, transport="websocket")
                if event_pk is not None:
                    await handle_event(event_pk)
            except Exception as exc:  # noqa: BLE001
                logger.exception("[%s] 处理事件失败：%s", self.appid, exc)

    # ------------------------------------------------------------ 状态落库

    async def _set_status(self, status: str, error: str | None = None) -> None:
        if status == self.status and error == self.last_error:
            return
        self.status = status
        self.last_error = error
        try:
            async with AsyncSessionLocal() as session:
                bot = await session.get(Bot, self.bot_id)
                if bot is not None:
                    bot.ws_status = status
                    bot.ws_last_error = error
                    await session.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] 写网关状态失败：%s", self.appid, exc)


# ---------------------------------------------------------------- 管理器


class GatewayManager:
    """按机器人管理 WS 连接，供应用启停与后台切换通道使用。"""

    def __init__(self) -> None:
        self._workers: dict[int, BotGateway] = {}
        self._tasks: dict[int, asyncio.Task] = {}

    async def start_bot(self, bot_id: int) -> dict:
        if bot_id in self._tasks and not self._tasks[bot_id].done():
            return {"ok": True, "message": "连接已在运行"}

        async with AsyncSessionLocal() as session:
            bot = await session.get(Bot, bot_id)
            if bot is None:
                return {"ok": False, "message": "机器人不存在"}
            if getattr(bot, "transport", "webhook") != "websocket":
                return {"ok": False, "message": "该机器人未启用 WebSocket 通道"}
            appid, secret = bot.bot_appid, decrypt_secret(bot.bot_secret)
            intents = bot.ws_intents or DEFAULT_INTENTS

        worker = BotGateway(bot_id, appid, secret, intents)
        task = asyncio.create_task(worker.run(), name=f"gateway-{bot_id}")
        self._workers[bot_id] = worker
        self._tasks[bot_id] = task
        return {"ok": True, "message": "WebSocket 连接已启动", "appid": appid}

    async def stop_bot(self, bot_id: int) -> dict:
        worker = self._workers.pop(bot_id, None)
        task = self._tasks.pop(bot_id, None)
        if worker is not None:
            await worker.stop()
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        return {"ok": True, "message": "已停止"}

    async def restart_bot(self, bot_id: int) -> dict:
        await self.stop_bot(bot_id)
        return await self.start_bot(bot_id)

    def status(self, bot_id: int) -> dict:
        worker = self._workers.get(bot_id)
        task = self._tasks.get(bot_id)
        # 凭据失效时 worker 还留着（为了把 last_error 报给前端），但任务已经结束，
        # 所以 running 要按任务判断，不能只看对象是否存在。
        running = bool(task is not None and not task.done())
        if worker is None:
            return {"status": STATUS_OFFLINE, "last_error": None, "running": False}
        return {
            "status": worker.status,
            "last_error": worker.last_error,
            "running": running,
            "session_id": worker.session_id,
            "seq": worker.seq,
            "intents": worker.intents,
            "intents_detail": describe_intents(worker.intents),
        }

    async def start_all(self) -> int:
        """应用启动时拉起所有启用 WS 的机器人。"""
        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(Bot).where(Bot.transport == "websocket")
                )
            ).scalars().all()
            bot_ids = [b.id for b in rows]

        started = 0
        for bot_id in bot_ids:
            result = await self.start_bot(bot_id)
            if result.get("ok"):
                started += 1
        if started:
            logger.info("已恢复 %d 个 WebSocket 连接", started)
        return started

    async def stop_all(self) -> None:
        for bot_id in list(self._tasks):
            await self.stop_bot(bot_id)


manager = GatewayManager()
