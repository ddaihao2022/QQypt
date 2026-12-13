"""WS 网关裸探针：把 QQ 网关发来的每一帧原样打出来。

排障用，不参与平台逻辑。它会：
    1. 用凭据换 token → /gateway/bot 拿 wss 地址
    2. 连接、打印 Hello（含官方给的 heartbeat_interval）
    3. Identify，然后按官方间隔发心跳
    4. 把收到的每一帧（op / t / s / d 摘要）带时间戳写进日志文件
    5. 进程退出前打印关闭码与原因

用法（在 backend 目录；先停掉平台里该机器人的 WS，避免同 AppID 双连接互踢）：

    python tools/ws_probe.py --appid 102795275 --secret xxx --seconds 180 --out ws_probe.log

已连的机器人可以先停：

    curl -X POST -H "Authorization: Bearer <token>" \
         http://127.0.0.1:8000/api/v1/bots/18/gateway/stop
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.services.qq_api import QQBotApi  # noqa: E402


def _short(value, limit: int = 400) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "…"


class Probe:
    def __init__(self, appid: str, secret: str, out: Path, intents: int) -> None:
        self.appid = appid
        self.secret = secret
        self.out = out
        self.intents = intents
        self.seq = None
        self.session_id = None
        self.frames = 0
        self.dispatch = 0
        self._t0 = time.time()

    def log(self, tag: str, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')} +{time.time() - self._t0:7.2f}s] {tag:<12} {msg}"
        print(line, flush=True)
        with self.out.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    async def run(self, seconds: int, *, sandbox: bool = False) -> None:
        self.out.write_text(f"# ws probe {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
        api = QQBotApi(self.appid, self.secret, sandbox=sandbox)
        token = await api.access_token()
        self.log("TOKEN", f"ok（{len(token)} 字符）env={'sandbox' if sandbox else 'production'}")

        payload = await api.request("GET", "/gateway/bot")
        url = payload.get("url") or ""
        self.log("GATEWAY", f"{url}  分片建议={payload.get('shards')}  session_start={payload.get('session_start_limit')}")

        parsed, base = urlparse(url), urlparse(settings.QQ_API_BASE_URL)
        if parsed.hostname and base.hostname and parsed.hostname != base.hostname:
            url = url.replace(f"://{parsed.hostname}", f"://{base.hostname}", 1)
            self.log("REWRITE", f"{parsed.hostname} -> {base.hostname}：{url}")
        if not url.endswith("/"):
            url += "/"

        from websockets.asyncio.client import connect as ws_connect

        async with ws_connect(url, max_size=8 * 1024 * 1024, ping_interval=None,
                              close_timeout=5, open_timeout=15) as ws:
            self.log("CONNECT", f"已连上 {urlparse(url).hostname}")
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            self.frames += 1
            interval_ms = (hello.get("d") or {}).get("heartbeat_interval")
            self.log("HELLO", f"op={hello.get('op')} heartbeat_interval={interval_ms}ms  {_short(hello.get('d'))}")

            beat = asyncio.create_task(self._heartbeat(ws, float(interval_ms or 45000) / 1000))
            try:
                await ws.send(json.dumps({
                    "op": 2,
                    "d": {
                        "token": f"QQBot {token}",
                        "intents": self.intents,
                        "shard": [0, 1],
                        "properties": {"$os": "linux", "$browser": "ypt-probe", "$device": "ypt-probe"},
                    },
                }, ensure_ascii=False))
                self.log("IDENTIFY", f"intents={self.intents} ({bin(self.intents)})")

                deadline = time.time() + seconds
                while time.time() < deadline:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=5)
                    except asyncio.TimeoutError:
                        continue
                    self.frames += 1
                    self._frame(raw)
            finally:
                beat.cancel()

    def _frame(self, raw: str) -> None:
        try:
            p = json.loads(raw)
        except Exception:  # noqa: BLE001
            self.log("FRAME?", raw[:300])
            return
        op, t, s = p.get("op"), p.get("t"), p.get("s")
        if isinstance(s, int):
            self.seq = s
        if op == 0:
            self.dispatch += 1
            if t == "READY":
                self.session_id = (p.get("d") or {}).get("session_id")
            self.log(f"OP0 {t}", f"s={s}  {_short(p.get('d'), 500)}")
        elif op == 11:
            self.log("OP11 ACK", f"s={s}")
        elif op in (7, 9):
            self.log(f"OP{op}", f"{_short(p)}")
        else:
            self.log(f"OP{op}", f"{_short(p, 300)}")

    async def _heartbeat(self, ws, interval: float) -> None:
        n = 0
        while True:
            await asyncio.sleep(interval)
            n += 1
            try:
                await ws.send(json.dumps({"op": 1, "d": self.seq}, ensure_ascii=False))
                self.log("HEARTBEAT", f"#{n} d={self.seq}（间隔 {interval:.1f}s）")
            except Exception as exc:  # noqa: BLE001
                self.log("HEARTBEAT!", f"发送失败：{exc}")
                return


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--appid", required=True)
    p.add_argument("--secret", required=True)
    p.add_argument("--seconds", type=int, default=180)
    p.add_argument("--intents", type=int, default=1174405123)
    p.add_argument("--out", default="ws_probe.log")
    p.add_argument(
        "--sandbox",
        action="store_true",
        help="连沙箱环境（沙箱群/沙箱频道的事件只会推到沙箱环境）",
    )
    p.add_argument("--base", default="", help="覆盖 REST base，例如 https://sandbox.api.sgroup.qq.com")
    p.add_argument("--token-url", default="", help="覆盖 token 端点")
    args = p.parse_args()

    if args.base:
        settings.QQ_API_BASE_URL = args.base.rstrip("/")
    if args.token_url:
        settings.QQ_TOKEN_URL = args.token_url

    probe = Probe(args.appid, args.secret, Path(args.out), args.intents)
    try:
        asyncio.run(probe.run(args.seconds, sandbox=args.sandbox))
    except Exception as exc:  # noqa: BLE001
        probe.log("FATAL", f"{type(exc).__name__}: {exc}")

    summary = (
        f"共收帧 {probe.frames}（其中 op0 事件 {probe.dispatch}）；"
        f"最后 seq={probe.seq} session={probe.session_id}"
    )
    print(summary)
    with Path(args.out).open("a", encoding="utf-8") as fh:
        fh.write("# " + summary + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
