"""插件 SDK 测试。

两层：
1. **单元层**：直接 import SDK 和示例插件，调 handle() 验证匹配与回复结构（不依赖服务）
2. **端到端层**：把示例插件打包上传 → 安装 → 推真实回调 → 验证 QQ 侧拿到的回复内容

用法（在 backend 目录，后端在 8000 跑着）：
    python tests/sdk_test.py
"""
from __future__ import annotations

import importlib.util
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
sys.path.insert(0, str(BACKEND / "sdk" / "python"))

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"
PLUGIN_DIR = BACKEND / "plugins" / "demo-sdk"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {str(extra)[:300]}")


# ---------------------------------------------------------------- 单元层


def load_demo_app():
    """从示例插件的 main.py 里取出 app（不执行 app.run()）。"""
    spec = importlib.util.spec_from_file_location("demo_sdk_main", PLUGIN_DIR / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


def unit_tests() -> None:
    print("1) SDK 基础能力")

    from ypt_plugin import (
        Plugin,
        button,
        card,
        keyboard,
        markdown,
        media,
        text,
    )
    from ypt_plugin.message import Message

    # 回复构造
    check("text 结构", text("hi") == {"kind": "text", "content": "hi"}, text("hi"))
    md = markdown("## 标题")
    check("markdown 包装成 content", md["markdown"] == {"content": "## 标题"}, md)
    check("markdown 直接传 dict 不二次包装",
          markdown({"content": "x", "custom_template_id": "1"})["markdown"]
          == {"content": "x", "custom_template_id": "1"})
    check("card 结构", card({"a": 1}) == {"kind": "card", "card": {"a": 1}})
    check("media 带附带文字",
          media({"file_uuid": "u"}, "看图")["content"] == "看图")
    kb = keyboard([button("签到", "/签到")])
    check("keyboard 默认包 content.rows",
          "content" in kb and isinstance(kb["content"]["rows"], list), kb)
    check("button 的 label 与 data",
          kb["content"]["rows"][0]["buttons"][0]["render_data"]["label"] == "签到"
          and kb["content"]["rows"][0]["buttons"][0]["action"]["data"] == "/签到")

    # Message 解析
    m = Message.from_dict(
        {"content": "/echo 你好 世界", "scene": "group",
         "event_type": "GROUP_AT_MESSAGE_CREATE", "author": "小明"}
    )
    check("command() 拆分命令与参数", m.command() == ("/echo", "你好 世界"), m.command())
    check("args_after 取参数", m.args_after("/echo") == "你好 世界")
    check("is_group", m.is_group is True)
    check("at_bot 识别 @ 事件", m.at_bot() is True)
    check("content 去空白", Message.from_dict({"content": "  x  "}).text == "x")

    # 匹配与优先级
    app = Plugin(name="unit")
    calls = []

    @app.on_command("/a")
    def _a(msg, ctx):
        calls.append("a")
        return text("A")

    @app.on_keyword("b")
    def _b(msg, ctx):
        calls.append("b")
        return text("B")

    @app.on_message
    def _all(msg, ctx):
        calls.append("all")
        return None

    r = app.handle({"id": "1", "event": {"content": "/a"}})
    check("命令命中", r == {"kind": "text", "content": "A"}, r)
    r = app.handle({"id": "2", "event": {"content": "含 b 的句子"}})
    check("关键词命中", r == {"kind": "text", "content": "B"}, r)
    r = app.handle({"id": "3", "event": {"content": "无关内容"}})
    check("兜底返回 None 表示不处理", r is None, r)
    check("三个处理器都被正确路由", calls == ["a", "b", "all"], calls)

    # 配置类型转换
    from ypt_plugin.context import Config

    cfg = Config({"s": "文本", "b": "true", "n": "42", "bad": "xx"})
    check("config 取字符串", cfg.get("s") == "文本")
    check("config 把 'true' 转 bool", cfg.get("b", False, type=bool) is True)
    check("config 把 '42' 转 int", cfg.get("n", 0, type=int) == 42)
    check("config 转换失败回落默认值", cfg.get("bad", 7, type=int) == 7)
    check("config 缺键给默认值", cfg.get("missing", "d") == "d")

    # 异常兜底
    app2 = Plugin(name="boom")

    @app2.on_command("/x")
    def _x(msg, ctx):
        raise ValueError("故意")

    @app2.on_error
    def _err(exc, msg, ctx):
        return text(f"boom:{exc}")

    r = app2.handle({"id": "4", "event": {"content": "/x"}})
    check("异常被 on_error 接住", r == {"kind": "text", "content": "boom:故意"}, r)
    check("handle 不抛异常", True)

    print("2) 示例插件（demo-sdk）行为")
    demo = load_demo_app()

    def call(text_in, event_type="GROUP_AT_MESSAGE_CREATE"):
        return demo.handle(
            {
                "id": str(uuid.uuid4()),
                "type": "message",
                "bot": {"appid": "123", "name": "示例"},
                "config": {"greeting": "喂", "uppercase": False, "max_echo": 200},
                "event": {"content": text_in, "scene": "group",
                          "event_type": event_type, "author": "小明"},
            }
        )

    r = call("/ping")
    check("/ping 回 pong", r and r.get("content") == "pong", r)

    r = call("/echo 你好")
    check("/echo 原样返回", r and r.get("content") == "你好", r)

    r = call("/help")
    check("/help 是 markdown", r and r.get("kind") == "markdown", r)
    check("/help 带键盘", r and "keyboard" in r, list(r or {}))
    check("/help 里用了 greeting 配置", "喂" in (r or {}).get("markdown", {}).get("content", ""), r)

    r = call("/config")
    check("/config 输出配置，int 已转换",
          r and "max_echo = 200" in r.get("content", ""), r)

    r = call("/card")
    check("/card 返回卡片", r and r.get("kind") == "card", r)

    r = call("今天天气不错")
    check("关键词「天气」命中", r and "天气" in r.get("content", ""), r)

    r = call("/boom")
    check("/boom 走 on_error", r and "问题" in r.get("content", ""), r)

    r = demo.handle({"id": "t", "event": {"content": "", "event_type": "TEST"}})
    check("控制台 TEST 有自检回复", r and "工作正常" in r.get("content", ""), r)

    r = call("完全无关的话")
    check("未命中返回 None", r is None, r)

    r = call("/slow")
    check("异步处理器被 await", r and r.get("content") == "异步处理器执行完毕", r)


# ---------------------------------------------------------------- 端到端


def build_zip(slug: str) -> bytes:
    """打包示例插件，但把 id 换成随机值。

    平台对插件 id 做了全局唯一（防抢注），同一个 id 不能重复上传，
    所以测试用随机 id，保证可以反复跑。
    """
    manifest = json.loads((PLUGIN_DIR / "manifest.json").read_text(encoding="utf-8"))
    manifest["id"] = slug
    manifest["name"] = f"SDK 示例插件 {slug[-6:]}"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", (PLUGIN_DIR / "main.py").read_bytes())
    return buf.getvalue()


def push(client: httpx.Client, appid: str, content: str) -> None:
    from app.services.qq_api import Ed25519Signer

    payload = {
        "id": f"evt-{uuid.uuid4().hex[:12]}",
        "op": 0,
        "t": "GROUP_AT_MESSAGE_CREATE",
        "d": {
            "id": f"msg-{uuid.uuid4().hex[:10]}",
            "content": content,
            "group_openid": "GROUP_SDK_TEST",
            "author": {"username": "小明", "member_openid": "MEMBER_SDK"},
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


def e2e_tests() -> None:
    print("3) 端到端：插件进程能否 import SDK 并正确回复")
    client = httpx.Client(base_url=BASE, timeout=40.0)

    username = f"sdk_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    appid = f"1120{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "SDK 测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    slug = f"demo-sdk-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_zip(slug), "application/zip")},
        headers=headers,
    )
    check("上传 SDK 示例插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None

    r = client.post(
        "/api/v1/plugins/install",
        json={"bot_id": bot_id, "plugin_id": plugin_id},
        headers=headers,
    )
    check("安装插件", r.status_code == 201, r.text)
    install_id = r.json().get("id") if r.status_code == 201 else None

    def wait_reply(expect: str, rounds: int = 20) -> tuple[bool, str]:
        """推一条消息后等插件处理完，看 reply_summary 是否包含期望内容。"""
        for _ in range(rounds):
            time.sleep(1.0)
            rr = client.get(
                f"/api/v1/bots/{bot_id}/events",
                headers=headers,
                params={"limit": 5, "only_message": "false"},
            )
            events = (rr.json() or {}).get("events", []) if rr.status_code == 200 else []
            for e in events:
                summary = e.get("reply_summary") or ""
                if expect in summary:
                    return True, summary
            settled = [e for e in events if e.get("status") not in ("received",)]
            if settled and not any(expect in (e.get("reply_summary") or "") for e in settled):
                # 已经处理完但没有期望内容，说明插件没回
                return False, str([(e.get("status"), e.get("reply_summary")) for e in settled])
        return False, "超时"

    push(client, appid, "/ping")
    ok, detail = wait_reply("pong")
    check("端到端 /ping → pong", ok, detail)

    push(client, appid, "/echo 端到端回声")
    ok, detail = wait_reply("端到端回声")
    check("端到端 /echo 带回参数", ok, detail)

    push(client, appid, "今天天气怎么样")
    ok, detail = wait_reply("天气")
    check("端到端关键词命中", ok, detail)

    push(client, appid, "/boom")
    ok, detail = wait_reply("问题")
    check("端到端异常被兜住，管线不死", ok, detail)

    # 控制台的「发测试消息」也应该有自检回复
    if install_id:
        r = client.post(f"/api/v1/plugin-console/{install_id}/test", headers=headers)
        check("控制台测试调用成功", r.status_code == 200, r.text[:300])
        reply = (r.json() or {}).get("reply") or {}
        check("测试消息拿到自检回复", "工作正常" in (reply.get("content") or ""), str(reply)[:200])

        r = client.get(f"/api/v1/plugin-console/{install_id}/logs", headers=headers)
        text_all = " ".join(
            (i.get("message") or "") for i in ((r.json() or {}).get("items") or [])
        )
        check("插件 stderr 进了控制台日志", "启动" in text_all or "TEST" in text_all,
              text_all[:200])


def main() -> int:
    unit_tests()
    e2e_tests()
    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
