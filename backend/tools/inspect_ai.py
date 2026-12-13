"""查看内置 AI 的运行状态：模型、额度包、机器人配置。

用法（在 backend 目录下）：

    python tools/inspect_ai.py                    # 只看
    python tools/inspect_ai.py --disable-nokey    # 顺便停用没配 Key 的模型

停用没 Key 的模型是必要的：``load_model()`` 在机器人没指定模型时会兜底取
「第一个启用的模型」，留一条空 Key 的记录在那，就会一直命中失败分支。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.crypto import mask_secret
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditPack, AIModel, BotAIConfig


async def main(disable_nokey: bool, keep: str = "") -> None:
    async with AsyncSessionLocal() as db:
        models = (
            await db.execute(select(AIModel).order_by(AIModel.sort_order, AIModel.id))
        ).scalars().all()

        print("=" * 78)
        print("模型")
        print("=" * 78)
        for m in models:
            key = mask_secret(m.api_key) if (m.api_key or "").strip() else "(空)"
            flag = "" if (m.api_key or "").strip() else "  ← 没配 Key"
            print(
                f"  [{m.id:>2}] {m.code:<22} enabled={str(bool(m.enabled)):<5} "
                f"max_tokens={m.max_tokens:<5} timeout={m.timeout_seconds}s "
                f"weight={m.output_weight} key={key}{flag}"
            )
            print(f"       base_url={m.base_url}  upstream={m.upstream_model}")

        nokey = [m for m in models if not (m.api_key or "").strip() and m.enabled]
        if nokey:
            if disable_nokey:
                for m in nokey:
                    m.enabled = False
                    print(f"  → 已停用 {m.code}")
                await db.commit()
            else:
                print(f"\n  注意：{len(nokey)} 个启用的模型没有 Key，会被兜底选中并失败。")
                print("        加 --disable-nokey 可一键停用。")

        if keep:
            target = next((m for m in models if m.code == keep), None)
            if target is None:
                print(f"\n  --keep {keep}：库里没有这个模型，先跑 seed_ai.py --apply --update")
            else:
                changed = []
                for m in models:
                    if m.code != keep and m.enabled:
                        m.enabled = False
                        changed.append(m.code)
                if target.enabled is not True:
                    target.enabled = True
                    changed.append(f"{keep}（启用）")
                if changed:
                    await db.commit()
                    print(f"\n  → 只保留 {keep}，已处理：{', '.join(changed)}")
                else:
                    print(f"\n  → 已经是只启用 {keep}")

        packs = (
            await db.execute(select(AICreditPack).order_by(AICreditPack.sort_order))
        ).scalars().all()
        print()
        print("=" * 78)
        print("额度包")
        print("=" * 78)
        for p in packs:
            total = int(p.tokens or 0) + int(p.bonus or 0)
            per_m = round(float(p.price) / total * 1_000_000, 2) if total else 0.0
            star = " ★" if p.highlight else ""
            state = "启用" if p.enabled else "停用"
            print(
                f"  {p.name:<6}{star} {total:>13,} token  ¥{p.price:<8.2f} "
                f"¥{per_m:>7.2f}/百万  {state}  {p.tagline or ''}"
            )

        cfgs = (
            await db.execute(
                select(BotAIConfig).where(BotAIConfig.enabled.is_(True))
            )
        ).scalars().all()
        print()
        print("=" * 78)
        print(f"已开启 AI 的机器人：{len(cfgs)} 台")
        print("=" * 78)
        for c in cfgs:
            print(
                f"  bot={c.bot_id:<6} model={c.model_code or '(默认)'} "
                f"scenes={c.scenes} turns={c.context_turns} "
                f"daily={c.per_user_daily} /min={c.per_bot_minute}"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="查看内置 AI 运行状态")
    parser.add_argument(
        "--disable-nokey",
        action="store_true",
        help="停用没有配置 API Key 的模型",
    )
    parser.add_argument(
        "--keep",
        default="",
        metavar="CODE",
        help="只启用指定的模型，其余全部停用（切模型时用）",
    )
    args = parser.parse_args()
    asyncio.run(main(args.disable_nokey, args.keep))
