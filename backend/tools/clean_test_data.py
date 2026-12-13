"""清理测试套件在本地库里留下的数据。

为什么需要它：`tests/` 下十几个脚本都往同一个库写真实数据（注册用户、绑定假 AppID、
上传插件、写事件与流水）。跑几轮回归后，本地库就会攒下几十个测试用户、
十几个假机器人和一堆待审插件——「机器人总览」「插件审核」页会变成垃圾场，
后端起一次还要为每个假 AppID 打一条 100007 的网关错误。

默认**只打印计划，不删任何东西**：

    python tools/clean_test_data.py

确认无误再加 ``--apply`` 执行（依赖外键 CASCADE，删用户会连带删掉他的机器人、
事件、安装记录、钱包流水）：

    python tools/clean_test_data.py --apply \
        --keep-appid 102795275

保留项默认值：超级管理员 ``daiyu``、示例插件 ``echo-bot``；
其余机器人与插件都会进删除清单。要保留更多就重复传参数：

    --keep-appid 102795275 --keep-appid 102000001 --keep-plugin-slug my-plugin
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, select  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.bot import Bot  # noqa: E402
from app.models.event import BotEvent  # noqa: E402
from app.models.plugin import Plugin  # noqa: E402
from app.models.user import User  # noqa: E402


def _parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="清理本地测试残留数据")
    p.add_argument("--apply", action="store_true", help="真的删除（默认只打印计划）")
    p.add_argument("--keep-appid", action="append", default=[], help="保留的机器人 AppID，可重复")
    p.add_argument("--keep-username", action="append", default=[], help="保留的账号，默认 daiyu")
    p.add_argument(
        "--keep-plugin-slug", action="append", default=[], help="保留的插件 slug，默认 echo-bot"
    )
    p.add_argument(
        "--keep-role",
        action="store_true",
        help="额外保留所有 role=ADMIN 的账号。默认不保留：admin_test / rbac_test 会把测试账号提权成管理员，它们同样是残留",
    )
    return p.parse_args()


async def main() -> int:
    args = _parse()
    keep_users = {"daiyu", *args.keep_username}
    keep_plugins = {"echo-bot", *args.keep_plugin_slug}
    keep_appids = set(args.keep_appid)

    async with AsyncSessionLocal() as s:
        users = (await s.execute(select(User))).scalars().all()
        bots = (await s.execute(select(Bot))).scalars().all()
        plugins = (await s.execute(select(Plugin))).scalars().all()
        events = (await s.execute(select(func.count()).select_from(BotEvent))).scalar_one()

        kill_users = [
            u
            for u in users
            if u.username not in keep_users
            and not (args.keep_role and u.role.name == "ADMIN")
        ]
        kill_bot_ids = [b.id for b in bots if b.bot_appid not in keep_appids]
        kill_plugin_ids = [p.id for p in plugins if (p.slug or "") not in keep_plugins]

        print(f"当前：用户 {len(users)} · 机器人 {len(bots)} · 插件 {len(plugins)} · 事件 {events}")
        print()
        print(f"将删除用户 {len(kill_users)} 个（连带其机器人/事件/安装/流水）：")
        for u in kill_users[:15]:
            print(f"  - {u.id:>4} {u.username}")
        if len(kill_users) > 15:
            print(f"  ... 另有 {len(kill_users) - 15} 个")
        print(f"将删除机器人 {len(kill_bot_ids)} 个：")
        for b in bots:
            if b.id in kill_bot_ids:
                print(f"  - {b.id:>4} {b.bot_appid:<18} {b.bot_name[:16]:<18} {b.transport}")
        print(f"将删除插件 {len(kill_plugin_ids)} 个：")
        for p in plugins:
            if p.id in kill_plugin_ids:
                print(f"  - {p.id:>4} {(p.slug or '-'):<22} {p.name[:18]:<20} {p.status.value}")
        print()
        print(f"保留：账号 {sorted(keep_users) or ['(无)']} · 机器人 {sorted(keep_appids) or ['(无)']}")
        print(f"保留插件：{sorted(keep_plugins)}")

        if not args.apply:
            print("\n这只是计划。确认后加 --apply 执行。")
            return 0

        # 先机器人（作者可能还留着），再插件，最后用户；外键 CASCADE 兜住下游数据
        if kill_bot_ids:
            await s.execute(delete(Bot).where(Bot.id.in_(kill_bot_ids)))
        if kill_plugin_ids:
            await s.execute(delete(Plugin).where(Plugin.id.in_(kill_plugin_ids)))
        if kill_users:
            await s.execute(delete(User).where(User.id.in_([u.id for u in kill_users])))
        await s.commit()

        users2 = (await s.execute(select(func.count()).select_from(User))).scalar_one()
        bots2 = (await s.execute(select(func.count()).select_from(Bot))).scalar_one()
        plugins2 = (await s.execute(select(func.count()).select_from(Plugin))).scalar_one()
        events2 = (await s.execute(select(func.count()).select_from(BotEvent))).scalar_one()
        print(f"\n清理后：用户 {users2} · 机器人 {bots2} · 插件 {plugins2} · 事件 {events2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
