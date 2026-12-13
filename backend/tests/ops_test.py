"""批次 A（P0）测试：欢迎语、消息尾巴、发送日志、全局敏感词。

用自签 Ed25519 推送模拟 QQ，端到端验证管线里这四项是否真的生效。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/ops_test.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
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
        print(f"  [FAIL] {name} {extra[:300]}")


async def promote(username: str) -> None:
    from sqlalchemy import select

    from app.db.base import AsyncSessionLocal
    from app.models.user import User, UserRole

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if row is not None:
            row.role = UserRole.ADMIN
            await session.commit()


def wait_processed(client: httpx.Client, headers: dict, bot_id: int, rounds: int = 25) -> list:
    """等到最新事件不再是 received。

    注意要带 ``only_message=false``：欢迎语触发的是 GROUP_ADD_ROBOT，
    不带这个参数会被「只看消息事件」过滤掉，看起来像没处理。
    """
    rows: list = []
    for _ in range(rounds):
        time.sleep(1.0)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 5, "only_message": "false"},
        )
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        if rows and rows[0]["status"] not in ("received",):
            return rows
    return rows


def push(client: httpx.Client, appid: str, event_type: str, data: dict) -> int:
    """伪造一条 QQ 推送，返回 HTTP 状态码。"""
    payload = {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": event_type,
        "d": data,
    }
    raw = json.dumps(payload, ensure_ascii=False).encode()
    ts = str(int(time.time()))
    sig = Ed25519Signer(SECRET).sign_push(ts, raw)
    r = client.post(
        f"/api/v1/cb/{appid}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Signature-Ed25519": sig,
            "X-Signature-Timestamp": ts,
        },
    )
    return r.status_code


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 准备账号、机器人")
    user_name = f"ops_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": user_name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": user_name, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    # 提权，后面要用管理员接口管全局词
    run_db(promote(user_name))
    r = client.post("/api/v1/auth/login", json={"username": user_name, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    appid = f"1060{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "ops 测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    # ------------------------------------------------------------ 欢迎语
    print("1) 欢迎语")
    r = client.get("/api/v1/ops/welcome", headers=headers, params={"bot_id": bot_id})
    check("初始为空", r.status_code == 200 and r.json() == [], r.text[:200])

    r = client.post(
        "/api/v1/ops/welcome",
        json={
            "bot_id": bot_id,
            "name": "入群欢迎",
            "content": "欢迎新群！发送「帮助」查看功能",
            "kind": "text",
            "trigger_events": ["GROUP_ADD_ROBOT"],
            "enabled": True,
        },
        headers=headers,
    )
    check("创建欢迎语", r.status_code == 201, r.text)
    welcome_id = r.json().get("id") if r.status_code == 201 else None
    if welcome_id:
        r = client.patch(
            f"/api/v1/ops/welcome/{welcome_id}",
            json={"content": "欢迎新群！发送「帮助」查看功能 🎉"},
            headers=headers,
        )
        check("修改欢迎语", r.status_code == 200, r.text)

    # 推送 GROUP_ADD_ROBOT
    status = push(client, appid, "GROUP_ADD_ROBOT", {
        "group_openid": "GROUP_OPS_TEST",
        "op_member_openid": "MEMBER_OPS",
        "timestamp": "2026-12-12T06:00:00Z",
    })
    check("推送入群事件被接受", status == 200, str(status))

    rows = wait_processed(client, headers, bot_id)
    latest = rows[0] if rows else {}
    check("入群事件已处理", latest.get("status") in ("processed", "failed"), str(latest.get("status")))
    check("命中来源为 welcome", latest.get("source") == "welcome", str(latest.get("source")))
    check(
        "回复内容是欢迎语（含尾巴前）",
        "欢迎新群" in (latest.get("reply_summary") or ""),
        str(latest.get("reply_summary")),
    )

    # ------------------------------------------------------------ 消息尾巴
    print("2) 消息尾巴")
    r = client.get("/api/v1/ops/tail", headers=headers, params={"bot_id": bot_id})
    check("尾巴默认关闭", r.status_code == 200 and r.json().get("enabled") is False, r.text[:200])

    r = client.put(
        "/api/v1/ops/tail",
        json={"content": "—— 由平台托管", "position": "append", "enabled": True},
        headers=headers,
        params={"bot_id": bot_id},
    )
    check("保存尾巴", r.status_code == 200 and r.json()["enabled"] is True, r.text)

    # 建一条快捷回复，推一条消息，看尾巴有没有拼上
    r = client.post(
        "/api/v1/keywords/replies",
        json={
            "bot_id": bot_id,
            "keyword": "帮助",
            "reply": "可用命令：帮助 / 签到",
            "match_type": "exact",
            "enabled": True,
        },
        headers=headers,
    )
    check("建快捷回复", r.status_code == 201, r.text)

    status = push(client, appid, "GROUP_AT_MESSAGE_CREATE", {
        "id": f"msg-{uuid.uuid4().hex[:10]}",
        "content": "帮助",
        "group_openid": "GROUP_OPS_TEST",
        "author": {"username": "测试用户", "member_openid": "MEMBER_OPS"},
    })
    check("推送群消息被接受", status == 200, str(status))

    rows = wait_processed(client, headers, bot_id)
    latest = rows[0] if rows else {}
    summary = latest.get("reply_summary") or ""
    check("命中快捷回复", latest.get("source") == "quick_reply", str(latest.get("source")))
    check("回复里带了尾巴", "由平台托管" in summary, summary)

    # ------------------------------------------------------------ 发送日志
    print("3) 发送日志")
    r = client.get("/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id})
    body = r.json() if r.status_code == 200 else {}
    check("日志列表结构", r.status_code == 200 and "items" in body, r.text[:200])
    check("至少两条发送记录", body.get("total", 0) >= 2, str(body.get("total")))
    check("有 success / failed 汇总", "success" in body and "failed" in body, list(body)[:6])

    items = body.get("items") or []
    if items:
        first = items[0]
        check("日志含场景与目标", first.get("scene") == "group" and first.get("target"), str(first))
        check("日志含 msg_type", "msg_type" in first, str(first))
        check(
            "日志记录了尾巴后的内容",
            any("由平台托管" in (i.get("content") or "") for i in items),
            str([(i.get("content") or "")[:20] for i in items[:3]]),
        )
        check("失败的记录了错误", any(i["status"] == "failed" and i.get("error") for i in items),
              str([(i["status"], i.get("error_code")) for i in items[:3]]))

    r = client.get(
        "/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id, "status": "failed"}
    )
    check("按状态筛选", r.status_code == 200 and all(
        i["status"] == "failed" for i in r.json().get("items", [])), r.text[:200])

    # ------------------------------------------------------------ 全局敏感词
    print("4) 平台级敏感词")
    r = client.post(
        "/api/v1/admin/global-filters",
        json={"word": "平台违禁词", "action": "block", "note": "测试"},
        headers=headers,
    )
    check("管理员创建全局词", r.status_code == 201, r.text)
    gf_id = r.json().get("id") if r.status_code == 201 else None

    status = push(client, appid, "GROUP_AT_MESSAGE_CREATE", {
        "id": f"msg-{uuid.uuid4().hex[:10]}",
        "content": "这里有平台违禁词",
        "group_openid": "GROUP_OPS_TEST",
        "author": {"username": "测试用户", "member_openid": "MEMBER_OPS"},
    })
    check("推送含违禁词消息", status == 200, str(status))

    rows = wait_processed(client, headers, bot_id)
    latest = rows[0] if rows else {}
    check("被平台拦截（blocked）", latest.get("status") == "blocked", str(latest.get("status")))

    r = client.get("/api/v1/admin/global-filters", headers=headers)
    check("全局词列表", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])

    r = client.post(
        "/api/v1/admin/global-filters",
        json={"word": "替换词", "action": "replace", "replacement": "***"},
        headers=headers,
    )
    check("创建替换型全局词", r.status_code == 201, r.text)
    gf2_id = r.json().get("id") if r.status_code == 201 else None

    r = client.post(
        "/api/v1/admin/global-filters",
        json={"word": "缺替换", "action": "replace"},
        headers=headers,
    )
    check("替换型缺文本被拒 400", r.status_code == 400, r.text[:200])

    # 普通用户不能管全局词
    other = f"plain_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    plain_headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    r = client.get("/api/v1/admin/global-filters", headers=plain_headers)
    check("普通用户被拒 403", r.status_code == 403, r.text[:200])

    print("5) 清理")
    for gid in (gf_id, gf2_id):
        if gid:
            client.delete(f"/api/v1/admin/global-filters/{gid}", headers=headers)
    if welcome_id:
        r = client.delete(f"/api/v1/ops/welcome/{welcome_id}", headers=headers)
        check("删除欢迎语", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
