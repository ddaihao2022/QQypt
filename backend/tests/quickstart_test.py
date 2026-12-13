"""快捷添加机器人：概览、凭据校验、回调连通性。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/quickstart_test.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


def new_user(client: httpx.Client) -> tuple[str, dict]:
    name = f"qs_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    return name, {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    name, headers = new_user(client)

    print("1) 概览：六步、回调模板、扫码能力")
    r = client.get("/api/v1/quickstart/overview", headers=headers)
    check("200", r.status_code == 200, r.text[:160])
    d = r.json()
    keys = [s["key"] for s in d["steps"]]
    check("六步顺序正确",
          keys == ["login", "choose", "secret", "bind", "callback", "done"], keys)
    check("每步都有标题与提示",
          all(s.get("title") and s.get("hint") for s in d["steps"]), d["steps"][:1])
    check("回调模板带 {appid}", "{appid}" in (d["callback"]["pattern"] or ""),
          d["callback"]["pattern"])
    check("回调可用性有结论", isinstance(d["callback"]["ok"], bool), d["callback"])
    check("扫码能力有开关", isinstance(d["qq_connect"]["enabled"], bool), d["qq_connect"])
    check("没开扫码时给出说明", d["qq_connect"]["enabled"] or bool(d["qq_connect"]["note"]),
          d["qq_connect"])
    check("开放平台操作清单非空", len(d["open_platform"]["steps"]) >= 3, d["open_platform"])
    check("统计里有机器人数", isinstance(d["counts"]["bots"], int), d["counts"])

    print("2) 凭据校验：错的必须明确报错")
    r = client.post(
        "/api/v1/quickstart/verify",
        json={"appid": "102000000", "secret": "definitely-wrong-secret"},
        headers=headers,
    )
    check("200（业务失败也返回 200）", r.status_code == 200, r.status_code)
    v = r.json()
    check("ok=false", v["ok"] is False, v)
    check("message 有内容", bool(str(v.get("message") or "").strip()), v.get("message"))
    check("给了排查建议", isinstance(v.get("tips"), list) and len(v["tips"]) >= 2, v.get("tips"))

    print("3) 缺参数的请求被拦")
    r = client.post("/api/v1/quickstart/verify", json={"appid": "1", "secret": "x"}, headers=headers)
    check("422（长度校验）", r.status_code == 422, r.status_code)

    print("4) 回调检查：只能看自己的机器人")
    appid = f"1099{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "transport": "webhook"},
        headers=headers,
    )
    check("绑定成功", r.status_code == 201, r.text[:160])
    bot_id = r.json()["bot"]["id"]

    r = client.get("/api/v1/quickstart/check", params={"bot_id": bot_id}, headers=headers)
    check("自己的机器 200", r.status_code == 200, r.text[:160])
    c = r.json()
    check("状态是 pending（还没收到推送）", c["state"] == "pending", c)
    check("有建议文案", bool(c.get("advice")), c)

    _, other = new_user(client)
    r = client.get("/api/v1/quickstart/check", params={"bot_id": bot_id}, headers=other)
    check("别人的机器 404", r.status_code == 404, r.status_code)

    print("5) 未登录被拒")
    r = client.get("/api/v1/quickstart/overview")
    check("概览要登录", r.status_code in (401, 403), r.status_code)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
