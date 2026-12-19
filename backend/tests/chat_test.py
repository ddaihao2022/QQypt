"""交互式会话测试。

验证：群聊与单聊在同一份会话列表里各自成型、能按场景筛选、名称取真实值（取不到才回退
openid 前缀）、线程按时间合并、能发消息并落发送日志、分页与越权。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/chat_test.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.qq_api import Ed25519Signer  # noqa: E402

# 默认打本机 8000；要拿别的实例（比如 8001 的测试实例）验证时用 YPT_BASE 覆盖
BASE = os.environ.get("YPT_BASE", "http://127.0.0.1:8000")
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"
GROUP = "GROUP_CHAT_TEST"
MEMBER = "MEMBER_CHAT_TEST"
C2C_OPENID = "USER_OPENID_CHAT_TEST"
C2C_NICK = "私聊用户"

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


def _push(client: httpx.Client, appid: str, payload: dict) -> str:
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
    return payload["d"]["id"]


def push(client: httpx.Client, appid: str, content: str) -> str:
    """群聊 @ 消息。"""
    msg_id = f"msg-{uuid.uuid4().hex[:10]}"
    return _push(client, appid, {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": {
            "id": msg_id,
            "content": content,
            "group_openid": GROUP,
            "author": {"username": "测试用户", "member_openid": MEMBER},
        },
    })


def push_c2c(client: httpx.Client, appid: str, content: str) -> str:
    """单聊消息：会话列表里必须与群聊分开、并且用对方昵称当标题。"""
    msg_id = f"c2c-{uuid.uuid4().hex[:10]}"
    return _push(client, appid, {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "C2C_MESSAGE_CREATE",
        "d": {
            "id": msg_id,
            "content": content,
            "author": {"username": C2C_NICK, "user_openid": C2C_OPENID},
        },
    })


def wait_events(client, headers, bot_id, expected=2, rounds=25) -> list:
    rows: list = []
    for _ in range(rounds):
        time.sleep(1.0)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 10, "only_message": "false"},
        )
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        settled = [x for x in rows if x["status"] not in ("received",)]
        if len(settled) >= expected:
            return settled
    return rows


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 准备")
    username = f"chat_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    appid = f"1070{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "会话测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    print("1) 推两条群消息 + 一条单聊消息")
    push(client, appid, "第一条消息")
    push(client, appid, "第二条消息")
    push_c2c(client, appid, "私聊第一条")
    rows = wait_events(client, headers, bot_id, expected=3)
    check("三条事件都落库", len([x for x in rows if x["status"] != "received"]) >= 3,
          str([x["status"] for x in rows]))

    print("2) 会话列表：群聊与单聊分开呈现")
    # 不传 scene 时默认 all：一个列表同时装群聊与单聊
    r = client.get("/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id})
    body = r.json() if r.status_code == 200 else {}
    check("会话列表 200（默认 scene=all）", r.status_code == 200 and body.get("scene") == "all",
          r.text[:200])
    items = body.get("items") or []
    conv = next((c for c in items if c["target"] == GROUP and c["scene"] == "group"), None)
    c2c = next((c for c in items if c["target"] == C2C_OPENID and c["scene"] == "c2c"), None)
    check("出现群聊会话且 scene=group", conv is not None, str([(c["scene"], c["target"]) for c in items]))
    check("出现单聊会话且 scene=c2c", c2c is not None, str([(c["scene"], c["target"]) for c in items]))
    if conv:
        check("群聊消息数 >= 2", conv["message_count"] >= 2, str(conv["message_count"]))
        # 假 AppID 取不到群名，必须回退成「群聊 + openid 前 8 位」，而不是拿某个成员昵称当标题
        check("群聊标题不再用成员昵称", conv["target_label"] != "测试用户", str(conv["target_label"]))
        check("群聊标题回退带群聊前缀", conv["target_label"].startswith("群聊"), str(conv["target_label"]))
        check("群聊 label_source=openid（假凭据取不到群名）",
              conv["label_source"] == "openid", str(conv.get("label_source")))
        check("最后一条消息摘要正确", "第二条" in (conv["last_message"] or ""),
              str(conv["last_message"]))
    if c2c:
        check("单聊标题用对方昵称", c2c["target_label"] == C2C_NICK, str(c2c["target_label"]))
        check("单聊 label_source=nickname", c2c["label_source"] == "nickname",
              str(c2c.get("label_source")))
        check("单聊摘要正确", "私聊第一条" in (c2c["last_message"] or ""), str(c2c["last_message"]))

    print("2b) 按场景筛选")
    r = client.get("/api/v1/chat/conversations", headers=headers,
                   params={"bot_id": bot_id, "scene": "c2c"})
    only_c2c = (r.json() or {}).get("items") or []
    check("scene=c2c 只回单聊", only_c2c and all(c["scene"] == "c2c" for c in only_c2c),
          str([(c["scene"], c["target"]) for c in only_c2c]))
    r = client.get("/api/v1/chat/conversations", headers=headers,
                   params={"bot_id": bot_id, "scene": "group"})
    only_group = (r.json() or {}).get("items") or []
    check("scene=group 只回群聊", only_group and all(c["scene"] == "group" for c in only_group),
          str([(c["scene"], c["target"]) for c in only_group]))

    print("3) 消息线程")
    r = client.get(
        "/api/v1/chat/messages",
        headers=headers,
        params={"bot_id": bot_id, "scene": "group", "target": GROUP, "limit": 50},
    )
    body = r.json() if r.status_code == 200 else {}
    msgs = body.get("items") or []
    check("线程 200", r.status_code == 200, r.text[:200])
    inbound = [m for m in msgs if m["direction"] == "in"]
    check("至少两条用户消息", len(inbound) >= 2, str(len(inbound)))
    check("按时间正序", msgs == sorted(msgs, key=lambda x: x["created_at"]), "顺序不对")
    if inbound:
        check("带 msg_id（可用于被动回复）", bool(inbound[-1].get("msg_id")), str(inbound[-1])[:200])
        check("带事件类型", inbound[-1].get("event_type") == "GROUP_AT_MESSAGE_CREATE",
              str(inbound[-1].get("event_type")))

    print("4) 发消息（主动推送，凭据是假的会失败但要留痕）")
    r = client.post(
        "/api/v1/chat/send",
        json={
            "bot_id": bot_id,
            "scene": "group",
            "target": GROUP,
            "content": "来自会话界面的一句话",
            "kind": "text",
        },
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("发送接口 200", r.status_code == 200, r.text[:200])
    check("返回 ok=false（假凭据）", body.get("ok") is False, str(body))
    check("返回了 log_id", bool(body.get("log_id")), str(body))
    check("带回错误原因", bool(body.get("error")), str(body))

    r = client.get(
        "/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id, "scene": "group"}
    )
    conv2 = next(
        (c for c in (r.json().get("items") or []) if c["target"] == GROUP), None
    )
    check("会话里多出一条发出记录", conv2 and conv2["message_count"] >= 3,
          str(conv2["message_count"]) if conv2 else "none")

    r = client.get(
        "/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id}
    )
    logs = r.json().get("items") or [] if r.status_code == 200 else []
    check("发送日志里有这条", any("会话界面" in (x.get("content") or "") for x in logs), str(len(logs)))

    print("4b) 智能回复：能主动就主动，不行就引用最近一条")
    # 该会话已经有入站消息，smart 应该先试主动、失败再试引用
    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP, "content": "智能模式"},
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("smart 默认生效", r.status_code == 200, r.text[:200])
    check("先试主动、再试引用", body.get("attempts") == ["active", "passive"], str(body.get("attempts")))
    check("失败时不谎报 passive", body.get("passive") is False, str(body.get("passive")))
    check("失败时不带 mode_used", body.get("mode_used") is None, str(body.get("mode_used")))

    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP, "content": "只主动",
              "mode": "active"},
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("mode=active 只试主动", body.get("attempts") == ["active"], str(body.get("attempts")))

    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP, "content": "只引用",
              "mode": "passive"},
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("mode=passive 只试引用", body.get("attempts") == ["passive"], str(body.get("attempts")))

    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "c2c", "target": "USER_NO_INBOUND_YET",
              "content": "无消息可引用", "mode": "passive"},
        headers=headers,
    )
    check("没有可引用消息时 passive 直接 400", r.status_code == 400, r.text[:160])

    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "c2c", "target": C2C_OPENID, "content": "私聊智能"},
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("单聊同样走智能模式", body.get("attempts") == ["active", "passive"],
          str(body.get("attempts")))

    print("5) 目标列表")
    r = client.get(
        "/api/v1/chat/targets", headers=headers, params={"bot_id": bot_id, "scene": "group"}
    )
    targets = r.json() if r.status_code == 200 else []
    check("目标列表含该群", any(t["target"] == GROUP for t in targets), r.text[:200])

    print("6) 分页")
    if len(msgs) >= 2:
        # 取最早那条的时间之前，应该查不到更新的；取中间那条应该能拿到更早的
        cutoff = msgs[-1]["created_at"]
        r = client.get(
            "/api/v1/chat/messages",
            headers=headers,
            params={
                "bot_id": bot_id,
                "scene": "group",
                "target": GROUP,
                "before_at": cutoff,
                "limit": 50,
            },
        )
        earlier = (r.json() or {}).get("items") or [] if r.status_code == 200 else []
        check("before_at 只回更早的", all(x["created_at"] < cutoff for x in earlier),
              str([x["created_at"] for x in earlier][:3]))

    print("6b) 已读游标：打开会话后红点归零，新消息再点亮")
    r = client.get("/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id})
    items = (r.json() or {}).get("items") or []
    conv = next((c for c in items if c["target"] == GROUP and c["scene"] == "group"), None)
    # 第一次拉列表时历史消息按「已读」起算，不然老会话一进来就顶着几十个假红点
    check("历史会话初始未读为 0", conv is not None and conv["unread_count"] == 0,
          str(conv.get("unread_count")) if conv else "none")

    push(client, appid, "未读一条")
    time.sleep(1.5)
    r = client.get("/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id})
    conv = next(
        (c for c in (r.json().get("items") or []) if c["target"] == GROUP and c["scene"] == "group"),
        None,
    )
    check("新消息进来后未读变 1", conv is not None and conv["unread_count"] == 1,
          str(conv["unread_count"]) if conv else "none")

    r = client.post(
        "/api/v1/chat/read",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP},
        headers=headers,
    )
    check("标记已读 200", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id})
    conv = next(
        (c for c in (r.json().get("items") or []) if c["target"] == GROUP and c["scene"] == "group"),
        None,
    )
    check("已读后未读归零", conv is not None and conv["unread_count"] == 0,
          str(conv["unread_count"]) if conv else "none")

    push_c2c(client, appid, "私聊未读")
    time.sleep(1.5)
    r = client.get("/api/v1/chat/conversations", headers=headers, params={"bot_id": bot_id})
    items = (r.json() or {}).get("items") or []
    g = next((c for c in items if c["target"] == GROUP and c["scene"] == "group"), None)
    c2 = next((c for c in items if c["target"] == C2C_OPENID and c["scene"] == "c2c"), None)
    check("已读按会话独立：群聊仍为 0", g is not None and g["unread_count"] == 0,
          str(g["unread_count"]) if g else "none")
    check("单聊自己点亮未读 1", c2 is not None and c2["unread_count"] == 1,
          str(c2["unread_count"]) if c2 else "none")

    print("7) 越权")
    other = f"other_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    oh = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    r = client.get(
        "/api/v1/chat/conversations", headers=oh, params={"bot_id": bot_id, "scene": "group"}
    )
    check("别人看不到该机器人会话（404）", r.status_code == 404, r.text[:200])
    r = client.post(
        "/api/v1/chat/send",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP, "content": "x"},
        headers=oh,
    )
    check("别人不能借它发消息（404）", r.status_code == 404, r.text[:200])
    r = client.post(
        "/api/v1/chat/read",
        json={"bot_id": bot_id, "scene": "group", "target": GROUP},
        headers=oh,
    )
    check("别人不能标记该机器人已读（404）", r.status_code == 404, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
