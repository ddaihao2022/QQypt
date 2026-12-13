"""会话实时推送（SSE）测试。

覆盖三件事：

1. **总线本身**：订阅 → 发布，队列满了丢新消息而不是阻塞业务，退订后不再收。
2. **接口契约**：连上就有 `event: ready`；没有 token 401；别人的机器人 404。
3. **端到端**：推一条真实的签名 webhook 事件进来，SSE 流里应立刻出现 `kind=inbound`；
   场景筛选生效（只订阅 c2c 时，群里的事件不该打扰它）。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/sse_test.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.services.chat_bus import ChatBus  # noqa: E402
from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"
GROUP = "GROUP_SSE_TEST"
C2C = "USER_SSE_TEST"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra[:300]}")


# ---------------------------------------------------------------- 1) 总线单元


def bus_unit() -> None:
    print("1) 总线：订阅 / 发布 / 丢弃 / 退订")

    async def run() -> None:
        bus = ChatBus()
        q1 = bus.subscribe(1)
        q2 = bus.subscribe(1)
        q3 = bus.subscribe(2)

        bus.publish(1, {"kind": "inbound", "scene": "group", "target": "G", "content": "hi"})
        item = await asyncio.wait_for(q1.get(), timeout=1)
        check("订阅者收到消息", item.get("content") == "hi", str(item))
        check("另一订阅者也收到", not q2.empty(), "q2 空")
        check("别的机器人的订阅者收不到", q3.empty(), "q3 不应有消息")
        check("自动补了时间戳", bool(item.get("ts")), str(item))

        # 塞满队列：不能抛异常，也不能阻塞
        small = ChatBus()
        sq = small.subscribe(9)
        for i in range(1000):
            small.publish(9, {"kind": "inbound", "scene": "group", "target": "G", "n": i})
        check("队列满时丢弃而不抛异常", sq.qsize() <= 200, str(sq.qsize()))

        bus.unsubscribe(1, q1)
        bus.publish(1, {"kind": "inbound", "scene": "group", "target": "G", "content": "after"})
        check("退订后不再投递", q1.empty(), "退订仍收到")
        check("退订不影响其他订阅者", not q2.empty(), "q2 也该收到")
        check("stats 反映订阅数", small.stats()["bots"] == 1, str(small.stats()))

    run_db(run())


# ---------------------------------------------------------------- 2) 接口契约


class StreamReader:
    """后台线程读 SSE，把 data 行解析成 dict 丢进队列。"""

    def __init__(self, url: str, headers: dict | None = None) -> None:
        self.url = url
        self.headers = headers or {}
        self.events: list[dict] = []
        self.raw: list[str] = []
        self.status = None
        self.closed = threading.Event()
        self._stop = threading.Event()
        #: stop() 要真正断开连接；只置标志位的话线程会一直卡在 iter_lines 里
        self._client = None
        self._resp = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "StreamReader":
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            with httpx.Client(timeout=30) as c:
                self._client = c
                with c.stream("GET", self.url, headers=self.headers) as r:
                    self._resp = r
                    self.status = r.status_code
                    for line in r.iter_lines():
                        if self._stop.is_set():
                            break
                        self.raw.append(line)
                        if line.startswith("data: "):
                            try:
                                self.events.append(json.loads(line[6:]))
                            except ValueError:
                                pass
        except Exception as exc:  # noqa: BLE001 - 关连接时正常抛
            self.raw.append(f"[closed] {exc}")
        finally:
            self.closed.set()

    def stop(self) -> None:
        """停掉读线程：先把连接关掉。

        只置标志位是不够的——线程卡在 ``iter_lines()`` 里等下一行，
        要等心跳（默认 15 秒）才有机会看到标志，看起来就像「断开后没退出」。
        关掉响应会让 iter_lines 立刻抛错，线程随即结束。
        """
        self._stop.set()
        for closer in (self._resp, self._client):
            try:
                if closer is not None:
                    closer.close()
            except Exception:  # noqa: BLE001 - 关连接时抛错属正常
                pass

    def wait_for(self, predicate, timeout: float = 8.0) -> dict | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for ev in list(self.events):
                if predicate(ev):
                    return ev
            time.sleep(0.1)
        return None


def push(client: httpx.Client, appid: str, payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    sig = Ed25519Signer(SECRET).sign_push(ts, raw)
    client.post(
        f"/api/v1/cb/{appid}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Signature-Ed25519": sig,
            "X-Signature-Timestamp": ts,
        },
    )


def group_event(content: str) -> dict:
    return {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": {
            "id": f"msg-{uuid.uuid4().hex[:10]}",
            "content": content,
            "group_openid": GROUP,
            "author": {"username": "SSE 测试员", "member_openid": "M1"},
        },
    }


def c2c_event(content: str) -> dict:
    return {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "C2C_MESSAGE_CREATE",
        "d": {
            "id": f"c2c-{uuid.uuid4().hex[:10]}",
            "content": content,
            "author": {"username": "SSE 私聊", "user_openid": C2C},
        },
    }


# ---------------------------------------------------------------- 3) 端到端


def main() -> int:
    bus_unit()

    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("2) 准备账号与机器人")
    username = f"sse_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = (r.json() or {}).get("access_token", "")
    headers = {"Authorization": f"Bearer {token}"}

    appid = f"1071{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "SSE 测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text[:200])
    bot_id = r.json()["bot"]["id"]

    print("3) 接口契约")
    r = client.get("/api/v1/chat/stream", params={"bot_id": bot_id, "scene": "all"})
    check("没有 token 被拒（401/422）", r.status_code in (401, 422), str(r.status_code))

    other = f"other_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    other_token = (r.json() or {}).get("access_token", "")
    r = client.get(
        "/api/v1/chat/stream",
        params={"bot_id": bot_id, "scene": "all", "token": other_token},
    )
    check("别人的机器人看不到流（404）", r.status_code == 404, str(r.status_code))

    print("4) 连上就有 ready")
    reader = StreamReader(
        f"{BASE}/api/v1/chat/stream?bot_id={bot_id}&scene=all&token={token}"
    ).start()
    for _ in range(50):
        if reader.status is not None:
            break
        time.sleep(0.1)
    check("SSE 200", reader.status == 200, str(reader.status))
    ready = reader.wait_for(lambda e: "bot_id" in e and "kind" not in e, timeout=5)
    check("收到 ready 帧", ready is not None and ready.get("bot_id") == bot_id, str(reader.raw[:4]))

    print("5) 推一条群消息 → 流里出现 inbound")
    push(client, appid, group_event("SSE 群里的一句话"))
    ev = reader.wait_for(
        lambda e: e.get("kind") == "inbound" and "SSE 群里的一句话" in (e.get("content") or ""),
        timeout=10,
    )
    check("收到 inbound 帧", ev is not None, str(reader.events[-3:]))
    if ev:
        check("带场景", ev.get("scene") == "group", str(ev.get("scene")))
        check("带会话标识", ev.get("target") == GROUP, str(ev.get("target")))
        check("带发送者", ev.get("author") == "SSE 测试员", str(ev.get("author")))
        check("带事件类型", ev.get("event_type") == "GROUP_AT_MESSAGE_CREATE", str(ev.get("event_type")))
    reader.stop()

    print("6) 场景筛选：只订 c2c 时，群消息不该打扰")
    only_c2c = StreamReader(
        f"{BASE}/api/v1/chat/stream?bot_id={bot_id}&scene=c2c&token={token}"
    ).start()
    for _ in range(50):
        if only_c2c.status is not None:
            break
        time.sleep(0.1)
    only_c2c.wait_for(lambda e: "bot_id" in e and "kind" not in e, timeout=5)

    push(client, appid, group_event("群消息打扰测试"))
    time.sleep(2.0)
    check(
        "群消息没有混进 c2c 流",
        not any("群消息打扰测试" in (e.get("content") or "") for e in only_c2c.events),
        str(only_c2c.events[-3:]),
    )

    push(client, appid, c2c_event("私聊进来的一句话"))
    ev = only_c2c.wait_for(
        lambda e: e.get("kind") == "inbound" and "私聊进来的一句话" in (e.get("content") or ""),
        timeout=10,
    )
    check("单聊消息正常到达", ev is not None, str(only_c2c.events[-3:]))
    if ev:
        check("筛选流里场景是 c2c", ev.get("scene") == "c2c", str(ev.get("scene")))
    only_c2c.stop()

    print("7) 断连清理")
    stream_a = StreamReader(
        f"{BASE}/api/v1/chat/stream?bot_id={bot_id}&scene=all&token={token}"
    ).start()
    time.sleep(1.0)
    stream_a.stop()
    time.sleep(1.5)
    check("客户端断开后线程结束", stream_a.closed.wait(timeout=8), "读线程没退出")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
