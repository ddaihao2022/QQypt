"""端到端冒烟测试。

不依赖真实 QQ 账号，用「自签 Ed25519 推送」模拟 QQ 平台，验证：
    注册 → 登录 → 绑定机器人 → 回调校验(op=13) → 消息入库 → 快捷回复命中 → 回复尝试

回复那一步会因为 appid 是假的而失败，这是预期的：`bot_events.status=failed`
且 `error` 里有 QQ 返回的错误，说明管线确实走到了「发送」这一层。

用法（在 backend 目录）：
    python tests/smoke_test.py
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
# 每次跑用不同 AppID，避免和上一轮残留数据冲突
APPID = f"1020{uuid.uuid4().hex[:10]}"
SECRET = "S" * 32          # 32 字节，Ed25519 才能派生
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra}")


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)
    username = f"smoke_{uuid.uuid4().hex[:8]}"

    print("1) 注册")
    r = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    check("注册返回 201", r.status_code == 201, r.text[:200])
    if r.status_code != 201:
        return 1

    print("2) 登录")
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    check("登录返回 200", r.status_code == 200, r.text[:200])
    token = (r.json() or {}).get("access_token", "")
    check("拿到 access_token", bool(token))
    headers = {"Authorization": f"Bearer {token}"}

    print("3) 绑定机器人（skip_verify，跳过真实 QQ 校验）")
    r = client.post(
        "/api/v1/bots",
        json={"appid": APPID, "secret": SECRET, "remark": "冒烟测试机", "skip_verify": True},
        headers=headers,
    )
    check("绑定返回 201", r.status_code == 201, r.text[:300])
    if r.status_code != 201:
        print(r.text)
        return 1
    bind = r.json()
    bot_id = bind["bot"]["id"]
    callback_url = bind["callback_url"]
    check("回调地址含 appid", APPID in callback_url, callback_url)
    check("密钥已脱敏", "S" * 20 not in json.dumps(bind, ensure_ascii=False),
          bind["bot"].get("secret_masked", ""))
    check("绑定时不传通道默认 webhook", bind["bot"].get("transport") == "webhook",
          str(bind["bot"].get("transport")))

    # 绑定时就能选 WS：要自动补默认能力位，否则网关 online 但收不到消息
    r = client.post(
        "/api/v1/bots",
        json={
            "appid": f"1020{uuid.uuid4().hex[:10]}",
            "secret": SECRET,
            "remark": "WS 绑定测试",
            "skip_verify": True,
            "transport": "websocket",
        },
        headers=headers,
    )
    check("带 transport=websocket 绑定 201", r.status_code == 201, r.text[:200])
    if r.status_code == 201:
        ws_bot = r.json()["bot"]
        check("绑定时选的通道被保存", ws_bot.get("transport") == "websocket",
              str(ws_bot.get("transport")))
        check("WS 默认带上了群消息能力位",
              bool((ws_bot.get("ws_intents") or 0) & (1 << 25)),
              str(ws_bot.get("ws_intents")))
        client.delete(f"/api/v1/bots/{ws_bot['id']}", headers=headers)

    print("4) 回调地址校验 op=13")
    signer = Ed25519Signer(SECRET)
    plain_token = "Arq0D5A61EgUu4OxUvOp"
    event_ts = str(int(time.time()))
    r = client.post(
        f"/api/v1/cb/{APPID}",
        json={"op": 13, "d": {"plain_token": plain_token, "event_ts": event_ts}},
    )
    check("op=13 返回 200", r.status_code == 200, r.text[:200])
    body = r.json()
    check("回传 plain_token", body.get("plain_token") == plain_token, str(body))
    # 用公钥独立验证：等价于 QQ 侧的校验行为
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    pub = Ed25519PrivateKey.from_private_bytes(SECRET.encode()).public_key()
    try:
        pub.verify(bytes.fromhex(body.get("signature", "")), f"{event_ts}{plain_token}".encode())
        check("签名可被公钥验证通过", True)
    except Exception as exc:  # noqa: BLE001
        check("签名可被公钥验证通过", False, str(exc))

    print("5) 建一条快捷回复")
    r = client.post(
        "/api/v1/keywords/replies",
        json={"keyword": "hello", "reply": "你好呀，我是冒烟测试机器人", "match_type": "exact",
              "priority": 10, "enabled": True, "bot_id": bot_id},
        headers=headers,
    )
    check("快捷回复创建成功", r.status_code in (200, 201), r.text[:300])

    print("6) 伪造一条 QQ 群消息推送（带合法签名）")
    payload = {
        "id": f"msg-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": {
            "id": f"msg-{uuid.uuid4().hex[:12]}",
            "content": " hello ",
            "group_openid": "GROUP_OPENID_TEST",
            "author": {"username": "测试用户", "member_openid": "MEMBER_TEST"},
            "timestamp": "2026-12-12T05:00:00Z",
        },
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    sig = signer._private.sign(ts.encode() + raw).hex()
    r = client.post(
        f"/api/v1/cb/{APPID}",
        content=raw,
        headers={"Content-Type": "application/json",
                 "X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts},
    )
    check("推送被接受（200）", r.status_code == 200, r.text[:200])

    print("7) 拒绝错误签名")
    bad_payload = dict(payload)
    bad_payload["id"] = f"msg-{uuid.uuid4().hex[:12]}"
    raw2 = json.dumps(bad_payload, ensure_ascii=False).encode()
    r = client.post(
        f"/api/v1/cb/{APPID}",
        content=raw2,
        headers={"Content-Type": "application/json",
                 "X-Signature-Ed25519": "00" * 64, "X-Signature-Timestamp": ts},
    )
    check("错误签名被拒（401）", r.status_code == 401, r.text[:200])

    print("8) 等待后台处理（假凭据会去请求 QQ 拿 token，需要等它超时）")
    waited = 0.0
    latest_status = "received"
    while waited < 25:
        time.sleep(1.0)
        waited += 1.0
        r = client.get(f"/api/v1/bots/{bot_id}/events", headers=headers)
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        if rows:
            latest_status = rows[0]["status"]
            if latest_status != "received":
                break

    print("9) 查看消息记录")
    r = client.get(f"/api/v1/bots/{bot_id}/events", headers=headers)
    check("事件列表 200", r.status_code == 200, r.text[:200])
    events = (r.json() or {}).get("events", [])
    check("至少一条事件", len(events) >= 1, str(len(events)))
    if events:
        e = events[0]
        print(f"     最新事件：status={e['status']} source={e['source']} "
              f"reply={e.get('reply_summary')} error={(e.get('error') or '')[:80]}")
        check("已被分发处理（processed 或 failed 都算跑通）",
              e["status"] in ("processed", "failed"), e["status"])
        check("命中了快捷回复层", e["source"] == "quick_reply", str(e["source"]))

    print("10) 幂等：重复推送同一事件")
    r = client.post(
        f"/api/v1/cb/{APPID}",
        content=raw,
        headers={"Content-Type": "application/json",
                 "X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts},
    )
    check("重复推送仍 200（平台重试不报错）", r.status_code == 200, r.text[:200])

    print("11) 事件目录（全量事件与 intents）")
    r = client.get("/api/v1/events/catalog")
    check("事件目录 200", r.status_code == 200, r.text[:200])
    catalog_body = r.json() if r.status_code == 200 else {}
    events_total = catalog_body.get("total", 0)
    check("事件数量 >= 40", events_total >= 40, str(events_total))
    types = {e["type"] for e in catalog_body.get("events", [])}
    for must in ("GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE", "GROUP_JOIN_REQUEST",
                 "INTERACTION_CREATE", "GROUP_MEMBER_ADD", "GROUP_MESSAGE_CREATE"):
        check(f"包含事件 {must}", must in types)

    r = client.get("/api/v1/events/intents")
    check("intents 选项 200", r.status_code == 200, r.text[:200])
    if r.status_code == 200:
        names = {o["name"] for o in r.json().get("options", [])}
        check("包含 group_member_event 能力位", "group_member_event" in names, str(names))

    print("12) 接入通道状态")
    r = client.get(f"/api/v1/bots/{bot_id}/gateway", headers=headers)
    check("网关状态 200", r.status_code == 200, r.text[:300])
    if r.status_code == 200:
        gw = r.json()
        check("默认走 webhook", gw.get("transport") == "webhook", str(gw.get("transport")))
        check("回调端口合规检查有结果", "callback_port_ok" in gw)

    print("13) 切换到 WebSocket（假凭据会连不上，但不该 500）")
    r = client.patch(
        f"/api/v1/bots/{bot_id}/transport",
        json={"transport": "websocket", "intents": ["group_and_c2c"], "auto_start": False},
        headers=headers,
    )
    check("切换通道返回 200", r.status_code == 200, r.text[:300])
    if r.status_code == 200:
        check("通道已改为 websocket", r.json().get("transport") == "websocket")
        check("intents 已计算", (r.json().get("intents") or 0) > 0, str(r.json().get("intents")))

    r = client.post(f"/api/v1/bots/{bot_id}/gateway/stop", headers=headers)
    check("停止网关 200", r.status_code == 200, r.text[:200])

    print("14) 事件订阅配置")
    r = client.put(
        f"/api/v1/bots/{bot_id}/subscriptions",
        json={"events": ["GROUP_AT_MESSAGE_CREATE", "GROUP_JOIN_REQUEST"]},
        headers=headers,
    )
    check("设置订阅 200", r.status_code == 200, r.text[:300])
    r = client.put(
        f"/api/v1/bots/{bot_id}/subscriptions",
        json={"events": ["NOT_A_REAL_EVENT"]},
        headers=headers,
    )
    check("非法事件名被拒（400）", r.status_code == 400, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
