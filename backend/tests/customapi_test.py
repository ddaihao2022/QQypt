"""自定义 API 规则测试。

用自己的本地 HTTP 服务当「用户接口」，验证：
    建规则 → 试跑（真打 HTTP）→ 变量替换 → JSON 取值 → 多结果逐条渲染 →
    判错与失败回复 → 管线里真的走到这一层（bot_events.source=custom_api）。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/customapi_test.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.qq_api import Ed25519Signer  # noqa: E402

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"
GROUP = "GROUP_API_RULE_TEST"
MEMBER = "MEMBER_API_RULE_TEST"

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


# ---------------------------------------------------------------- 本地假接口


class Handler(BaseHTTPRequestHandler):
    """GET /query?kw=xx 返回固定 JSON；/fail 返回 500；/slow 睡 3 秒。"""

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/fail"):
            body = json.dumps({"code": 500, "msg": "炸了"}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path.startswith("/slow"):
            time.sleep(3)
            body = b'{"code":0}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        payload = {
            "code": 0,
            "data": {
                "qq": "张三",
                "expire_time": "2027-01-01",
                "count": 3,
                "fruits": ["苹果", "香蕉", "橙子"],
                "nested": {"deep": {"value": "深层值"}},
            },
            "path": self.path,
            "ua": self.headers.get("User-Agent", ""),
            "auth": self.headers.get("Authorization", ""),
        }
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        try:
            parsed = json.loads(raw or "{}")
        except ValueError:
            parsed = {}
        body = json.dumps(
            {"code": 0, "data": {"echo": parsed}, "raw": raw}, ensure_ascii=False
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静音
        return


def start_mock() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


# ---------------------------------------------------------------- 推送


def push(client: httpx.Client, appid: str, content: str) -> None:
    payload = {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": {
            "id": f"msg-{uuid.uuid4().hex[:10]}",
            "content": content,
            "group_openid": GROUP,
            "author": {"username": "API 测试员", "member_openid": MEMBER},
        },
    }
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


def main() -> int:
    server, mock = start_mock()
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 准备")
    username = f"apirule_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    token = client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    appid = f"1073{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "API 规则测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text[:200])
    bot_id = r.json()["bot"]["id"]

    print("1) 校验：坏配置不许存")
    bad_headers = {
        "bot_id": bot_id,
        "name": "坏请求头",
        "triggers": {"kinds": ["command"], "commands": [{"keyword": "x"}]},
        "url_template": f"{mock}/query",
        "headers_json": "{not json}",
        "reply_template": "x",
    }
    r = client.post("/api/v1/api-rules", json=bad_headers, headers=headers)
    check("请求头不是 JSON → 422", r.status_code == 422, str(r.status_code))

    bad_url = dict(bad_headers, headers_json="{}", url_template="ftp://x")
    r = client.post("/api/v1/api-rules", json=bad_url, headers=headers)
    check("URL 不以 http 开头 → 422", r.status_code == 422, str(r.status_code))

    no_cmd = dict(
        bad_headers,
        headers_json="{}",
        url_template=f"{mock}/query",
        triggers={"kinds": ["command"], "commands": []},
    )
    r = client.post("/api/v1/api-rules", json=no_cmd, headers=headers)
    check("指令触发没关键词 → 422", r.status_code == 422, str(r.status_code))

    bad_recall = dict(
        bad_headers,
        headers_json="{}",
        url_template=f"{mock}/query",
        recall_seconds=999,
    )
    r = client.post("/api/v1/api-rules", json=bad_recall, headers=headers)
    check("撤回秒数越界 → 422", r.status_code == 422, str(r.status_code))

    print("2) 建规则：指令查询 → 调接口 → 模板回复")
    rule = {
        "bot_id": bot_id,
        "name": "授权查询",
        "triggers": {
            "kinds": ["command"],
            "commands": [{"keyword": "查询", "match_type": "exact"}],
        },
        "arg_separator": "#",
        "http_method": "GET",
        "url_template": mock + "/query?kw={用户输入}&n={数字参数}&qq={机器人QQ}",
        "headers_json": json.dumps({"Authorization": "Bearer t0ken"}, ensure_ascii=False),
        "timeout_seconds": 10,
        "reply_kind": "text",
        "reply_template": (
            "查询QQ：{json#data.qq}\n"
            "授权到期：{json#data.expire_time}\n"
            "剩余次数：{json#data.count}\n"
            "深层：{json#data.nested.deep.value}\n"
            "回显参数：{参数1}/{参数2}"
        ),
        "quote_reply": True,
        "priority": 10,
    }
    r = client.post("/api/v1/api-rules", json=rule, headers=headers)
    check("创建规则 201", r.status_code == 201, r.text[:300])
    body = r.json() if r.status_code == 201 else {}
    rule_id = body.get("id")
    check("回显 triggers 结构", body.get("triggers", {}).get("commands", [{}])[0].get("keyword") == "查询", str(body.get("triggers")))
    check("priority 落库", body.get("priority") == 10, str(body.get("priority")))

    print("3) 试跑：真发 HTTP，不发 QQ")
    r = client.post(
        f"/api/v1/api-rules/{rule_id}/test",
        json={"text": "查询#42", "scene": "group"},
        headers=headers,
    )
    d = r.json() if r.status_code == 200 else {}
    check("试跑 200", r.status_code == 200, r.text[:300])
    check("判定为命中", d.get("matched") is True, str(d.get("reason")))
    check("请求 URL 做了变量替换", "kw=42" in (d.get("request", {}).get("url") or ""), str(d.get("request")))
    check("状态码 200", d.get("status") == 200, str(d.get("status")))
    check("带 Authorization 头透传", "Bearer t0ken" in json.dumps(d.get("request", {}).get("headers") or {}), str(d.get("request", {}).get("headers")))
    replies = d.get("replies") or []
    check("回复渲染成 1 条", len(replies) == 1, str(replies))
    text = replies[0] if replies else ""
    check("json 路径取值正确", "张三" in text and "2027-01-01" in text and "剩余次数：3" in text, text)
    check("深层路径取值正确", "深层值" in text, text)
    check("参数占位符生效", "回显参数：42/" in text, text)

    print("4) 指令不匹配时试跑不命中")
    r = client.post(
        f"/api/v1/api-rules/{rule_id}/test",
        json={"text": "随便说点什么", "scene": "group"},
        headers=headers,
    )
    d = r.json() if r.status_code == 200 else {}
    check("未命中", d.get("matched") is False, str(d.get("matched")))

    print("5) 多结果：数组 → 逐条渲染 + 【序号】")
    multi = {
        "bot_id": bot_id,
        "name": "水果列表",
        "triggers": {"kinds": ["command"], "commands": [{"keyword": "水果", "match_type": "fuzzy"}]},
        "url_template": mock + "/query",
        "reply_template": "【序号】{json#data.fruits}",
        "priority": 5,
    }
    r = client.post("/api/v1/api-rules", json=multi, headers=headers)
    check("创建多结果规则", r.status_code == 201, r.text[:200])
    multi_id = (r.json() or {}).get("id")
    r = client.post(
        f"/api/v1/api-rules/{multi_id}/test",
        json={"text": "我要看水果", "scene": "group"},
        headers=headers,
    )
    d = r.json() if r.status_code == 200 else {}
    replies = d.get("replies") or []
    check("数组渲染成 3 条", len(replies) == 3, str(replies))
    check("【序号】递增", replies[:1] == ["1苹果"] and replies[-1:] == ["3橙子"], str(replies))
    check("模糊匹配命中", d.get("matched") is True, str(d.get("reason")))

    print("6) 判错：接口 500 → 发失败回复")
    err = {
        "bot_id": bot_id,
        "name": "会失败的规则",
        "triggers": {"kinds": ["command"], "commands": [{"keyword": "爆炸", "match_type": "exact"}]},
        "url_template": mock + "/fail",
        "reply_template": "正常回复不该出现",
        "error_enabled": True,
        "error_reply": "接口挂了，稍后再试",
    }
    r = client.post("/api/v1/api-rules", json=err, headers=headers)
    check("创建判错规则", r.status_code == 201, r.text[:200])
    err_id = (r.json() or {}).get("id")
    r = client.post(
        f"/api/v1/api-rules/{err_id}/test", json={"text": "爆炸", "scene": "group"}, headers=headers
    )
    d = r.json() if r.status_code == 200 else {}
    check("试跑标记失败", d.get("ok") is False and bool(d.get("error")), str(d))
    check("用失败回复代替正常回复", (d.get("replies") or []) == ["接口挂了，稍后再试"], str(d.get("replies")))

    print("7) 超时：接口 3 秒、超时设 1 秒")
    slow = {
        "bot_id": bot_id,
        "name": "慢接口",
        "triggers": {"kinds": ["command"], "commands": [{"keyword": "慢", "match_type": "exact"}]},
        "url_template": mock + "/slow",
        "timeout_seconds": 1,
        "reply_template": "x",
    }
    r = client.post("/api/v1/api-rules", json=slow, headers=headers)
    slow_id = (r.json() or {}).get("id")
    r = client.post(
        f"/api/v1/api-rules/{slow_id}/test", json={"text": "慢", "scene": "group"}, headers=headers
    )
    d = r.json() if r.status_code == 200 else {}
    check("超时被识别", "超时" in (d.get("error") or ""), str(d.get("error")))

    print("8) POST + body 模板")
    post_rule = {
        "bot_id": bot_id,
        "name": "POST 规则",
        "triggers": {"kinds": ["command"], "commands": [{"keyword": "提交", "match_type": "exact"}]},
        "http_method": "POST",
        "url_template": mock + "/submit",
        "body_template": '{"kw":"{用户输入}","u":"{用户ID}"}',
        "reply_template": "服务端收到：{json#data.echo.kw}",
    }
    r = client.post("/api/v1/api-rules", json=post_rule, headers=headers)
    post_id = (r.json() or {}).get("id")
    r = client.post(
        f"/api/v1/api-rules/{post_id}/test",
        json={"text": "提交#hello", "scene": "c2c", "user_id": "U123"},
        headers=headers,
    )
    d = r.json() if r.status_code == 200 else {}
    check("POST 命中", d.get("matched") is True, str(d.get("reason")))
    check("body 变量替换", '"kw":"hello"' in (d.get("request", {}).get("body") or ""), str(d.get("request", {}).get("body")))
    check("回复取到回显", (d.get("replies") or [""])[0].endswith("hello"), str(d.get("replies")))

    print("9) 更新 / 复制 / 越权 / 删除")
    r = client.patch(f"/api/v1/api-rules/{rule_id}", json={"priority": 99, "name": "授权查询 v2"}, headers=headers)
    check("PATCH 局部更新", r.status_code == 200 and r.json().get("priority") == 99, r.text[:200])
    r = client.post(f"/api/v1/api-rules/{rule_id}/clone", headers=headers)
    check("复制规则", r.status_code == 201 and "副本" in (r.json().get("name") or ""), r.text[:200])
    clone_id = (r.json() or {}).get("id")

    other = f"other_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    otoken = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD}).json()["access_token"]
    oh = {"Authorization": f"Bearer {otoken}"}
    check("别人的规则读不到（404）", client.get(f"/api/v1/api-rules/{rule_id}", headers=oh).status_code == 404)
    check("别人的规则改不了（404）", client.patch(f"/api/v1/api-rules/{rule_id}", json={"name": "x"}, headers=oh).status_code == 404)
    check("别人的规则删不掉（404）", client.delete(f"/api/v1/api-rules/{rule_id}", headers=oh).status_code == 404)
    check("删自己刚复制的规则 204", client.delete(f"/api/v1/api-rules/{clone_id}", headers=headers).status_code == 204)

    print("10) 管线：群里发「查询#42」应走到自定义 API 这一层")
    push(client, appid, "查询#42")
    rows = []
    for _ in range(20):
        time.sleep(1)
        r = client.get(
            f"/api/v1/bots/{bot_id}/events",
            headers=headers,
            params={"limit": 5, "only_message": "false"},
        )
        rows = (r.json() or {}).get("events") or []
        settled = [x for x in rows if x["status"] not in ("received",)]
        if settled:
            break
    hit = next((x for x in rows if x["event_type"] == "GROUP_AT_MESSAGE_CREATE"), None)
    check("事件落库", hit is not None, str([x["status"] for x in rows]))
    if hit:
        check("source=custom_api", hit.get("source") == "custom_api", str(hit.get("source")))
        summary = hit.get("reply_summary") or ""
        check("回复内容来自接口返回", "张三" in summary, summary)
        # 假凭据必然发失败，但「走了这一层」已经被 source + summary 证明
        check("发送失败原因是 QQ 凭据（预期）", (hit.get("status") == "failed" and "100007" in (hit.get("error") or "")) or hit.get("status") == "processed", f"{hit.get('status')} / {hit.get('error')}")

    run_count = client.get(f"/api/v1/api-rules/{rule_id}", headers=headers).json().get("run_count")
    check("命中计数增加", (run_count or 0) >= 1, str(run_count))

    print("11) 列表")
    r = client.get("/api/v1/api-rules", headers=headers, params={"bot_id": bot_id})
    d = r.json() if r.status_code == 200 else {}
    check("列表 200", r.status_code == 200, r.text[:200])
    check("按优先级倒序", (d.get("items") or [{}])[0].get("priority") == 99, str([i.get("priority") for i in d.get("items") or []]))
    check("total 正确", d.get("total") == len(d.get("items") or []), f"{d.get('total')} vs {len(d.get('items') or [])}")

    server.shutdown()

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
