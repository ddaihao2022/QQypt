"""AI 额度包的支付链路自测。

要验证的核心不是「能不能付款」，而是**会不会重复扣钱**：

- 扫码路径：网关收到钱 → 回调 `_mark_paid_and_fulfill` → 只加额度，**余额一分不动**
- 余额路径：`_pay_with_balance` → 扣一次余额 → 加额度
- 0 元包：直接发货

之前 `_mark_paid_and_fulfill` 的扣款豁免列表里只有 recharge / plan，
AI 订单如果走网关直付，回调时会被再扣一遍余额 —— 那是用户被扣两次钱。

跑法：

    cd backend
    python tests/ai_pack_payment_test.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.api.v1.endpoints.billing import _mark_paid_and_fulfill, _pay_with_balance
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AICreditPack, AIUsageLog
from app.models.billing import Ledger, Order, OrderKind, OrderStatus
from app.models.user import User, UserRole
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


def make_order(user_id: int, pack: AICreditPack, quantity: int, price: float) -> Order:
    return Order(
        order_no=Order.generate_no(),
        user_id=user_id,
        kind=OrderKind.AI_PACK.value,
        target_id=pack.id,
        target_snapshot=(
            '{"pack_id":%d,"code":"%s","name":"%s","tokens":%d,"bonus":%d,"quantity":%d}'
            % (pack.id, pack.code, pack.name, int(pack.tokens), int(pack.bonus), quantity)
        ),
        title=f"AI 额度包 · {pack.name} × {quantity}",
        amount=price,
        discount=1.0,
        final_amount=price,
        status=OrderStatus.PENDING.value,
        provider="yipay",
    )


async def main() -> None:
    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aipay_{stamp}",
            email=f"aipay_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=100.0,   # 钱包里有 100 元
        )
        db.add(user)
        await db.flush()

        pack = AICreditPack(
            code=f"aipay-{stamp}",
            name="支付测试包",
            tokens=1_000_000,
            bonus=0,
            price=20.0,
            enabled=True,
        )
        db.add(pack)
        await db.flush()

        try:
            # ---------------------------------------------- 扫码路径
            print("[1] 扫码支付：网关回调后只加额度，不碰余额")
            order = make_order(user.id, pack, 1, 20.0)
            db.add(order)
            await db.commit()

            cash_before = round(float(user.balance or 0), 2)
            credit_before = await ai_credits.balance_of(db, user.id)

            check("下单后订单是待支付", order.status == OrderStatus.PENDING.value, order.status)
            check("下单后余额未动", round(float(user.balance or 0), 2) == cash_before)
            check("下单后额度未动", await ai_credits.balance_of(db, user.id) == credit_before)

            note = await _mark_paid_and_fulfill(db, order)
            await db.commit()
            await db.refresh(user)

            check("履约成功", order.status == OrderStatus.FULFILLED.value, order.status)
            check("结果说明里有额度", "AI 额度" in note, note)
            check(
                "★ 余额没被扣（这是双重扣款的防线）",
                round(float(user.balance or 0), 2) == cash_before,
                f"{cash_before} → {user.balance}",
            )
            check(
                "额度 +100 万",
                await ai_credits.balance_of(db, user.id) == credit_before + 1_000_000,
                str(await ai_credits.balance_of(db, user.id)),
            )

            # ---------------------------------------------- 余额路径
            print("\n[2] 余额支付：只扣一次")
            order2 = make_order(user.id, pack, 2, 40.0)
            db.add(order2)
            await db.commit()

            cash_before2 = round(float(user.balance or 0), 2)
            credit_before2 = await ai_credits.balance_of(db, user.id)

            await _pay_with_balance(db, user, order2)
            await db.commit()
            await db.refresh(user)

            check("订单已履约", order2.status == OrderStatus.FULFILLED.value, order2.status)
            check(
                "余额精确扣 40",
                round(float(user.balance or 0), 2) == round(cash_before2 - 40.0, 2),
                f"{cash_before2} → {user.balance}",
            )
            check(
                "额度 +200 万（2 份）",
                await ai_credits.balance_of(db, user.id) == credit_before2 + 2_000_000,
                str(await ai_credits.balance_of(db, user.id)),
            )

            # ---------------------------------------------- 幂等
            print("\n[3] 重复回调不再发货（网关会重推）")
            cash_before3 = round(float(user.balance or 0), 2)
            credit_before3 = await ai_credits.balance_of(db, user.id)
            # 真实场景：订单已经是 fulfilled，网关又推一次同样的通知
            check("前置状态是已履约", order2.status == OrderStatus.FULFILLED.value, order2.status)
            note3 = await _mark_paid_and_fulfill(db, order2)
            await db.commit()
            await db.refresh(user)
            check("重复履约被识别为已履约", "已履约" in note3, note3)
            check(
                "额度不再增加",
                await ai_credits.balance_of(db, user.id) == credit_before3,
                str(await ai_credits.balance_of(db, user.id)),
            )
            check(
                "重复履约也没有扣余额",
                round(float(user.balance or 0), 2) == cash_before3,
                f"{cash_before3} → {user.balance}",
            )

            # ---------------------------------------------- 流水
            print("\n[4] 流水可对账")
            logs = (
                await db.execute(
                    select(AICreditLog)
                    .where(AICreditLog.user_id == user.id)
                    .order_by(AICreditLog.id.asc())
                )
            ).scalars().all()
            granted = sum(l.delta for l in logs if l.kind == "grant")
            check("入账流水合计 = 100万 + 200万（重复回调未入账）", granted == 3_000_000, f"{granted:,}")
            check("流水 2 条（对应两笔真实履约）", len(logs) == 2, str(len(logs)))
            check(
                "流水都关联了订单",
                all(l.order_id is not None for l in logs),
            )

        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(Ledger).where(Ledger.user_id == user.id))
            await db.execute(delete(Order).where(Order.user_id == user.id))
            await db.execute(delete(AICreditPack).where(AICreditPack.id == pack.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
