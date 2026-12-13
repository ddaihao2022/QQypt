"""把一个插件目录发布到平台：上传 → 审核上架 →（可选）装到机器人并触发一次测试。

用法（在 backend 目录，后端需已在跑）：

    python tools/publish_plugin.py --dir plugins/yifayun-ai-chat
    python tools/publish_plugin.py --dir plugins/yifayun-ai-chat --install-bot 3 --test

说明：
- 上传时以 `manifest.id` 作为 slug，平台的安装目录就是 `plugins/<id>`；
  仓库里内置插件的源码目录同名，所以「上传」等价于「把源码同步成安装目录」，
  内容一致时重复执行是幂等的（重新上传会把状态打回 REVIEWING，脚本随后自动重新过审）。
- 打包会跳过 `__pycache__` 与 `.pyc`，别把编译缓存带上。
- 默认用本地管理员账号登录；生产环境请显式传 `--base/--user/--pass`。
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import httpx

EXCLUDE_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "node_modules"}
EXCLUDE_SUFFIX = {".pyc", ".pyo"}
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db"}

DEFAULT_BASE = "http://127.0.0.1:8000"
DEFAULT_USER = "daiyu"
DEFAULT_PASS = "ddaihao2022"


def build_zip(plugin_dir: Path) -> bytes:
    """把插件目录打成 zip：manifest.json 与入口文件必须在 zip 根目录。"""
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(plugin_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(plugin_dir)
            if any(part in EXCLUDE_DIRS for part in rel.parts):
                continue
            if path.suffix in EXCLUDE_SUFFIX or path.name in EXCLUDE_NAMES:
                continue
            zf.write(path, rel.as_posix())
            count += 1
    if count == 0:
        raise SystemExit(f"目录里没有可打包的文件：{plugin_dir}")
    print(f"  打包 {count} 个文件，{len(buf.getvalue()) / 1024:.1f} KB")
    return buf.getvalue()


def read_manifest(plugin_dir: Path) -> dict:
    path = plugin_dir / "manifest.json"
    if not path.is_file():
        raise SystemExit(f"缺少 manifest.json：{plugin_dir}")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="上传并上架一个插件")
    parser.add_argument("--dir", default="plugins/yifayun-ai-chat", help="插件目录")
    parser.add_argument("--base", default=DEFAULT_BASE, help="平台地址")
    parser.add_argument("--user", default=DEFAULT_USER, help="登录用户名")
    parser.add_argument("--pass", dest="password", default=DEFAULT_PASS, help="登录密码")
    parser.add_argument("--install-bot", type=int, default=0, help="装到哪个 bot_id（可选）")
    parser.add_argument("--test", action="store_true", help="装好后从插件控制台发一条测试消息")
    parser.add_argument("--config", default="", help="安装时写入的配置 JSON（可选）")
    parser.add_argument("--no-approve", action="store_true", help="只上传，不自动过审上架")
    args = parser.parse_args()

    plugin_dir = Path(args.dir)
    if not plugin_dir.is_dir():
        raise SystemExit(f"目录不存在：{plugin_dir}")
    manifest = read_manifest(plugin_dir)
    slug = str(manifest.get("id") or "").strip()
    if not slug:
        raise SystemExit("manifest.json 缺少 id")

    print(f"1) 登录 {args.base}（{args.user}）")
    client = httpx.Client(base_url=args.base.rstrip("/"), timeout=60.0)
    r = client.post("/api/v1/auth/login", json={"username": args.user, "password": args.password})
    if r.status_code != 200:
        print(f"   登录失败 {r.status_code}: {r.text[:200]}")
        return 1
    token = (r.json() or {}).get("access_token")
    if not token:
        print(f"   登录返回里没有 access_token：{r.text[:200]}")
        return 1
    headers = {"Authorization": f"Bearer {token}"}
    print("   已登录")

    print(f"2) 上传 {plugin_dir}（slug={slug}）")
    raw = build_zip(plugin_dir)
    r = client.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", raw, "application/zip")},
        headers=headers,
    )
    if r.status_code not in (200, 201):
        print(f"   上传失败 {r.status_code}: {r.text[:300]}")
        return 1
    plugin = r.json()
    plugin_id = plugin.get("id")
    print(f"   插件 id={plugin_id} 状态={plugin.get('status')}")

    if not args.no_approve:
        print("3) 审核上架")
        r = client.post(f"/api/v1/admin/plugins/{plugin_id}/approve", headers=headers)
        if r.status_code != 200:
            print(f"   上架失败 {r.status_code}: {r.text[:300]}")
            return 1
        print(f"   已上架：{r.json().get('status')}")
    else:
        print("3) 跳过上架（--no-approve）")

    install_id = 0
    if args.install_bot:
        print(f"4) 安装到 bot {args.install_bot}")
        config = {}
        if args.config:
            try:
                config = json.loads(args.config)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"--config 不是合法 JSON：{exc}") from exc
        r = client.post(
            "/api/v1/plugins/install",
            json={"bot_id": args.install_bot, "plugin_id": plugin_id, "config": config},
            headers=headers,
        )
        if r.status_code == 409:
            print("   已经装过了，查一下现有安装记录")
            r2 = client.get(
                "/api/v1/plugins/installed",
                params={"bot_id": args.install_bot},
                headers=headers,
            )
            for item in (r2.json() or []):
                if item.get("plugin_id") == plugin_id:
                    install_id = item.get("id")
                    break
            print(f"   install_id={install_id}")
        elif r.status_code not in (200, 201):
            print(f"   安装失败 {r.status_code}: {r.text[:300]}")
            return 1
        else:
            install_id = (r.json() or {}).get("id")
            print(f"   install_id={install_id}")

        if args.test and install_id:
            print("5) 插件控制台发测试消息")
            r = client.post(
                f"/api/v1/plugins/console/{install_id}/test", headers=headers, timeout=60.0
            )
            if r.status_code != 200:
                print(f"   测试失败 {r.status_code}: {r.text[:300]}")
                return 1
            data = r.json() or {}
            reply = data.get("reply") or {}
            content = str(reply.get("content") or "")
            print(f"   耗时 {data.get('latency_ms')} ms，回复 {len(content)} 字")
            print("   " + "\n   ".join(content.splitlines()[:12]))

    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

