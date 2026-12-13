"""自定义 API / 在线函数 / 插件 三个模块的接口测试。

依赖后端已经在 127.0.0.1:8000 跑着，且库里至少有一个机器人
（先跑 smoke_test.py 就会有一个）。

用法（在 backend 目录）：
    python tests/api_test.py
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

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
        print(f"  [FAIL] {name} {extra[:300]}")


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)
    username = f"api_{uuid.uuid4().hex[:8]}"

    print("0) 准备账号与机器人")
    r = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    check("注册", r.status_code == 201, r.text)
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = r.json().get("access_token")
    headers = {"Authorization": f"Bearer {token}"}
    check("登录", bool(token))

    appid = f"1030{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "接口测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    # ------------------------------------------------------------ 在线函数
    print("1) 在线函数")
    r = client.get("/api/v1/functions/template", headers=headers)
    check("取模板", r.status_code == 200 and "handle(ctx)" in r.text, r.text)
    template = r.json()["code"] if r.status_code == 200 else ""

    code = (
        "def handle(ctx):\n"
        "    text = ctx.get('content', '')\n"
        "    greeting = ctx.get('config', {}).get('greeting', '你好')\n"
        "    if 'hi' in text:\n"
        "        return greeting + '，' + text\n"
        "    return None\n"
    )
    r = client.post(
        "/api/v1/functions",
        json={
            "bot_id": bot_id,
            "name": "打招呼",
            "code": code,
            "triggers": {"all_messages": False, "commands": ["/hi"], "keywords": ["hi"]},
            "config": {"greeting": "早上好"},
            "enabled": True,
            "priority": 5,
            "timeout_ms": 3000,
        },
        headers=headers,
    )
    check("创建函数", r.status_code == 201, r.text)
    fn_id = r.json()["id"] if r.status_code == 201 else None

    if fn_id:
        r = client.get(f"/api/v1/functions?bot_id={bot_id}", headers=headers)
        check("函数列表", r.status_code == 200 and len(r.json()) >= 1, r.text)

        r = client.post(
            f"/api/v1/functions/{fn_id}/run",
            json={"content": "hi 世界", "scene": "group"},
            headers=headers,
        )
        check("运行函数成功", r.status_code == 200 and r.json().get("ok") is True, r.text)
        if r.status_code == 200 and r.json().get("ok"):
            reply = r.json().get("reply") or {}
            check("返回内容正确", "早上好" in (reply.get("content") or ""), json.dumps(reply))

        # 故意写坏代码，看是否优雅报错
        r = client.patch(
            f"/api/v1/functions/{fn_id}",
            json={"code": "def handle(ctx):\n    return 1/0\n"},
            headers=headers,
        )
        check("改坏代码", r.status_code == 200, r.text)
        r = client.post(
            f"/api/v1/functions/{fn_id}/run",
            json={"content": "hi", "scene": "group"},
            headers=headers,
        )
        check("坏代码返回 ok=false 且带错误", r.status_code == 200 and not r.json().get("ok"), r.text)
        if r.status_code == 200:
            check("错误里含 ZeroDivisionError", "ZeroDivision" in (r.json().get("error") or ""),
                  r.json().get("error"))

        r = client.delete(f"/api/v1/functions/{fn_id}", headers=headers)
        check("删除函数", r.status_code == 204, r.text)

    # ------------------------------------------------------------ 自定义 API 密钥
    print("2) 出站密钥")
    r = client.post(
        "/api/v1/openapi/keys",
        json={"name": "测试密钥", "scopes": ["send", "read"]},
        headers=headers,
    )
    check("创建密钥", r.status_code == 201, r.text)
    raw_key = r.json().get("key") if r.status_code == 201 else ""
    key_id = r.json().get("id") if r.status_code == 201 else None
    check("返回完整密钥且以 sk- 开头", str(raw_key).startswith("sk-"), str(raw_key)[:20])

    r = client.get("/api/v1/openapi/keys", headers=headers)
    check("密钥列表", r.status_code == 200, r.text)
    if r.status_code == 200:
        listed = r.json().get("keys", [])
        check("列表里密钥已脱敏", all("*" in k["key_masked"] for k in listed), json.dumps(listed))

    # 用密钥调对外接口
    r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": raw_key})
    check("外部读机器人列表", r.status_code == 200 and r.json().get("code") == 0, r.text)
    if r.status_code == 200:
        check("列表里有刚绑的机器人",
              any(b["appid"] == appid for b in r.json().get("data", [])), r.text)

    r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": "sk-wrong"})
    check("错误密钥被拒 401", r.status_code == 401, r.text)

    r = client.post(
        "/api/v1/openapi/v1/send_message",
        json={"bot_id": bot_id, "scene": "group", "target": "FAKE_GROUP", "content": "测试"},
        headers={"X-API-Key": raw_key},
    )
    check("发消息接口可调用（QQ 侧报错也算通）", r.status_code == 200, r.text)
    if r.status_code == 200:
        body = r.json()
        check("返回结构含 code", "code" in body, json.dumps(body))

    r = client.get("/api/v1/openapi/logs", headers=headers)
    check("调用日志有记录", r.status_code == 200 and len(r.json()) >= 2, r.text[:200])

    if key_id:
        r = client.patch(f"/api/v1/openapi/keys/{key_id}", json={"enabled": False}, headers=headers)
        check("停用密钥", r.status_code == 200 and r.json().get("enabled") is False, r.text)
        r = client.get("/api/v1/openapi/v1/bots", headers={"X-API-Key": raw_key})
        check("停用后调用被拒", r.status_code == 401, r.text)
        r = client.delete(f"/api/v1/openapi/keys/{key_id}", headers=headers)
        check("删除密钥", r.status_code == 204, r.text)

    # ------------------------------------------------------------ 插件
    print("3) 插件")
    r = client.get("/api/v1/plugins/runtimes", headers=headers)
    check("运行时说明", r.status_code == 200 and len(r.json().get("items", [])) == 3, r.text[:200])

    r = client.get("/api/v1/plugins/market", headers=headers)
    check("市场列表（可为空）", r.status_code == 200, r.text[:200])

    r = client.get("/api/v1/plugins/my", headers=headers)
    check("我的插件", r.status_code == 200, r.text[:200])

    r = client.get(f"/api/v1/plugins/installed?bot_id={bot_id}", headers=headers)
    check("已安装列表", r.status_code == 200 and r.json() == [], r.text[:200])

    # 上传一个最小插件包
    import io
    import zipfile

    manifest = {
        "id": f"echo-{uuid.uuid4().hex[:6]}",
        "name": "回声插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "description": "把你说的复述一遍",
        "triggers": {"commands": ["/echo"], "category": "tool"},
        "config_schema": {
            "type": "object",
            "properties": {"prefix": {"type": "string", "title": "前缀"}},
        },
    }
    main_py = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    req = json.loads(line)\n"
        "    cfg = req.get('config') or {}\n"
        "    content = (req.get('event') or {}).get('content', '')\n"
        "    reply = {'id': req.get('id'), 'reply': {'kind': 'text', "
        "'content': cfg.get('prefix', '') + content}}\n"
        "    sys.stdout.write(json.dumps(reply, ensure_ascii=False) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", main_py)
    buf.seek(0)

    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{manifest['id']}.zip", buf.getvalue(), "application/zip")},
        headers=headers,
    )
    check("上传插件包", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None
    check("解析出 manifest", bool(r.json().get("manifest")) if plugin_id else False,
          r.text[:200])

    if plugin_id:
        # 未上架，只有作者能装
        r = client.post(
            "/api/v1/plugins/install",
            json={"bot_id": bot_id, "plugin_id": plugin_id},
            headers=headers,
        )
        check("安装自己的插件", r.status_code == 201, r.text)
        install_id = r.json().get("id") if r.status_code == 201 else None

        if install_id:
            r = client.patch(
                f"/api/v1/plugins/installed/{install_id}",
                json={"config": {"prefix": "[echo] "}},
                headers=headers,
            )
            check("更新插件配置", r.status_code == 200 and r.json()["config"]["prefix"] == "[echo] ",
                  r.text)

            r = client.delete(f"/api/v1/plugins/installed/{install_id}", headers=headers)
            check("卸载插件", r.status_code == 204, r.text)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
