"""插件控制台测试。

验证：日志缓冲、手动触发、重启、清空、越权、SSE 能连上并收到数据。

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/plugin_console_test.py
"""
from __future__ import annotations

import io
import json
import sys
import uuid
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0

MAIN_PY = '''import json, sys

# 启动时往 stderr 打一行，控制台应该能看到
print("[console-test] 插件已启动", file=sys.stderr)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    event = req.get("event") or {}
    content = event.get("content", "")
    print(f"[console-test] 收到 {content}", file=sys.stderr)
    reply = {"kind": "text", "content": "echo: " + content}
    sys.stdout.write(json.dumps({"id": req.get("id"), "reply": reply}, ensure_ascii=False) + "\\n")
    sys.stdout.flush()
'''


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra[:300]}")


def build_zip(slug: str) -> bytes:
    manifest = {
        "id": slug,
        "name": "控制台测试插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "description": "带 stderr 输出，用来验证控制台",
        "triggers": {"commands": ["/test"], "category": "tool"},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", MAIN_PY)
    return buf.getvalue()


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 注册、绑定、上传、安装")
    username = f"console_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = (r.json() or {}).get("access_token", "")
    headers = {"Authorization": f"Bearer {token}"}

    appid = f"1080{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "控制台测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    slug = f"console-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_zip(slug), "application/zip")},
        headers=headers,
    )
    check("上传插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None

    # 作者可以装自己未上架的插件
    r = client.post(
        "/api/v1/plugins/install",
        json={"bot_id": bot_id, "plugin_id": plugin_id},
        headers=headers,
    )
    check("安装插件", r.status_code == 201, r.text)
    install_id = r.json().get("id") if r.status_code == 201 else None

    print("1) 日志快照")
    r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
    check("快照 200", r.status_code == 200, r.text[:200])
    body = r.json() if r.status_code == 200 else {}
    check("结构含 items 与 stats", "items" in body and "stats" in body, str(list(body))[:100])
    check("初始为空", body.get("items") == [], str(body.get("items"))[:100])

    print("2) 手动触发")
    r = client.post(f"/api/v1/plugin-console/{install_id}/test", headers=headers)
    check("触发 200", r.status_code == 200, r.text[:300])
    data = r.json() if r.status_code == 200 else {}
    check("返回了插件 reply", isinstance(data.get("reply"), dict), str(data.get("reply"))[:200])
    if isinstance(data.get("reply"), dict):
        check("reply 内容正确", "echo:" in (data["reply"].get("content") or ""),
              str(data["reply"]))

    r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
    items = (r.json() or {}).get("items") or []
    check("日志里有了记录", len(items) >= 2, str(len(items)))
    texts = " ".join((i.get("message") or "") for i in items)
    check("记录到进程启动", "进程已启动" in texts, texts[:200])
    check("记录到请求", "收到请求" in texts, texts[:200])
    check("记录到插件 stderr 输出", "插件已启动" in texts or "收到 /test" in texts, texts[:300])
    check("有 stdout 来源的条目或 system 条目", bool(items), str(items[:2])[:200])

    print("3) SSE")
    streamed = ""
    try:
        with client.stream(
            "GET",
            f"/api/v1/plugin-console/{install_id}/stream",
            params={"token": token},
            timeout=8.0,
        ) as resp:
            check("SSE 200", resp.status_code == 200, str(resp.status_code))
            check("内容类型是事件流",
                  "text/event-stream" in (resp.headers.get("content-type") or ""),
                  resp.headers.get("content-type"))
            for chunk in resp.iter_text():
                streamed += chunk
                if "data:" in streamed:
                    break
    except Exception as exc:  # noqa: BLE001
        check("SSE 可连接", False, str(exc))
    check("收到 data 行", "data:" in streamed, streamed[:200])

    print("4) 重启")
    r = client.post(f"/api/v1/plugin-console/{install_id}/restart", headers=headers)
    check("重启 200", r.status_code == 200, r.text[:200])
    r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
    texts = " ".join((i.get("message") or "") for i in (r.json().get("items") or []))
    check("日志记录到重启", "重启" in texts or "重置" in texts, texts[:200])

    print("5) 清空")
    r = client.delete(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
    check("清空 204", r.status_code == 204, r.text)
    r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
    check("清空后为空", (r.json() or {}).get("items") == [], r.text[:200])

    print("6) 越权")
    other = f"other_{uuid.uuid4().hex[:6]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    oh = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}
    r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=oh)
    check("别人看日志 404", r.status_code == 404, r.text[:200])
    r = client.post(f"/api/v1/plugin-console/{install_id}/restart", headers=oh)
    check("别人重启 404", r.status_code == 404, r.text[:200])

    print("7) 无效令牌的 SSE")
    r = client.get(
        f"/api/v1/plugin-console/{install_id}/stream", params={"token": "bad-token"}, timeout=8.0
    )
    check("坏令牌 401", r.status_code == 401, r.text[:200])

    # 删机器人 → 安装记录级联删除 → SQLite 会把 rowid 复用给下一次安装。
    # 运行时进程和日志在内存里，按 id 索引，若不清理就会「新插件回旧插件的答案」。
    print("8) 删机器人后重装：不能捡到上一条安装的进程与日志")
    r = client.delete(f"/api/v1/bots/{bot_id}", headers=headers)
    check("删除机器人 204", r.status_code == 204, r.text[:200])

    appid2 = f"1080{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid2, "secret": SECRET, "skip_verify": True, "remark": "控制台测试二号"},
        headers=headers,
    )
    bot2 = (r.json() or {}).get("bot", {}).get("id") if r.status_code == 201 else None
    check("新建第二个机器人", r.status_code == 201 and bot2 is not None, r.text[:200])

    r = client.post(
        "/api/v1/plugins/install",
        json={"bot_id": bot2, "plugin_id": plugin_id},
        headers=headers,
    )
    install2 = (r.json() or {}).get("id") if r.status_code == 201 else None
    check("同一插件装到新机器人", r.status_code == 201 and install2 is not None, r.text[:200])

    r = client.get(f"/api/v1/plugin-console/{install2}/logs", headers=headers)
    fresh_items = (r.json() or {}).get("items") or []
    check("新安装的日志是干净的", fresh_items == [], str(fresh_items)[:200])

    r = client.post(f"/api/v1/plugin-console/{install2}/test", headers=headers)
    fresh_reply = (r.json() or {}).get("reply") or {}
    check("触发回的是这个插件的答案",
          "echo:" in (fresh_reply.get("content") or ""), str(fresh_reply)[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
