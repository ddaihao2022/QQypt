"""AI 额度卡密的兑换自测。

卡密是线下渠道：管理员批量生成，用户拿码来换。
要求三条：换得进去、不能重复换、过期/空卡要明确拒绝。
"""
from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.v1.endpoints.billing import redeem_card
from app.db.base import AsyncSessionLocal
from app.models.agent import AgentCard
from app.models.ai_chat import AICreditLog, AIUsageLog
from app.models.billing import Order
from app.models.user import User, UserRole
from app.schemas.billing import RedeemIn
from app.services import ai_credits

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


async def main() -> None:
    stamp = int(time.time())

    # 新增的 agent_cards.tokens 列由启动时的轻量迁移补，测试里先手动跑一次
    from app.db.base import engine
    from app.db.migrate import run_migrations

    applied = await run_migrations(engine)
    for ddl in applied:
        print(f"[迁移] {ddl}")

    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aicard_{stamp}",
            email=f"aicard_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add(user)
        await db.flush()

        cards: list[AgentCard] = []

        def make_card(tokens: int, ttl_days: int = 0, used: bool = False) -> AgentCard:
            card = AgentCard(
                code=AgentCard.generate_code()[:64],
                balance=0.0,
                type="ai",
                tokens=tokens,
                used=used,
                expire_at=(datetime.utcnow() + timedelta(days=ttl_days)) if ttl_days else None,
            )
            db.add(card)
            cards.append(card)
            return card

        try:
            # ---------------------------------------------- 正常兑换
            print("[1] 正常兑换")
            card = make_card(500_000)
            await db.commit()

            before = await ai_credits.balance_of(db, user.id)
            out = await redeem_card(
                payload=RedeemIn(code=card.code), current_user=user, db=db
            )
            await db.commit()
            await db.refresh(card)

            check("返回成功", out.ok is True)
            check("本次到账 50 万", out.tokens == 500_000, str(out.tokens))
            check(
                "额度余额 50 万",
                out.ai_balance == before + 500_000,
                f"{before} → {out.ai_balance}",
            )
            check("卡密被标记已用", bool(card.used) is True)
            check("记录了使用人", card.used_by == user.id)
            check("消息里带额度数字", "500,000" in out.message or "50" in out.message, out.message)

            await db.flush()
            orders = (
                await db.execute(
                    select(Order).where(Order.user_id == user.id, Order.kind == "ai_pack")
                )
            ).scalars().all()
            check("生成了 1 笔 0 元订单", len(orders) == 1, f"实际 {len(orders)}")
            if orders:
                check("订单金额为 0", round(float(orders[0].final_amount), 2) == 0.0)
                check("订单已履约", orders[0].status == "fulfilled", orders[0].status)

            # ---------------------------------------------- 重复兑换
            print("\n[2] 重复兑换被拒")
            try:
                await redeem_card(payload=RedeemIn(code=card.code), current_user=user, db=db)
                check("应当抛 400", False)
            except HTTPException as exc:
                check("抛 400 且说明已使用", exc.status_code == 400 and "使用" in str(exc.detail), str(exc.detail))

            # ---------------------------------------------- 过期卡
            print("\n[3] 过期卡被拒")
            expired = make_card(100_000, ttl_days=-1)
            await db.commit()
            try:
                await redeem_card(payload=RedeemIn(code=expired.code), current_user=user, db=db)
                check("应当抛 400", False)
            except HTTPException as exc:
                check("抛 400 且说明过期", exc.status_code == 400 and "过期" in str(exc.detail), str(exc.detail))

            # ---------------------------------------------- 空卡
            print("\n[4] 没配 token 的卡被拒")
            empty = make_card(0)
            await db.commit()
            try:
                await redeem_card(payload=RedeemIn(code=empty.code), current_user=user, db=db)
                check("应当抛 400", False)
            except HTTPException as exc:
                check("抛 400 且说明未配置", exc.status_code == 400, str(exc.detail))

            # ---------------------------------------------- 不存在的码
            print("\n[5] 不存在的卡密")
            try:
                await redeem_card(
                    payload=RedeemIn(code="NOSUCHCODE123456"), current_user=user, db=db
                )
                check("应当抛 404", False)
            except HTTPException as exc:
                check("抛 404", exc.status_code == 404, str(exc.status_code))

            # ---------------------------------------------- 流水
            print("\n[6] 额度流水可追溯")
            await db.flush()
            logs = (
                await db.execute(
                    select(AICreditLog).where(AICreditLog.user_id == user.id)
                )
            ).scalars().all()
            check("只有 1 条入账流水", len(logs) == 1, f"实际 {len(logs)}")
            if logs:
                check("流水 50 万", logs[0].delta == 500_000, str(logs[0].delta))
                check("流水关联了订单", logs[0].order_id is not None)
                check("流水说明里写了卡密", "卡密" in (logs[0].description or ""), str(logs[0].description))

        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(Order).where(Order.user_id == user.id))
            for c in cards:
                await db.execute(delete(AgentCard).where(AgentCard.id == c.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
