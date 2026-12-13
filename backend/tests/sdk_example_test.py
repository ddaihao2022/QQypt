"""示例插件（sdk/python/examples/weather-bot）能真的跑起来。

这是「照抄就能用」的那份代码，必须保证它本身没坏：
用平台相同的 stdio 协议喂三条消息，检查回复结构。

跑法（backend 目录）：
    python tests/sdk_example_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SDK = BACKEND / "sdk" / "python"
ENTRY = SDK / "examples" / "weather-bot" / "main.py"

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


def run(payloads: list[dict]) -> list[dict]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SDK)
    env["PYTHONIOENCODING"] = "utf-8"
    stdin = "\n".join(json.dumps(p, ensure_ascii=False) for p in payloads) + "\n"
    proc = subprocess.run(
        [sys.executable, str(ENTRY)],
        input=stdin.encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=30,
    )
    out = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if line.startswith("{"):
            out.append(json.loads(line))
    return out


def main() -> int:
    print("1) 示例文件齐全")
    check("main.py 存在", ENTRY.is_file())
    manifest_path = ENTRY.parent / "manifest.json"
    check("manifest.json 存在", manifest_path.is_file())
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    check("manifest 必填字段齐全",
          all(k in manifest for k in ("id", "name", "version", "entry")), manifest)
    check("entry 指向 main.py", manifest.get("entry") == "main.py", manifest.get("entry"))
    check("声明了 config_schema", isinstance(manifest.get("config_schema"), dict))

    print("2) 走一遍平台协议")
    replies = run([
        {
            "id": "t1",
            "config": {"default_city": "杭州"},
            "event": {
                "type": "message",
                "scene": "group",
                "event_type": "GROUP_AT_MESSAGE_CREATE",
                "content": "/weather 上海",
                "author": "小明",
                "msg_id": "m1",
            },
        },
        {
            "id": "t2",
            "config": {"default_city": "杭州"},
            "event": {
                "type": "message",
                "scene": "c2c",
                "event_type": "C2C_MESSAGE_CREATE",
                "content": "今天天气如何",
                "author": "小红",
                "msg_id": "m2",
            },
        },
        {
            "id": "t3",
            "event": {
                "type": "message",
                "scene": "group",
                "event_type": "GROUP_AT_MESSAGE_CREATE",
                "content": "/cities",
                "author": "小王",
                "msg_id": "m3",
            },
        },
    ])

    check("三条都有回复", len(replies) == 3, len(replies))
    by_id = {item.get("id"): item.get("reply") for item in replies}

    first = by_id.get("t1") or {}
    check("/weather 城市 → markdown", first.get("kind") == "markdown", first.get("kind"))
    body = ((first.get("markdown") or {}).get("content") or "")
    check("回复里带城市", "上海" in body, body[:80])
    check("回复里带温度", "℃" in body, body[:80])
    check("挂了键盘按钮", bool(first.get("keyboard")), first.keys())
    button = (((first.get("keyboard") or {}).get("content") or {}).get("rows") or [{}])[0].get("buttons") or [{}]
    check("按钮点了会发指令", (button[0].get("action") or {}).get("type") == 2, button[0].get("action"))

    second = by_id.get("t2") or {}
    check("关键词「天气」被命中", second.get("kind") == "text", second.get("kind"))
    check("读到了配置里的默认城市", "杭州" in (second.get("content") or ""), second.get("content"))

    third = by_id.get("t3") or {}
    check("/cities 有回复", third.get("kind") == "markdown", third.get("kind"))

    print("3) 没命中任何处理器时返回 null")
    miss = run([{
        "id": "t4",
        "event": {
            "type": "message",
            "scene": "group",
            "event_type": "GROUP_AT_MESSAGE_CREATE",
            "content": "你好呀",
            "author": "小刚",
            "msg_id": "m4",
        },
    }])
    check("reply 为 null", (miss[0] or {}).get("reply") is None, miss)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
