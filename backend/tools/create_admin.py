"""创建 / 重置超级管理员。

用途：把某个账号提升为 admin 并把密码设成指定值；同时可以顺手删掉旧账号。
默认按这次的要求执行：

    - 删除老账号 ``admin``
    - 建 ``daiyu / ddaihao2022``，角色 admin，邮箱 daiyubot@163.com（已验证）

用法（backend 目录）：

    python tools/create_admin.py --dry-run
    python tools/create_admin.py
    python tools/create_admin.py --username daiyu --password 'xxx' --email a@b.com
    python tools/create_admin.py --delete admin --delete test_admin

注意：删账号会按外键级联删掉他的机器人、插件安装、流水等，删之前先 --dry-run 看一眼。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402

DEFAULT_USERNAME = "daiyu"
DEFAULT_PASSWORD = "ddaihao2022"
DEFAULT_EMAIL = "daiyubot@163.com"
DEFAULT_DELETE = ["admin"]


async def run(args) -> int:
    async with AsyncSessionLocal() as db:
        print("== 计划 ==")
        print(f"  超级管理员：{args.username}（角色 admin，密码{'将重置' if not args.keep_password else '保持不变'}）")
        print(f"  邮箱      ：{args.email or '（不设置）'}")
        print(f"  删除账号  ：{', '.join(args.delete) if args.delete else '（无）'}")

        targets = []
        for name in args.delete:
            row = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
            if row is None:
                print(f"  - {name}：不存在，跳过")
                continue
            targets.append(row)
            print(f"  - {name}：将删除（id={row.id}, role={row.role.value}）")

        admin = (
            await db.execute(select(User).where(User.username == args.username))
        ).scalar_one_or_none()
        if admin is None:
            print(f"  + {args.username}：将新建")
        else:
            print(f"  * {args.username}：已存在（id={admin.id}），将更新角色/邮箱/密码")

        if args.dry_run:
            print("\n（dry-run：没有改动）")
            return 0

        for row in targets:
            await db.delete(row)
        if targets:
            await db.commit()
            print(f"\n已删除 {len(targets)} 个账号")

        now = datetime.utcnow()
        if admin is None:
            admin = User(
                username=args.username,
                email=args.email or None,
                email_verified=bool(args.email),
                email_verified_at=now if args.email else None,
                password_hash=get_password_hash(args.password),
                role=UserRole.ADMIN,
                balance=0,
                is_active=True,
            )
            db.add(admin)
        else:
            admin.role = UserRole.ADMIN
            admin.is_active = True
            admin.ban_reason = None
            if args.email:
                admin.email = args.email
                admin.email_verified = True
                admin.email_verified_at = now
            if not args.keep_password:
                admin.password_hash = get_password_hash(args.password)
        await db.commit()
        await db.refresh(admin)

        print(f"\n✔ 超级管理员就绪：{admin.username}（id={admin.id}, role={admin.role.value}）")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="创建/重置超级管理员")
    parser.add_argument("--username", default=DEFAULT_USERNAME)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--email", default=DEFAULT_EMAIL)
    parser.add_argument("--keep-password", action="store_true", help="已存在时不改密码")
    parser.add_argument("--delete", action="append", default=list(DEFAULT_DELETE), help="要删除的账号，可重复")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))
