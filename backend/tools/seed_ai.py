"""初始化内置 AI 对话：建表 + 写入默认模型与额度包。

用法（在 backend 目录下）：

    python tools/seed_ai.py            # 只看计划，不写库
    python tools/seed_ai.py --apply    # 真写

幂等：表用 ``create_all``（已存在就跳过），模型和额度包按 ``code`` 判断，
存在就不动 —— 重跑不会把你的定价改回默认值。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# 允许 `python tools/seed_ai.py` 直接跑
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import encrypt_secret
from app.db.base import AsyncSessionLocal, Base, engine
from app.models import *  # noqa: F401,F403 - 让 Base.metadata 发现全部表
from app.models.ai_chat import AICreditPack, AIModel


DEFAULT_PACKS = [
    {
        "code": "ai-trial",
        "name": "体验包",
        "tokens": 500_000,
        "bonus": 0,
        "price": 1.9,
        "tagline": "先试试效果，够聊 300 多轮",
        "sort_order": 10,
    },
    {
        "code": "ai-standard",
        "name": "标准包",
        "tokens": 3_000_000,
        "bonus": 0,
        "price": 11.9,
        "tagline": "小群客服，一个月够用",
        "highlight": True,
        "sort_order": 20,
    },
    {
        "code": "ai-pro",
        "name": "进阶包",
        "tokens": 10_000_000,
        "bonus": 0,
        "price": 39.0,
        "tagline": "多群多机器人共用",
        "sort_order": 30,
    },
    {
        "code": "ai-max",
        "name": "大户包",
        "tokens": 30_000_000,
        "bonus": 0,
        "price": 109.0,
        "tagline": "长期运营，单价最低",
        "sort_order": 40,
    },
]


async def create_tables() -> int:
    """只建缺失的表，已有的不动。"""
    before = set(Base.metadata.tables)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return len(before)


async def seed(apply: bool, update: bool = False) -> None:
    if apply:
        table_count = await create_tables()
        print(f"[表] create_all 完成，共 {table_count} 张表（只建缺失的，不删不改）")
    else:
        print("[表] dry-run：不建表，加 --apply 才执行 Base.metadata.create_all")

    async with AsyncSessionLocal() as db:
        try:
            await db.execute(select(AIModel.id).limit(1))
            await db.execute(select(AICreditPack.id).limit(1))
        except Exception as exc:  # noqa: BLE001 - 表没建时给一句人话
            print(f"[表] 读取失败（表还没建）：{type(exc).__name__}")
            print("     先跑 python tools/seed_ai.py --apply 建表。")
            return

        # ---- 模型 ----
        code = settings.AI_UPSTREAM_MODEL or "deepseek-chat"
        exists = (
            await db.execute(select(AIModel).where(AIModel.code == code))
        ).scalar_one_or_none()

        if exists:
            if update:
                print(f"[模型] 将更新「{code}」→ {settings.AI_UPSTREAM_BASE_URL}")
                if apply:
                    exists.base_url = settings.AI_UPSTREAM_BASE_URL
                    exists.upstream_model = code
                    if settings.AI_UPSTREAM_API_KEY:
                        exists.api_key = encrypt_secret(settings.AI_UPSTREAM_API_KEY)
                    exists.output_weight = int(settings.AI_OUTPUT_WEIGHT or 3)
                    exists.timeout_seconds = int(settings.AI_TIMEOUT_SECONDS or 60)
                    # 推理模型的 reasoning token 也算输出预算，太小会导致正文为空
                    exists.max_tokens = max(int(exists.max_tokens or 0), 1500)
                    exists.enabled = True
            else:
                print(f"[模型] 「{code}」已存在，跳过（加 --update 可覆盖 base_url / key / 超时）")
        else:
            key = (settings.AI_UPSTREAM_API_KEY or "").strip()
            if not key:
                print("[模型] 警告：.env 里 AI_UPSTREAM_API_KEY 是空的，写进去也用不了")
            print(f"[模型] 将创建「{code}」→ {settings.AI_UPSTREAM_BASE_URL}")
            if apply:
                db.add(
                    AIModel(
                        code=code,
                        name="DeepSeek Flash" if "deepseek" in code.lower() else code,
                        vendor="deepseek" if "deepseek" in code.lower() else "",
                        base_url=settings.AI_UPSTREAM_BASE_URL,
                        upstream_model=code,
                        api_key=encrypt_secret(key) if key else "",
                        output_weight=int(settings.AI_OUTPUT_WEIGHT or 3),
                        # 推理模型的输出预算要留够，否则 reasoning 吃光后正文为空
                        max_tokens=1500,
                        timeout_seconds=int(settings.AI_TIMEOUT_SECONDS or 60),
                        enabled=True,
                        sort_order=10,
                    )
                )

        # ---- 额度包 ----
        for item in DEFAULT_PACKS:
            found = (
                await db.execute(
                    select(AICreditPack).where(AICreditPack.code == item["code"])
                )
            ).scalar_one_or_none()
            if found:
                if update:
                    print(f"[额度包] 将更新「{item['name']}」{item['tokens']:,} token / ¥{item['price']}")
                    if apply:
                        found.tokens = item["tokens"]
                        found.bonus = item["bonus"]
                        found.price = item["price"]
                        found.tagline = item["tagline"]
                        found.highlight = item.get("highlight", False)
                        found.sort_order = item["sort_order"]
                        found.enabled = True
                else:
                    print(f"[额度包] 「{item['name']}」已存在，跳过（加 --update 可改价）")
                continue
            print(
                f"[额度包] 将创建「{item['name']}」{item['tokens']:,} token / ¥{item['price']}"
                + (f"（送 {item['bonus']:,}）" if item["bonus"] else "")
            )
            if apply:
                db.add(
                    AICreditPack(
                        code=item["code"],
                        name=item["name"],
                        tokens=item["tokens"],
                        bonus=item["bonus"],
                        price=item["price"],
                        tagline=item["tagline"],
                        highlight=item.get("highlight", False),
                        enabled=True,
                        sort_order=item["sort_order"],
                    )
                )

        if apply:
            await db.commit()
            print("\n✔ 已写入。")
            print("  下一步：管理后台 → 系统配置，确认 AI 上游的 base_url 与 Key 正确；")
            print("  然后进任意机器人详情 → AI 对话 → 打开开关 → 试跑。")
        else:
            print("\n（dry-run）加 --apply 才会真正写库。")


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化内置 AI 对话")
    parser.add_argument("--apply", action="store_true", help="真正写库")
    parser.add_argument(
        "--update",
        action="store_true",
        help="已存在的模型和额度包也按当前配置覆盖（改 Key / 改价时用，需配合 --apply）",
    )
    args = parser.parse_args()
    asyncio.run(seed(args.apply, args.update))


if __name__ == "__main__":
    main()
