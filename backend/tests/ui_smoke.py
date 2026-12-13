"""前端联调冒烟：走 Vite dev server 的 /api 代理，验证「页面实际会打的接口」全都通。

这条路径等价于浏览器里的操作，能同时验证：
- Vite 代理配置正确
- 前端 API 层的路径与后端实际路由一致
- 后端返回结构满足页面渲染需要

前置：backend 在 8000，`node node_modules/vite/bin/vite.js --port 3000` 在 3000。

用法（在 backend 目录）：
    python tests/ui_smoke.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import httpx

# 提权那一步要直接读库，所以需要把 backend 加进 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

BASE = "http://127.0.0.1:3000"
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


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 前端入口")
    r = client.get("/")
    check("dev server 返回 index.html", r.status_code == 200 and "<div id=\"app\">" in r.text)
    r = client.get("/api/docs")
    check("代理到后端 docs", r.status_code == 200)

    print("1) 账号")
    username = f"ui_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    check("注册", r.status_code == 201, r.text)
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = (r.json() or {}).get("access_token", "")
    check("登录", bool(token), r.text)
    headers = {"Authorization": f"Bearer {token}"}

    r = client.get("/api/v1/auth/me", headers=headers)
    check("当前用户", r.status_code == 200 and r.json().get("username") == username, r.text)

    print("2) 机器人（BotList / AddBot / BotDetail 依赖）")
    appid = f"1040{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "联调机"},
        headers=headers,
    )
    check("绑定", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]
    check("返回回调地址", appid in (r.json().get("callback_url") or ""), r.text)

    r = client.get("/api/v1/bots", headers=headers)
    body = r.json()
    check("列表结构 {total, bots}", r.status_code == 200 and "bots" in body, r.text[:200])
    one = (body.get("bots") or [{}])[0]
    for field in ("transport", "ws_status", "callback_verified", "secret_masked", "quota"):
        check(f"列表项含 {field}", field in one, str(one)[:200])

    r = client.get(f"/api/v1/bots/{bot_id}", headers=headers)
    check("详情", r.status_code == 200, r.text[:200])
    r = client.get(f"/api/v1/bots/{bot_id}/quota", headers=headers)
    check("配额", r.status_code == 200 and "quota_remaining" in r.text, r.text[:200])
    r = client.get(f"/api/v1/bots/{bot_id}/gateway", headers=headers)
    check("网关状态", r.status_code == 200 and "callback_port_ok" in r.text, r.text[:200])

    print("3) 事件目录（事件订阅页依赖）")
    r = client.get("/api/v1/events/catalog")
    cat = r.json()
    check("事件目录", r.status_code == 200 and cat.get("total", 0) >= 40, str(cat.get("total")))
    r = client.get("/api/v1/events/intents")
    check("intents 选项", r.status_code == 200 and len(r.json().get("options", [])) >= 10,
          r.text[:200])

    r = client.get(f"/api/v1/bots/{bot_id}/subscriptions", headers=headers)
    check("订阅现状", r.status_code == 200 and "available" in r.text, r.text[:200])
    r = client.put(
        f"/api/v1/bots/{bot_id}/subscriptions",
        json={"events": ["GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE"]},
        headers=headers,
    )
    check("保存订阅", r.status_code == 200, r.text[:200])

    print("4) 快捷回复（KeywordList / KeywordFilter 依赖）")
    r = client.post(
        "/api/v1/keywords/replies",
        json={
            "bot_id": bot_id,
            "keyword": "你好",
            "reply": "**你好**呀",
            "match_type": "fuzzy",
            "reply_kind": "markdown",
            "extra_json": "{}",
            "priority": 10,
            "enabled": True,
        },
        headers=headers,
    )
    check("建规则", r.status_code == 201, r.text)
    r = client.get(f"/api/v1/keywords/replies?bot_id={bot_id}", headers=headers)
    check("规则列表", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])

    r = client.post(
        "/api/v1/keywords/test",
        json={"bot_id": bot_id, "text": "你好呀", "scene": "group"},
        headers=headers,
    )
    body = r.json() if r.status_code == 200 else {}
    check("规则测试命中", body.get("matched") is True, r.text[:300])
    check("测试返回 trace", isinstance(body.get("trace"), list) and len(body["trace"]) >= 1,
          str(body.get("trace"))[:200])

    r = client.post(
        "/api/v1/keywords/filters",
        json={"bot_id": bot_id, "word": "广告", "action": "replace", "replacement": "***"},
        headers=headers,
    )
    check("建敏感词", r.status_code == 201, r.text)
    r = client.get(f"/api/v1/keywords/filters?bot_id={bot_id}", headers=headers)
    check("敏感词列表", r.status_code == 200 and len(r.json()) >= 1, r.text[:200])

    print("5) 自定义 API 三通道")
    r = client.get("/api/v1/openapi/keys", headers=headers)
    check("密钥列表结构", r.status_code == 200 and "keys" in r.json(), r.text[:200])
    r = client.post(
        "/api/v1/openapi/keys", json={"name": "联调", "scopes": ["send"]}, headers=headers
    )
    check("建密钥", r.status_code == 201 and (r.json().get("key") or "").startswith("sk-"), r.text)

    r = client.get(f"/api/v1/webhook/forwards?bot_id={bot_id}", headers=headers)
    check("入站转发列表", r.status_code == 200, r.text[:200])
    r = client.post(
        f"/api/v1/webhook/forwards?bot_id={bot_id}",
        json={"target_url": "https://example.com/hook", "events": [], "enabled": True},
        headers=headers,
    )
    check("新建转发", r.status_code == 201, r.text)
    forward_id = r.json().get("id") if r.status_code == 201 else None

    r = client.get("/api/v1/functions/template", headers=headers)
    check("函数模板", r.status_code == 200 and "handle(ctx)" in r.text, r.text[:200])
    r = client.post(
        "/api/v1/functions",
        json={
            "bot_id": bot_id,
            "name": "联调函数",
            "code": "def handle(ctx):\n    return 'ok:' + ctx.get('content','')\n",
            "triggers": {"all_messages": False, "commands": ["/t"], "keywords": []},
            "config": {},
            "enabled": True,
            "priority": 0,
            "timeout_ms": 3000,
        },
        headers=headers,
    )
    check("建函数", r.status_code == 201, r.text)
    fn_id = r.json().get("id") if r.status_code == 201 else None
    if fn_id:
        r = client.post(
            f"/api/v1/functions/{fn_id}/run",
            json={"content": "abc", "scene": "group"},
            headers=headers,
        )
        check("运行函数", r.status_code == 200 and r.json().get("ok") is True, r.text[:300])

    print("6) 插件（PluginMarket / MyPlugins 依赖）")
    r = client.get("/api/v1/plugins/market", headers=headers)
    check("市场结构 {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get("/api/v1/plugins/runtimes", headers=headers)
    check("运行时说明", r.status_code == 200 and len(r.json().get("items", [])) == 3, r.text[:200])
    r = client.get("/api/v1/plugins/my", headers=headers)
    check("我的插件", r.status_code == 200, r.text[:200])
    r = client.get(f"/api/v1/plugins/installed?bot_id={bot_id}", headers=headers)
    check("已安装列表", r.status_code == 200, r.text[:200])

    print("7) 消息记录页")
    r = client.get(f"/api/v1/bots/{bot_id}/events?only_message=true", headers=headers)
    check("事件列表结构", r.status_code == 200 and "events" in r.json(), r.text[:200])

    print("8) 批次 A/B 新页面依赖的接口")
    r = client.get("/api/v1/ops/welcome", headers=headers, params={"bot_id": bot_id})
    check("欢迎语列表", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/ops/tail", headers=headers, params={"bot_id": bot_id})
    check("消息尾巴", r.status_code == 200 and "enabled" in r.json(), r.text[:200])
    r = client.get("/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id})
    check("发送日志结构", r.status_code == 200 and "items" in r.json(), r.text[:200])

    r = client.get("/api/v1/presets", headers=headers)
    check("消息预设（含内置）", r.status_code == 200 and len(r.json()) >= 6, r.text[:200])

    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    check("定时消息列表", r.status_code == 200, r.text[:200])

    r = client.post(
        "/api/v1/bots/batch-verify", json={"bot_ids": [bot_id]}, headers=headers
    )
    check("批量校验接口", r.status_code == 200 and "results" in r.json(), r.text[:200])

    r = client.get(
        f"/api/v1/bots/{bot_id}/groups/GROUP_NOT_EXIST/info", headers=headers
    )
    check("群管理接口可调用（400 带 QQ 错误码）", r.status_code == 400, r.text[:200])

    r = client.post(
        "/api/v1/auth/forgot-password", json={"account": username}
    )
    check("找回密码接口", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])

    print("9) 资金体系")
    r = client.get("/api/v1/billing/wallet", headers=headers)
    check("钱包", r.status_code == 200 and "balance" in r.json(), r.text[:200])
    r = client.get("/api/v1/billing/ledger", headers=headers)
    check("资金流水", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/billing/packages", headers=headers)
    check("配额包列表", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/billing/agent/levels", headers=headers)
    check("代理等级列表", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/billing/orders", headers=headers)
    check("我的订单", r.status_code == 200, r.text[:200])
    r = client.post(
        "/api/v1/billing/orders", json={"kind": "recharge", "amount": 10}, headers=headers
    )
    check("创建充值订单", r.status_code == 201, r.text[:200])

    print("10) 管理后台（提权后走同一代理）")
    import asyncio

    async def _promote() -> None:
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

    run_db(_promote())
    r = client.get("/api/v1/auth/login", params={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    admin_headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    r = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    body = r.json() if r.status_code == 200 else {}
    check("admin dashboard", r.status_code == 200, r.text[:200])
    for key in ("users", "bots", "plugins", "events", "message_trend", "recent_events"):
        check(f"dashboard 含 {key}", key in body, list(body)[:8])

    r = client.get("/api/v1/admin/users", headers=admin_headers)
    check("admin users {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get("/api/v1/admin/bots", headers=admin_headers)
    check("admin bots {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get("/api/v1/admin/plugins", headers=admin_headers)
    check("admin plugins {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get("/api/v1/admin/events", headers=admin_headers)
    check("admin events {total, items}", r.status_code == 200 and "items" in r.json(), r.text[:200])
    r = client.get("/api/v1/admin/config", headers=admin_headers)
    check("admin config", r.status_code == 200 and "site_name" in r.json(), r.text[:200])

    r = client.get("/api/v1/admin/billing/orders", headers=admin_headers)
    check("admin 订单列表", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/admin/billing/packages", headers=admin_headers)
    check("admin 配额包", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/admin/billing/agent/levels", headers=admin_headers)
    check("admin 代理等级", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/admin/billing/agent/cards", headers=admin_headers)
    check("admin 卡密列表", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/admin/login-logs", headers=admin_headers)
    check("admin 登录日志", r.status_code == 200, r.text[:200])
    r = client.get("/api/v1/admin/rankings", headers=admin_headers)
    check("admin 排行榜", r.status_code == 200, r.text[:200])

    print("10) 清理")
    if forward_id:
        r = client.delete(f"/api/v1/webhook/forwards/{forward_id}", headers=headers)
        check("删转发", r.status_code == 204, r.text)
    if fn_id:
        r = client.delete(f"/api/v1/functions/{fn_id}", headers=headers)
        check("删函数", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
