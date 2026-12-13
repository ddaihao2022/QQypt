"""全流程端到端测试：从绑定到收发，一条链路跑完。

覆盖：
    绑定 → 配置（快捷回复 / 插件 / 欢迎语 / 平台敏感词 / 定时消息 / 消息尾巴）
         → 推 5 类真实格式的回调（含 Ed25519 签名）
         → 断言每一层的处理结果、发送日志、会话聚合、配额统计

两种模式：

    # 1) 自签凭据（默认）：验证平台内部链路，只有"真的发给 QQ"会失败
    python tests/e2e_full_test.py

    # 2) 真实凭据：额外验证 QQ 侧的凭据校验与网关
    python tests/e2e_full_test.py --appid 102xxxxxx --secret xxxxxxxx

真实凭据模式下如果 token 接口报错，脚本会把 QQ 返回的原始错误码打出来，
不会只说一句"失败了"。
"""
from __future__ import annotations
import os

import argparse
import io
import json
import sys
import time
import uuid
import zipfile
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

BASE = "http://127.0.0.1:8000"
GROUP = "GROUP_E2E"
MEMBER = "MEMBER_E2E"
C2C_USER = "USER_E2E"

ok_count = 0
fail_count = 0
notes: list[str] = []


def check(name: str, cond: bool, extra: object = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {str(extra)[:300]}")


def note(text: str) -> None:
    notes.append(text)
    print(f"  [note] {text}")


# ---------------------------------------------------------------- 推送


def make_push(secret: str):
    from app.services.qq_api import Ed25519Signer

    signer = Ed25519Signer(secret)

    def push(client: httpx.Client, appid: str, event_type: str, data: dict) -> str:
        event_id = f"evt-{uuid.uuid4().hex[:12]}"
        payload = {"id": event_id, "op": 0, "t": event_type, "d": data}
        raw = json.dumps(payload, ensure_ascii=False).encode()
        ts = str(int(time.time()))
        sig = signer.sign_push(ts, raw)
        client.post(
            f"/api/v1/cb/{appid}",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Signature-Ed25519": sig,
                "X-Signature-Timestamp": ts,
            },
        )
        return event_id

    return push


def group_msg(content: str) -> dict:
    return {
        "id": f"msg-{uuid.uuid4().hex[:10]}",
        "content": content,
        "group_openid": GROUP,
        "author": {"username": "测试用户", "member_openid": MEMBER},
    }


def c2c_msg(content: str) -> dict:
    return {
        "id": f"msg-{uuid.uuid4().hex[:10]}",
        "content": content,
        "author": {"user_openid": C2C_USER, "username": "单聊用户"},
    }


def build_plugin_zip(slug: str) -> bytes:
    """用 SDK 写一个最小插件，打进 zip。"""
    manifest = {
        "id": slug,
        "name": "E2E 插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "description": "全流程测试用",
        "triggers": {"commands": ["/ping", "/e2e"]},
    }
    main_py = (
        "from ypt_plugin import Plugin, text\n"
        "\n"
        "app = Plugin(name='E2E 插件')\n"
        "\n"
        "@app.on_command('/ping')\n"
        "def ping(msg, ctx):\n"
        "    return text('pong-from-plugin')\n"
        "\n"
        "@app.on_command('/e2e')\n"
        "def e2e(msg, ctx):\n"
        "    return text('插件收到：' + msg.args_after('/e2e'))\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    app.run()\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", main_py)
    return buf.getvalue()


def wait_settled(client, headers, bot_id, expect_at_least: int, rounds: int = 30) -> list:
    """等事件处理完（status 不再是 received）。"""
    rows: list = []
    for _ in range(rounds):
        time.sleep(1.0)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 30, "only_message": "false"},
        )
        rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
        settled = [e for e in rows if e.get("status") not in ("received",)]
        if len(settled) >= expect_at_least:
            return rows
    return rows


def find_event(rows: list, keyword: str) -> dict | None:
    for e in rows:
        if keyword in (e.get("content") or ""):
            return e
    return None


# ---------------------------------------------------------------- 主流程


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--appid", default="", help="真实 AppID（可选）")
    parser.add_argument("--secret", default="", help="真实 AppSecret（可选）")
    parser.add_argument("--keep", action="store_true", help="保留测试数据，便于在界面上看")
    args = parser.parse_args()

    client = httpx.Client(base_url=BASE, timeout=45.0)

    # ============================================================ 0. 真实凭据
    if args.appid and args.secret:
        print("0) 真实凭据校验（直接打 QQ 接口）")
        try:
            r = httpx.post(
                "https://api.bot.qq.com/app/getAppAccessToken",
                json={"appId": args.appid, "clientSecret": args.secret},
                timeout=20,
            )
            body = r.json() if r.content else {}
            if body.get("access_token"):
                check("QQ 侧凭据有效", True)
                note(f"token 有效期 {body.get('expires_in')} 秒")
            else:
                check("QQ 侧凭据有效", False, f"HTTP {r.status_code} {r.text[:200]}")
                note(f"QQ 返回原始错误：code={body.get('code')} message={body.get('message')}")
        except Exception as exc:  # noqa: BLE001
            check("QQ 侧凭据有效", False, f"网络异常 {exc}")

        print("   平台绑定（走 verify_credentials）")
        r = client.post("/api/v1/auth/login", json={"username": os.environ.get("YPT_ADMIN_USER", "daiyu"), "password": os.environ.get("YPT_ADMIN_PASS", "ddaihao2022")})
        h = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
        r = client.post(
            "/api/v1/bots",
            json={"appid": args.appid, "secret": args.secret, "remark": "真实凭据"},
            headers=h,
        )
        if r.status_code == 201:
            check("平台绑定真实机器人成功", True)
            real_bot_id = r.json()["bot"]["id"]
            bot_info = r.json().get("bot") or {}
            note(f"机器人名称={bot_info.get('name')} 头像={bool(bot_info.get('avatar'))}")
        else:
            check("平台绑定真实机器人成功", False, r.text[:300])
            note(f"平台翻译后的错误：{r.text[:300]}")
            real_bot_id = None

        if real_bot_id and r.status_code == 201:
            print("   切到 WebSocket 并拉起网关")
            r = client.patch(
                f"/api/v1/bots/{real_bot_id}/transport",
                json={"transport": "websocket"},
                headers=h,
            )
            check("切换通道为 websocket", r.status_code == 200, r.text[:200])
            r = client.post(f"/api/v1/bots/{real_bot_id}/gateway/start", headers=h)
            check("启动网关", r.status_code == 200, r.text[:200])
            time.sleep(8)
            r = client.get(f"/api/v1/bots/{real_bot_id}/gateway", headers=h)
            st = r.json() if r.status_code == 200 else {}
            check("网关状态可读", r.status_code == 200, r.text[:200])
            note(f"ws_status={st.get('status')} 错误={st.get('last_error')}")
            if st.get("status") in ("connected", "ready", "online"):
                check("网关已连上 QQ", True)
            else:
                check("网关已连上 QQ", False, str(st)[:200])
            if not args.keep:
                client.post(f"/api/v1/bots/{real_bot_id}/gateway/stop", headers=h)
                client.delete(f"/api/v1/bots/{real_bot_id}", headers=h)

    # ============================================================ 1. 准备
    print("1) 注册、绑定（自签凭据，用于验证平台内部链路）")
    username = f"e2e_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": "Passw0rd!2026"})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": "Passw0rd!2026"})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    secret = "S" * 32
    appid = f"1130{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": secret, "skip_verify": True, "remark": "E2E"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]
    push = make_push(secret)

    print("2) 配置管线各层")
    # 快捷回复（match_type 的合法值是 exact/fuzzy/prefix/suffix/regex/at_only）
    r = client.post(
        "/api/v1/keywords/replies",
        json={
            "bot_id": bot_id,
            "keyword": "你好",
            "reply": "你好呀，我是测试机器人",
            "match_type": "fuzzy",
            "scene": "all",
        },
        headers=headers,
    )
    check("配置快捷回复", r.status_code == 201, r.text)

    # 消息尾巴（bot_id 走 query，body 只放内容）
    r = client.put(
        "/api/v1/ops/tail",
        params={"bot_id": bot_id},
        json={"content": "—— 由平台托管", "position": "append", "enabled": True},
        headers=headers,
    )
    check("配置消息尾巴", r.status_code in (200, 201), r.text)

    # 欢迎语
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
    check("配置欢迎语", r.status_code == 201, r.text)

    # 插件
    slug = f"e2e-plugin-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_plugin_zip(slug), "application/zip")},
        headers=headers,
    )
    check("上传插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None
    if plugin_id:
        r = client.post(
            "/api/v1/plugins/install",
            json={"bot_id": bot_id, "plugin_id": plugin_id},
            headers=headers,
        )
        check("安装插件", r.status_code == 201, r.text)

    # 平台级敏感词（用超管账号）
    r = client.post("/api/v1/auth/login", json={"username": os.environ.get("YPT_ADMIN_USER", "daiyu"), "password": os.environ.get("YPT_ADMIN_PASS", "ddaihao2022")})
    admin_headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    blocked_word = f"违禁{uuid.uuid4().hex[:4]}"
    r = client.post(
        "/api/v1/admin/global-filters",
        json={"word": blocked_word, "action": "block", "note": "E2E 测试"},
        headers=admin_headers,
    )
    check("配置平台敏感词", r.status_code == 201, r.text)
    filter_id = r.json().get("id") if r.status_code == 201 else None

    # 定时消息
    r = client.post(
        "/api/v1/schedule",
        json={
            "bot_id": bot_id,
            "name": "E2E 定时",
            "content": "这是定时推送的内容",
            "kind": "text",
            "scene": "group",
            "target": GROUP,
            "schedule_type": "interval",
            "interval_minutes": 60,
        },
        headers=headers,
    )
    check("配置定时消息", r.status_code == 201, r.text)
    schedule_id = r.json().get("id") if r.status_code == 201 else None

    print("3) 推送 5 类回调（真实签名）")
    push(client, appid, "GROUP_AT_MESSAGE_CREATE", group_msg("你好，在吗"))
    push(client, appid, "GROUP_AT_MESSAGE_CREATE", group_msg("/ping"))
    push(client, appid, "GROUP_AT_MESSAGE_CREATE", group_msg("/e2e 插件参数"))
    push(client, appid, "GROUP_ADD_ROBOT", {"group_openid": GROUP, "op_member_openid": MEMBER})
    push(client, appid, "C2C_MESSAGE_CREATE", c2c_msg("单聊测试"))
    push(client, appid, "GROUP_AT_MESSAGE_CREATE", group_msg(f"这句话里有{blocked_word}"))

    rows = wait_settled(client, headers, bot_id, expect_at_least=6)
    check("6 条事件都落库", len([x for x in rows if x.get("status") != "received"]) >= 6,
          str(len(rows)))
    check("没有卡在 received 的事件",
          all(x.get("status") != "received" for x in rows),
          str([(x.get("event_type"), x.get("status")) for x in rows])[:300])

    print("4) 逐层验证结果")

    # 快捷回复
    e = find_event(rows, "你好，在吗")
    if e:
        check("快捷回复命中并送出", "你好呀" in (e.get("reply_summary") or ""), e.get("reply_summary"))
        check("来源标记为 quick_reply", e.get("source") == "quick_reply", e.get("source"))
    else:
        check("快捷回复事件存在", False, "没找到")

    # 插件（优先级：快捷回复只在命中关键词时生效，/ping 应走到插件）
    e = find_event(rows, "/ping")
    if e:
        check("插件回复到达", "pong-from-plugin" in (e.get("reply_summary") or ""),
              e.get("reply_summary"))
        check("来源标记为 plugin", e.get("source") == "plugin", e.get("source"))
    else:
        check("插件事件存在", False, "没找到")

    e = find_event(rows, "/e2e 插件参数")
    if e:
        check("插件能读到命令参数", "插件参数" in (e.get("reply_summary") or ""),
              e.get("reply_summary"))

    # 欢迎语
    e = next((x for x in rows if x.get("event_type") == "GROUP_ADD_ROBOT"), None)
    if e:
        check("入群事件被处理", e.get("status") != "received", e.get("status"))
        check("欢迎语命中", "欢迎新群" in (e.get("reply_summary") or ""), e.get("reply_summary"))
        check("来源标记为 welcome", e.get("source") == "welcome", e.get("source"))
    else:
        check("入群事件存在", False, "没找到")

    # 敏感词
    e = find_event(rows, blocked_word)
    if e:
        check("命中平台敏感词后被拦截",
              e.get("status") in ("filtered", "skipped") or not (e.get("reply_summary") or ""),
              f"status={e.get('status')} reply={e.get('reply_summary')}")

    # 单聊
    e = find_event(rows, "单聊测试")
    if e:
        check("单聊事件被处理", e.get("status") != "received", e.get("status"))

    print("5) 发送日志与会话聚合")
    r = client.get("/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id})
    logs = (r.json() or {}).get("items") or [] if r.status_code == 200 else []
    check("发送日志有记录", len(logs) >= 3, len(logs))
    if logs:
        failed = [x for x in logs if x.get("status") == "failed"]
        check("假凭据导致发送失败但留痕", len(failed) >= 1, f"{len(failed)} 条失败")
        if failed:
            note(f"发送失败原因示例：{failed[0].get('error')}")
        check("日志记录了被动/主动", any(x.get("passive") is not None for x in logs),
              str(logs[0])[:200])

    r = client.get("/api/v1/chat/conversations", headers=headers,
                   params={"bot_id": bot_id, "scene": "group"})
    convs = (r.json() or {}).get("items") or [] if r.status_code == 200 else []
    conv = next((c for c in convs if c["target"] == GROUP), None)
    check("会话聚合出现该群", conv is not None, str([c["target"] for c in convs]))
    if conv:
        check("会话消息数 >= 4", conv["message_count"] >= 4, conv["message_count"])

    r = client.get("/api/v1/chat/conversations", headers=headers,
                   params={"bot_id": bot_id, "scene": "c2c"})
    c2c_convs = (r.json() or {}).get("items") or [] if r.status_code == 200 else []
    check("单聊会话也聚合到了", any(c["target"] == C2C_USER for c in c2c_convs),
          str([c["target"] for c in c2c_convs]))

    print("6) 定时消息手动触发")
    if schedule_id:
        r = client.post(f"/api/v1/schedule/{schedule_id}/run", headers=headers)
        check("定时规则可手动执行", r.status_code == 200, r.text[:200])
        r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
        items = r.json() if r.status_code == 200 else []
        if isinstance(items, dict):
            items = items.get("items") or []
        sched = next((x for x in items if x.get("id") == schedule_id), None)
        check("执行次数已累加", sched is not None and (sched.get("run_count") or 0) >= 1,
              str(sched)[:200] if sched else "没找到")

    print("7) 配额与仪表盘")
    r = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers)
    quota = r.json() if r.status_code == 200 else {}
    check("配额接口可用", r.status_code == 200, r.text[:200])
    check("今日接收量已统计", (quota.get("today_received") or 0) >= 5, str(quota))

    r = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    dash = r.json() if r.status_code == 200 else {}
    check("管理后台仪表盘可读", r.status_code == 200, r.text[:200])
    check("仪表盘含四类统计",
          all(k in dash for k in ("users", "bots", "plugins", "events")), str(list(dash))[:200])
    check("用户统计非空", bool(dash.get("users")), str(dash.get("users"))[:200])

    print("8) 幂等：重复推同一条事件不应重复处理")
    dup_id = f"evt-dup-{uuid.uuid4().hex[:8]}"
    payload = {
        "id": dup_id,
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": group_msg("幂等测试"),
    }
    from app.services.qq_api import Ed25519Signer

    signer = Ed25519Signer(secret)
    for _ in range(2):
        raw = json.dumps(payload, ensure_ascii=False).encode()
        ts = str(int(time.time()))
        client.post(
            f"/api/v1/cb/{appid}",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Signature-Ed25519": signer.sign_push(ts, raw),
                "X-Signature-Timestamp": ts,
            },
        )
        time.sleep(0.5)
    time.sleep(3)
    r = client.get(
        f"/api/v1/bots/{bot_id}/events",
        headers=headers,
        params={"limit": 50, "only_message": "false"},
    )
    all_rows = (r.json() or {}).get("events", []) if r.status_code == 200 else []
    same = [x for x in all_rows if (x.get("content") or "") == "幂等测试"]
    check("同一 event_id 只入库一次", len(same) == 1, f"入库 {len(same)} 条")

    print("9) 清理")
    if not args.keep:
        if schedule_id:
            client.delete(f"/api/v1/schedule/{schedule_id}", headers=headers)
        if filter_id:
            client.delete(f"/api/v1/admin/global-filters/{filter_id}", headers=admin_headers)
        r = client.delete(f"/api/v1/bots/{bot_id}", headers=headers)
        check("清理测试机器人", r.status_code in (200, 204), r.text[:200])
    else:
        note("已保留测试数据，可在界面上查看")

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    if notes:
        print("附注：")
        for n in notes:
            print("  -", n)
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
