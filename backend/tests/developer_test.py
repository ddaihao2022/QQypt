"""开发者中心：概览、SDK 下载包、manifest schema。

跑法（backend 目录，后端在 8000 跑着）：
    python tests/developer_test.py
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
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


def main() -> int:
    import uuid

    client = httpx.Client(base_url=BASE, timeout=40.0)
    name = f"dev_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    print("1) 概览")
    r = client.get("/api/v1/developers/overview", headers=headers)
    check("200", r.status_code == 200, r.text[:160])
    d = r.json() if r.status_code == 200 else {}
    check("有 SDK 版本号", bool(d.get("sdk_version")), d.get("sdk_version"))
    limits = d.get("limits") or {}
    check("超时 / 内存 / 闲置 / 包大小都有",
          all(k in limits for k in ("timeout_seconds", "memory_mb", "idle_recycle_seconds", "max_zip_mb")),
          limits)
    check("超时 > 0", limits.get("timeout_seconds", 0) > 0, limits)
    check("manifest 必填四项", set(d.get("manifest", {}).get("required", [])) == {"id", "name", "version", "entry"},
          d.get("manifest", {}).get("required"))
    fields = d.get("manifest", {}).get("fields", [])
    check("字段说明不是空表", len(fields) >= 8, len(fields))
    check("字段带示例", all("example" in f for f in fields), [f.get("name") for f in fields if "example" not in f])
    check("分成比例 0~1", 0 < float(d.get("revenue_share", 0)) <= 1, d.get("revenue_share"))
    check("市场统计有数字", isinstance(d.get("market", {}).get("total"), int), d.get("market"))
    check("给了下载与 schema 地址",
          d.get("sdk", {}).get("download", "").endswith("sdk.zip")
          and d.get("sdk", {}).get("schema", "").endswith("manifest.schema.json"),
          d.get("sdk"))

    print("2) SDK 下载包")
    r = client.get("/api/v1/developers/sdk.zip", headers=headers)
    check("200", r.status_code == 200, r.status_code)
    check("是 zip", "zip" in (r.headers.get("content-type") or ""), r.headers.get("content-type"))
    check("附件名带版本", "qbot-plugin-sdk" in (r.headers.get("content-disposition") or ""),
          r.headers.get("content-disposition"))
    check("包体 > 5KB", len(r.content) > 5000, len(r.content))
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        check("含 ypt_plugin 包", "qbot-plugin-sdk/ypt_plugin/__init__.py" in names, names[:5])
        check("含核心模块",
              all(f"qbot-plugin-sdk/ypt_plugin/{m}.py" in names for m in ("plugin", "message", "reply", "context")),
              names)
        check("含示例插件", "qbot-plugin-sdk/examples/weather-bot/main.py" in names, names)
        check("含 manifest 示例", "qbot-plugin-sdk/examples/weather-bot/manifest.json" in names)
        check("含 JSON Schema", "qbot-plugin-sdk/manifest.schema.json" in names)
        check("没有 pycache", not any("__pycache__" in n for n in names), [n for n in names if "__pycache__" in n])
        init = zf.read("qbot-plugin-sdk/ypt_plugin/__init__.py").decode()
        check("包内版本号与概览一致", f'"{d["sdk_version"]}"' in init or f"'{d['sdk_version']}'" in init,
              d.get("sdk_version"))

    print("3) manifest schema")
    r = client.get("/api/v1/developers/manifest.schema.json", headers=headers)
    check("200", r.status_code == 200, r.status_code)
    schema = r.json() if r.status_code == 200 else {}
    check("是 JSON Schema", schema.get("$schema", "").startswith("https://json-schema.org"), schema.get("$schema"))
    check("required 与概览一致", set(schema.get("required", [])) == set(d["manifest"]["required"]),
          schema.get("required"))
    props = schema.get("properties", {})
    check("id 有格式约束", "pattern" in props.get("id", {}), props.get("id"))
    check("runtime 有枚举", props.get("runtime", {}).get("enum") == ["process", "http", "container"],
          props.get("runtime"))

    print("4) 未登录被拒")
    r = client.get("/api/v1/developers/overview")
    check("401/403", r.status_code in (401, 403), r.status_code)
    r = client.get("/api/v1/developers/sdk.zip")
    check("SDK 也要登录", r.status_code in (401, 403), r.status_code)

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
