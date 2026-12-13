"""群管理 + 批量机器人操作 的接口测试。

覆盖：
1. 批量导入（含「已被绑定」「密钥格式非法」「正常」三条混合）
2. 批量设置 IP 白名单，并逐个查回来比对
3. 批量校验凭据：假密钥必须 ok=false 且带原因
4. 群管理接口用假 group_openid 调用：必须是 400 + 带 QQ 错误码，不能 500
5. 越权：别人的 bot_id 必须 404

依赖后端已在 127.0.0.1:8000 跑着（System Python，不用 backend/venv）。

用法（在 backend 目录）：
    python tests/batch_test.py
"""
from __future__ import annotations

import re
import sys
import uuid
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0

#: 群管理失败时后端 detail 形如 "[11282] 机器人未被授予..."；网络异常是 "[network] ..."
CODE_RE = re.compile(r"^\[\d+\]")


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {str(extra)[:300]}")


def detail_of(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text
    if isinstance(body, dict):
        return str(body.get("detail") or body)
    return str(body)


def register_and_login(client: httpx.Client, tag: str) -> dict:
    username = f"{tag}_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = (r.json() or {}).get("access_token")
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=60.0)

    # ------------------------------------------------------------ 0) 准备
    print("0) 准备账号与两个机器人")
    headers = register_and_login(client, "batch")
    r = client.get("/api/v1/bots", headers=headers)
    check("新账号登录可用", r.status_code == 200, r.text)

    appid_a = f"1030{uuid.uuid4().hex[:10]}"
    appid_b = f"1030{uuid.uuid4().hex[:10]}"

    r = client.post(
        "/api/v1/bots",
        json={"appid": appid_a, "secret": "S" * 32, "skip_verify": True, "remark": "批次A"},
        headers=headers,
    )
    bot_a = (r.json() or {}).get("bot", {}).get("id") if r.status_code == 201 else None
    check("绑定机器人 A", r.status_code == 201 and bot_a is not None, r.text)

    r = client.post(
        "/api/v1/bots",
        json={"appid": appid_b, "secret": "T" * 32, "skip_verify": True, "remark": "批次B"},
        headers=headers,
    )
    bot_b = (r.json() or {}).get("bot", {}).get("id") if r.status_code == 201 else None
    check("绑定机器人 B", r.status_code == 201 and bot_b is not None, r.text)

    # ------------------------------------------------------------ 1) 批量导入
    print("1) 批量导入：1 条重复 + 1 条密钥非法 + 1 条正常")
    appid_new = f"1030{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots/batch-import",
        json={
            "skip_verify": True,
            "items": [
                {"appid": appid_a, "secret": "Z" * 32, "remark": "重复的"},
                {"appid": f"1030{uuid.uuid4().hex[:8]}", "secret": "short", "remark": "坏密钥"},
                {"appid": appid_new, "secret": "N" * 32, "remark": "批量新增"},
            ],
        },
        headers=headers,
    )
    check("批量导入返回 200", r.status_code == 200, r.text)
    body = r.json() if r.status_code == 200 else {}
    succeeded = body.get("succeeded") or []
    failed = body.get("failed") or []
    check("成功 1 条", len(succeeded) == 1, body)
    check("失败 2 条", len(failed) == 2, body)
    check("成功的是新 appid", any(item.get("appid") == appid_new for item in succeeded), succeeded)

    reasons = " | ".join(str(item.get("reason") or "") for item in failed)
    check("重复 appid 原因为「已被绑定」", "已被绑定" in reasons, reasons)
    check("坏密钥给出格式原因", "格式" in reasons or "AppSecret" in reasons, reasons)
    check("失败明细带 appid", all(item.get("appid") for item in failed), failed)

    r = client.get("/api/v1/bots", headers=headers)
    listed = [item["appid"] for item in (r.json() or {}).get("bots", [])]
    check("新机器人在列表里", appid_new in listed, listed)

    # 导入的机器人在用户侧只能看到脱敏密钥
    new_id = succeeded[0].get("id") if succeeded else None
    if new_id:
        r = client.get(f"/api/v1/bots/{new_id}", headers=headers)
        check("导入的机器人密钥已脱敏",
              r.status_code == 200 and "*" in (r.json() or {}).get("secret_masked", ""), r.text)

    # ------------------------------------------------------- 1.5) 导入时选通道
    print("1.5) 批量导入自带通道：Webhook 走回调，WebSocket 直接拉起网关")
    appid_ws = f"1030{uuid.uuid4().hex[:10]}"
    appid_hook = f"1030{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots/batch-import",
        json={
            "skip_verify": True,
            # 整批默认 webhook，条目自己声明 websocket
            "transport": "webhook",
            "items": [
                {"appid": appid_ws, "secret": "W" * 32, "transport": "websocket"},
                {"appid": appid_hook, "secret": "H" * 32},
            ],
        },
        headers=headers,
    )
    check("带通道的批量导入返回 200", r.status_code == 200, r.text[:300])
    imported = (r.json() or {}).get("succeeded") or []
    check("两条都导入成功", len(imported) == 2, imported)
    by_appid = {item.get("appid"): item for item in imported}
    check("条目通道优先于整批默认值",
          (by_appid.get(appid_ws) or {}).get("transport") == "websocket",
          str(by_appid.get(appid_ws)))
    check("没写通道时跟随整批默认值（webhook）",
          (by_appid.get(appid_hook) or {}).get("transport") == "webhook",
          str(by_appid.get(appid_hook)))
    check("WS 条目回报是否连上（ws_started 字段存在）",
          "ws_started" in (by_appid.get(appid_ws) or {}), str(by_appid.get(appid_ws)))

    ws_bot_id = (by_appid.get(appid_ws) or {}).get("id")
    if ws_bot_id:
        r = client.get(f"/api/v1/bots/{ws_bot_id}", headers=headers)
        ws_saved = (r.json() or {}) if r.status_code == 200 else {}
        check("导入的 WS 机器人通道已落库", ws_saved.get("transport") == "websocket", r.text[:200])
        check("导入的 WS 机器人带上了默认能力位",
              bool((ws_saved.get("ws_intents") or 0) & (1 << 25)), str(ws_saved.get("ws_intents")))

    # 清掉这两条，别把后面的断言搅乱
    for cleanup_id in [item.get("id") for item in imported if item.get("id")]:
        client.delete(f"/api/v1/bots/{cleanup_id}", headers=headers)

    # ------------------------------------------------------------ 2) 白名单
    print("2) 批量 IP 白名单")
    ips = ["1.2.3.4", "5.6.7.8", "9.9.9.9"]
    r = client.patch(
        "/api/v1/bots/batch-ip-whitelist",
        json={"bot_ids": [bot_a, bot_b], "ip_whitelist": ips},
        headers=headers,
    )
    check("批量设置白名单", r.status_code == 200, r.text)
    check("count 为 2", (r.json() or {}).get("count") == 2, r.text)

    for label, bot_id in (("A", bot_a), ("B", bot_b)):
        r = client.get(f"/api/v1/bots/{bot_id}/ip-whitelist", headers=headers)
        got = (r.json() or {}).get("ip_whitelist")
        check(f"机器人 {label} 白名单读回一致", r.status_code == 200 and got == ips, r.text)

    # 单个 PUT 覆盖
    r = client.put(
        f"/api/v1/bots/{bot_a}/ip-whitelist",
        json={"ip_whitelist": "10.0.0.1, 10.0.0.2"},
        headers=headers,
    )
    check("PUT 支持逗号分隔字符串",
          r.status_code == 200 and (r.json() or {}).get("ip_whitelist") == ["10.0.0.1", "10.0.0.2"],
          r.text)

    r = client.get(f"/api/v1/bots/{bot_b}/ip-whitelist", headers=headers)
    check("另一个机器人白名单未被连带修改",
          (r.json() or {}).get("ip_whitelist") == ips, r.text)

    # ------------------------------------------------------------ 3) 批量校验
    print("3) 批量校验假凭据")
    r = client.post(
        "/api/v1/bots/batch-verify",
        json={"bot_ids": [bot_a, bot_b]},
        headers=headers,
    )
    check("批量校验返回 200", r.status_code == 200, r.text)
    results = (r.json() or {}).get("results") or []
    check("返回两条结果", len(results) == 2, r.text)
    check("假凭据全部 ok=false", all(item.get("ok") is False for item in results), results)
    check("每条失败都带原因", all(item.get("error") for item in results), results)
    check("结果里带 appid", all(item.get("appid") for item in results), results)

    # 别人的 bot_id / 不存在的 bot_id 走单条失败，不炸批
    r = client.post(
        "/api/v1/bots/batch-verify", json={"bot_ids": [bot_a, 99999999]}, headers=headers
    )
    results = (r.json() or {}).get("results") or []
    check("不存在的 bot_id 单条失败不中断",
          r.status_code == 200 and len(results) == 2 and any(item.get("error") for item in results),
          r.text)

    # ------------------------------------------------------------ 4) 群管理错误码
    print("4) 群管理接口的错误码透传（假 group_openid）")
    fake_group = "FAKE_GROUP_OPENID_0001"
    group_calls = [
        ("群信息", "get", f"/api/v1/bots/{bot_a}/groups/{fake_group}/info", None),
        ("群成员", "get", f"/api/v1/bots/{bot_a}/groups/{fake_group}/members", None),
        ("黑名单", "get", f"/api/v1/bots/{bot_a}/groups/{fake_group}/blacklist", None),
        ("入群申请", "get", f"/api/v1/bots/{bot_a}/groups/{fake_group}/join-requests", None),
        ("禁言", "post", f"/api/v1/bots/{bot_a}/groups/{fake_group}/mute",
         {"member_openid": "FAKE_MEMBER", "mute_seconds": 60}),
        ("移除成员", "delete", f"/api/v1/bots/{bot_a}/groups/{fake_group}/members",
         {"member_openids": ["FAKE_MEMBER"], "reject_future": False}),
    ]
    for label, method, url, payload in group_calls:
        # httpx 的 delete() 不收 json 参数，统一走 request()
        r = client.request(method.upper(), url, json=payload, headers=headers)
        detail = detail_of(r)
        check(
            f"{label}：400 且 detail 带 QQ 错误码",
            r.status_code == 400 and bool(CODE_RE.match(detail)),
            f"{r.status_code} {detail}",
        )
        check(f"{label}：不是 500", r.status_code != 500, f"{r.status_code}")

    # 空 member_openids 属于本地参数校验，直接 400
    r = client.request(
        "DELETE",
        f"/api/v1/bots/{bot_a}/groups/{fake_group}/members",
        json={"member_openids": []},
        headers=headers,
    )
    check("空 member_openids 被拦在本地", r.status_code == 400, r.text)

    # ------------------------------------------------------------ 5) 越权
    print("5) 越权访问别人的机器人")
    other_headers = register_and_login(client, "batchother")
    r = client.get(f"/api/v1/bots/{bot_a}/groups/{fake_group}/info", headers=other_headers)
    check("他人访问群信息 404", r.status_code == 404, f"{r.status_code} {detail_of(r)}")

    r = client.get(f"/api/v1/bots/{bot_a}/ip-whitelist", headers=other_headers)
    check("他人读白名单 404", r.status_code == 404, r.text)

    r = client.patch(
        "/api/v1/bots/batch-ip-whitelist",
        json={"bot_ids": [bot_a], "ip_whitelist": ["7.7.7.7"]},
        headers=other_headers,
    )
    check("他人批量改白名单 count=0", (r.json() or {}).get("count") == 0, r.text)
    check("他人批量改白名单 ok=false", (r.json() or {}).get("ok") is False, r.text)

    r = client.get(f"/api/v1/bots/{bot_a}/ip-whitelist", headers=headers)
    check("原主人白名单未被他人改动",
          (r.json() or {}).get("ip_whitelist") == ["10.0.0.1", "10.0.0.2"], r.text)

    r = client.post(
        "/api/v1/bots/batch-reset-secret",
        json={"items": [{"bot_id": bot_a, "secret": "F" * 32}]},
        headers=other_headers,
    )
    failed = (r.json() or {}).get("failed") or []
    check("他人换密钥被拒（机器人不存在）",
          r.status_code == 200 and len(failed) == 1 and "不存在" in str(failed[0].get("reason")),
          r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
