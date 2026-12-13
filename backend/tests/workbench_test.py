"""工作台汇总接口回归。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/workbench_test.py
"""
from __future__ import annotations

import uuid

import httpx

BASE = "http://127.0.0.1:8000"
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
        print(f"  [FAIL] {name}  {str(extra)[:300]}")


def new_user(client: httpx.Client) -> dict:
    name = f"wb_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD})
    token = client.post(
        "/api/v1/auth/login", json={"username": name, "password": PASSWORD}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("1) 全新账号：全是 0，提示先绑机器人")
    h = new_user(client)
    r = client.get("/api/v1/workbench", headers=h)
    check("200", r.status_code == 200, r.text[:160])
    d = r.json()
    check("初始机器人数 0", d["counts"]["bots"] == 0, d["counts"])
    check("7 天序列恰好 7 天", len(d["series"]) == 7, len(d["series"]))
    check("序列按天升序", [x["day"] for x in d["series"]] == sorted(x["day"] for x in d["series"]))
    check("提示引导去绑定", "还没有机器人" in d["hint"], d["hint"])
    check("机器人列表为空", d["bots"] == [], d["bots"])

    print("2) 绑定一台机器人后计数跟上")
    appid = f"1099{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "K" * 32, "skip_verify": True, "transport": "webhook"},
        headers=h,
    )
    check("绑定成功", r.status_code == 201, r.text[:160])
    bot_id = (r.json().get("bot") or {}).get("id")
    check("绑定响应带今日收发字段（0）",
          r.json()["bot"].get("today_received") == 0 and r.json()["bot"].get("today_sent") == 0,
          str(r.json().get("bot"))[:160])

    d = client.get("/api/v1/workbench", headers=h).json()
    check("机器人数 1", d["counts"]["bots"] == 1, d["counts"])
    check("未过回调校验 → 在线数 0", d["counts"]["online_bots"] == 0, d["counts"])
    check("提示说明离线原因", "不在线" in d["hint"] or "都" in d["hint"], d["hint"])
    check("机器人卡片带通道", (d["bots"][0] or {}).get("transport") == "webhook", d["bots"])
    check("配额默认 100000", d["counts"]["quota"] >= 100000, d["counts"]["quota"])

    print("3) 加快捷回复 / API 规则 → 计数分别 +1")
    r = client.post(
        "/api/v1/keywords/replies",
        json={"bot_id": bot_id, "keyword": "你好", "reply": "你好呀"},
        headers=h,
    )
    check("快捷回复创建成功", r.status_code == 201, r.text[:160])
    r = client.post(
        "/api/v1/api-rules",
        json={
            "bot_id": bot_id,
            "name": "天气",
            "url_template": "http://127.0.0.1:1/x",
            "triggers": {"kinds": ["command"], "commands": [{"keyword": "天气"}]},
            "reply_template": "{{result}}",
        },
        headers=h,
    )
    check("API 规则创建成功", r.status_code == 201, r.text[:160])

    d = client.get("/api/v1/workbench", headers=h).json()
    check("快捷回复数 1", d["counts"]["keywords"] == 1, d["counts"])
    check("API 规则数 1", d["counts"]["api_rules"] == 1, d["counts"])
    check("插件数 0", d["counts"]["plugins"] == 0, d["counts"])

    print("4) 账号隔离")
    other = new_user(client)
    od = client.get("/api/v1/workbench", headers=other).json()
    check("另一个账号看不到这些数据",
          od["counts"]["bots"] == 0 and od["counts"]["keywords"] == 0, od["counts"])
    check("另一个账号提示也不同", "还没有机器人" in od["hint"], od["hint"])

    print("5) 未登录被拒")
    r = client.get("/api/v1/workbench")
    check("401/403", r.status_code in (401, 403), r.status_code)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
