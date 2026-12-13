"""消息预设测试。

覆盖：内置模板懒初始化、按类型筛选、payload 校验、自定义 CRUD、
内置只读保护、使用计数。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/presets_test.py
"""
from __future__ import annotations

import json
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
        print(f"  [FAIL] {name} {extra[:300]}")


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("0) 准备账号")
    username = f"preset_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    check("登录", bool(headers["Authorization"]) and headers["Authorization"] != "Bearer ")

    print("1) 内置模板")
    r = client.get("/api/v1/presets", headers=headers)
    rows = r.json() if r.status_code == 200 else []
    check("列表 200", r.status_code == 200, r.text[:200])
    check("内置模板已自动灌入（>=6）", len([x for x in rows if x["builtin"]]) >= 6, str(len(rows)))
    kinds = {x["kind"] for x in rows if x["builtin"]}
    check("三种类型都有内置", {"keyboard", "markdown", "card"} <= kinds, str(kinds))

    r = client.get("/api/v1/presets", headers=headers, params={"kind": "keyboard"})
    kb = r.json() if r.status_code == 200 else []
    check("按类型筛选", r.status_code == 200 and all(x["kind"] == "keyboard" for x in kb), r.text[:200])

    builtin = next((x for x in rows if x["builtin"]), None)
    if builtin:
        try:
            data = json.loads(builtin["payload"])
            check("内置 payload 是合法 JSON", isinstance(data, dict), str(data)[:100])
        except ValueError:
            check("内置 payload 是合法 JSON", False, builtin["payload"][:100])

    print("2) 自定义预设")
    payload = {
        "keyboard": {
            "content": {
                "rows": [
                    {
                        "buttons": [
                            {
                                "id": "b1",
                                "render_data": {"label": "测试", "style": 1},
                                "action": {"type": 2, "permission": {"type": 2}, "data": "/test"},
                            }
                        ]
                    }
                ]
            }
        }
    }
    r = client.post(
        "/api/v1/presets",
        json={
            "kind": "keyboard",
            "name": "我的测试按钮",
            "description": "测试用",
            "payload": json.dumps(payload, ensure_ascii=False),
        },
        headers=headers,
    )
    check("创建自定义预设", r.status_code == 201, r.text)
    pid = r.json().get("id") if r.status_code == 201 else None
    check("新建的标记为非内置", r.status_code == 201 and r.json()["builtin"] is False, r.text[:200])

    if pid:
        r = client.patch(
            f"/api/v1/presets/{pid}", json={"name": "改名后"}, headers=headers
        )
        check("修改名称", r.status_code == 200 and r.json()["name"] == "改名后", r.text)

        r = client.patch(
            f"/api/v1/presets/{pid}",
            json={"payload": json.dumps({"keyboard": {"content": {"rows": []}}})},
            headers=headers,
        )
        check("修改 payload", r.status_code == 200, r.text)

        r = client.post(f"/api/v1/presets/{pid}/use", headers=headers)
        check("使用计数 +1", r.status_code == 200 and r.json()["use_count"] == 1, r.text)

        r = client.post(
            "/api/v1/presets",
            json={"kind": "card", "name": "非法", "payload": json.dumps({"wrong": 1})},
            headers=headers,
        )
        check("payload 结构不对被拒 400", r.status_code == 400, r.text[:200])

        r = client.post(
            "/api/v1/presets",
            json={"kind": "card", "name": "非法JSON", "payload": "{not json"},
            headers=headers,
        )
        check("非法 JSON 被拒 400", r.status_code == 400, r.text[:200])

        r = client.delete(f"/api/v1/presets/{pid}", headers=headers)
        check("删除自定义预设", r.status_code == 204, r.text)

    print("3) 内置只读保护")
    if builtin:
        r = client.patch(
            f"/api/v1/presets/{builtin['id']}", json={"name": "篡改"}, headers=headers
        )
        check("内置不能改（403）", r.status_code == 403, r.text[:200])
        r = client.delete(f"/api/v1/presets/{builtin['id']}", headers=headers)
        check("内置不能删（403）", r.status_code == 403, r.text[:200])

    print("4) 越权")
    other = f"other_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    oh = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    r = client.post(
        "/api/v1/presets",
        json={"kind": "markdown", "name": "别人的", "payload": json.dumps({"markdown": {"content": "x"}})},
        headers=oh,
    )
    other_pid = r.json().get("id") if r.status_code == 201 else None

    if other_pid:
        r = client.get("/api/v1/presets", headers=headers)
        rows2 = r.json() if r.status_code == 200 else []
        check("看不到别人的预设", not any(x["id"] == other_pid for x in rows2), str(len(rows2)))
        r = client.patch(f"/api/v1/presets/{other_pid}", json={"name": "篡改"}, headers=headers)
        check("改不了别人的（403）", r.status_code == 403, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
