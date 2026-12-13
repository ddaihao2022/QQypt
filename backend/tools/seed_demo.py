"""初始化本地演示环境。

做三件事，全部幂等，重复跑不会出问题：
1. 建管理员账号 admin / admin123（已存在就跳过）
2. 把仓库里自带的示例插件 backend/plugins/echo-bot 打包上传并审核上架
3. 打印访问信息

用法（在 backend 目录，后端需已在 8000 跑着）：
    python tools/seed_demo.py
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
ADMIN_USER = "admin"
ADMIN_PASS = "admin123"

BACKEND_DIR = Path(__file__).resolve().parents[1]
PLUGIN_DIR = BACKEND_DIR / "plugins" / "echo-bot"


def build_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in PLUGIN_DIR.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(PLUGIN_DIR).as_posix())
    return buf.getvalue()


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=30.0)

    print("1) 管理员账号")
    r = client.post(
        "/api/v1/auth/register", json={"username": ADMIN_USER, "password": ADMIN_PASS}
    )
    if r.status_code == 201:
        print(f"   已创建 {ADMIN_USER}/{ADMIN_PASS}")
    elif r.status_code == 400:
        print(f"   {ADMIN_USER} 已存在，跳过创建")
    else:
        print(f"   注册返回 {r.status_code}: {r.text[:200]}")

    # 提权：直接改库，注册接口不开放选角色
    import asyncio

    async def promote() -> None:
        from sqlalchemy import select

        from app.db.base import AsyncSessionLocal
        from app.models.user import User, UserRole

        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(select(User).where(User.username == ADMIN_USER))
            ).scalar_one_or_none()
            if row is not None and row.role != UserRole.ADMIN:
                row.role = UserRole.ADMIN
                await session.commit()
                print("   已提权为管理员")

    sys.path.insert(0, str(BACKEND_DIR))
    asyncio.run(promote())

    r = client.post("/api/v1/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS})
    token = (r.json() or {}).get("access_token", "")
    if not token:
        print(f"   登录失败：{r.text[:200]}")
        return 1
    headers = {"Authorization": f"Bearer {token}"}
    print("   登录成功")

    print("2) 示例插件")
    r = client.get("/api/v1/admin/plugins", headers=headers, params={"limit": 100})
    existing = {p.get("slug") for p in ((r.json() or {}).get("items") or [])} if r.status_code == 200 else set()

    if "echo-bot" in existing:
        print("   echo-bot 已在库里，跳过上传")
    else:
        r = client.post(
            "/api/v1/plugins/upload",
            files={"file": ("echo-bot.zip", build_zip(), "application/zip")},
            headers=headers,
        )
        if r.status_code not in (200, 201):
            print(f"   上传失败 {r.status_code}: {r.text[:300]}")
        else:
            plugin_id = r.json().get("id")
            print(f"   已上传 id={plugin_id}")
            r = client.post(f"/api/v1/admin/plugins/{plugin_id}/approve", headers=headers)
            if r.status_code == 200:
                print("   已审核通过并上架")
            else:
                print(f"   上架失败：{r.text[:200]}")

    print("3) 环境检查")
    r = client.get("/api/v1/admin/dashboard", headers=headers)
    if r.status_code == 200:
        d = r.json()
        print(
            f"   用户 {d['users']['total']} · 机器人 {d['bots']['total']} · "
            f"插件 {d['plugins']['total']}（上架 {d['plugins']['online']}）"
        )
    r = client.get("/api/v1/events/catalog")
    if r.status_code == 200:
        print(f"   可订阅事件 {r.json()['total']} 个")

    print("\n访问信息")
    print("   用户端   http://localhost:3000")
    print("   管理后台 http://localhost:3000/admin")
    print("   API 文档 http://localhost:8000/api/docs")
    print(f"   账号     {ADMIN_USER} / {ADMIN_PASS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
