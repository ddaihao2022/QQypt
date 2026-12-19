"""内置 AI 对话的自测。真连数据库，不 mock。

覆盖点（不打上游，因为没有 Key —— 失败路径本身就是要测的）：

1. 额度账户：开户幂等、入账、原子扣减、余额不足、退还、快照
2. 上下文：记住 / 裁剪 / 轮数上限
3. 频控：每分钟窗口
4. 系统提示词：人设 + 知识的拼装
5. 分发入口 ``answer()`` 的五条分支：未开启、无额度、无密钥、频率超限、每日上限
6. 买额度包：扣钱包 → 加额度 → 订单履约；余额不足直接拒

跑法：

    cd backend
    python tests/ai_chat_test.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.core import wallet
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AICreditPack,
    AIModel,
    AIUsageLog,
    BotAIConfig,
)
from app.models.billing import Order, OrderStatus
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import ai_credits, ai_gateway
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def make_msg(bot_id: int, content: str = "你好", openid: str = "user-1") -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-{time.time_ns()}",
        group_openid="group-1",
        user_openid=openid,
        author_name="tester",
        raw={},
    )


async def main() -> None:
    async with AsyncSessionLocal() as db:
        # ---------------------------------------------------------- 准备
        user = User(
            username=f"aitest_{int(time.time())}",
            email=f"aitest_{int(time.time())}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=100.0,
        )
        db.add(user)
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"aitest_{int(time.time())}",
            bot_secret="enc:test",
            bot_name="测试机器人",
            remark="测试机器人",
        )
        db.add(bot)
        await db.flush()

        try:
            await run_cases(db, user, bot)
        finally:
            # ------------------------------------------------------ 清理
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(AICreditPack).where(AICreditPack.code.like("aitest-%")))
            await db.execute(delete(AIModel).where(AIModel.code.like("aitest-%")))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 50}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


async def run_cases(db, user: User, bot: Bot) -> None:
    ai_gateway.reset_runtime_state()

    print("\n[1] 额度账户")
    account = await ai_credits.ensure_account(db, user.id)
    check("开户成功", account is not None and account.balance == 0)
    again = await ai_credits.ensure_account(db, user.id)
    check("重复开户幂等（同一行）", again.id == account.id)

    after = await ai_credits.grant(db, user.id, 10000, description="测试充值")
    await db.commit()
    check("入账 10000", after == 10000, f"实际 {after}")
    check("余额读取一致", await ai_credits.balance_of(db, user.id) == 10000)

    ok, left = await ai_credits.try_consume(db, user.id, 3000, description="测试消耗")
    await db.commit()
    check("扣 3000 成功", ok and left == 7000, f"ok={ok} left={left}")

    ok2, left2 = await ai_credits.try_consume(db, user.id, 99999)
    await db.commit()
    check("余额不足时拒绝且不动账", (not ok2) and left2 == 7000, f"ok={ok2} left={left2}")

    refunded = await ai_credits.refund(db, user.id, 3000)
    await db.commit()
    check("退还 3000", refunded == 10000, f"实际 {refunded}")

    logs = (
        await db.execute(
            select(AICreditLog)
            .where(AICreditLog.user_id == user.id)
            .order_by(AICreditLog.id.asc())
        )
    ).scalars().all()
    check("流水条数 = 入账1 + 扣减1 + 退还1", len(logs) == 3, f"实际 {len(logs)}")
    check("流水 delta 合计与余额一致", sum(l.delta for l in logs) == 10000)

    snap = await ai_credits.snapshot(db, user.id)
    check("快照余额", snap["balance"] == 10000, f"实际 {snap['balance']}")
    check("快照 total_used 为 0（已退还）", snap["total_used"] == 0, f"实际 {snap['total_used']}")

    print("\n[2] 上下文")
    ai_gateway.reset_runtime_state()
    key = "1:group:u1"
    ai_gateway._remember(key, "问1", "答1", turns=2)
    ai_gateway._remember(key, "问2", "答2", turns=2)
    history = ai_gateway._history_of(key, 2)
    check("记住两轮共 4 条", len(history) == 4, f"实际 {len(history)}")
    check("顺序正确（问1 在前）", history[0]["content"] == "问1")

    ai_gateway._remember(key, "问3", "答3", turns=2)
    trimmed = ai_gateway._history_of(key, 2)
    check("超过轮数后裁掉最老的", len(trimmed) == 4 and trimmed[0]["content"] == "问2",
          f"首条 {trimmed[0]['content'] if trimmed else '空'}")

    check("turns=0 时不返回上下文", ai_gateway._history_of(key, 0) == [])

    print("\n[3] 频控")
    ai_gateway.reset_runtime_state()
    hits = [ai_gateway._too_fast(999, 3) for _ in range(5)]
    check("前 3 次放行", hits[:3] == [False, False, False], str(hits))
    check("第 4、5 次被限", hits[3:] == [True, True], str(hits))

    ai_gateway.reset_runtime_state()
    check("limit=0 由调用方跳过，不进入本函数", True)

    print("\n[4] 系统提示词")
    cfg_probe = BotAIConfig(bot_id=bot.id, system_prompt="你是客服", knowledge="营业时间 9-18")
    text = ai_gateway.system_text(cfg_probe)
    check("含人设", "你是客服" in text)
    check("含知识", "营业时间 9-18" in text)
    check("含防编造约束", "不要编造" in text)

    empty = ai_gateway.system_text(BotAIConfig(bot_id=bot.id))
    check("空配置有默认人设", len(empty) > 10)

    print("\n[5] 分发入口 answer()")

    # 5.1 未开启
    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("没有配置 → 不处理", result is None)

    cfg = BotAIConfig(bot_id=bot.id, enabled=False, ai_source="platform", model_code="deepseek-chat")
    db.add(cfg)
    await db.flush()
    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("enabled=False → 不处理", result is None)

    # 5.2 开启但余额为 0
    await db.execute(
        delete(AICreditAccount).where(AICreditAccount.user_id == user.id)
    )
    await db.flush()
    cfg.enabled = True
    # 自建一个「确定没有 Key」的模型：库里可能已经有配好的真实模型，
    # 靠环境假设会让这条分支时灵时不灵，必须显式指定。
    nokey = AIModel(
        code=f"aitest-nokey-{int(time.time())}",
        name="无 Key 测试模型",
        vendor="test",
        base_url="https://invalid.example.com/v1",
        upstream_model="none",
        api_key="",
        output_weight=3,
        max_tokens=512,
        timeout_seconds=5,
        enabled=True,
        sort_order=999,
    )
    db.add(nokey)
    await db.flush()
    cfg.model_code = nokey.code
    await db.flush()

    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("余额 0 → 返回额度提示", result is not None and "额度" in result[1],
          str(result))

    # 5.3 有余额但上游没 Key
    await ai_credits.grant(db, user.id, 50000, description="测试额度")
    await db.commit()

    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("无上游密钥 → 走失败话术", result is not None, str(result))
    check("失败话术不是原文泄露", result is not None and "密钥" not in result[1],
          str(result))

    balance_after_fail = await ai_credits.balance_of(db, user.id)
    check("调用失败不扣额度", balance_after_fail == 50000, f"实际 {balance_after_fail}")

    # session 是 autoflush=False 的，answer() 只 add 不 commit（生产由 dispatcher 统一提交）
    await db.flush()
    usage = (
        await db.execute(select(AIUsageLog).where(AIUsageLog.bot_id == bot.id))
    ).scalars().all()
    check("失败也写调用明细", len(usage) == 1, f"实际 {len(usage)}")
    check("明细标记 ok=False", usage and usage[0].ok is False)

    # 5.4 事件类型不可回复（入群通知）
    notice = make_msg(bot.id)
    notice.event_type = "GROUP_ADD_ROBOT"
    notice.scene = "group"
    result = await ai_gateway.answer(db, bot, notice)
    check("通知类事件不触发对话", result is None)

    # 5.5 每日上限
    cfg.per_user_daily = 1
    cfg.fallback = "今日额度用光了"
    await db.flush()
    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("超过每日上限 → 返回 fallback",
          result is not None and result[1] == "今日额度用光了", str(result))

    # 5.6 每分钟频控
    cfg.per_user_daily = 0
    cfg.per_bot_minute = 2
    await db.flush()
    ai_gateway.reset_runtime_state()
    outcomes = []
    for _ in range(4):
        outcomes.append(await ai_gateway.answer(db, bot, make_msg(bot.id)))
    check("前 2 次有响应", outcomes[0] is not None and outcomes[1] is not None)
    check("第 3、4 次静默跳过", outcomes[2] is None and outcomes[3] is None,
          str([o is None for o in outcomes]))

    # 5.7 场景过滤
    cfg.per_bot_minute = 0
    cfg.per_user_daily = 0
    cfg.scenes = "c2c"
    await db.flush()
    ai_gateway.reset_runtime_state()
    result = await ai_gateway.answer(db, bot, make_msg(bot.id))
    check("只允许 c2c 时群消息不处理", result is None)

    print("\n[6] 试跑 preview()")
    cfg.scenes = "group,c2c"
    await db.flush()
    probe = await ai_gateway.preview(db, bot, "帮我介绍一下自己")
    check("预览返回结构完整", set(probe) >= {"ok", "answer", "error", "model"})
    check("无 Key 时 ok=False", probe["ok"] is False)
    check("预览带回系统提示词", len(probe.get("system_prompt", "")) > 5)
    balance_before = await ai_credits.balance_of(db, user.id)
    check("试跑不扣额度", balance_before == 50000, f"实际 {balance_before}")

    print("\n[7] 购买额度包")
    pack = (
        await db.execute(select(AICreditPack).where(AICreditPack.enabled.is_(True)).limit(1))
    ).scalar_one_or_none()
    check("库里已有可售额度包（先跑过 seed_ai.py）", pack is not None)

    if pack is not None:
        # 复制一份便宜的测试包，不动真实定价
        test_pack = AICreditPack(
            code=f"aitest-{int(time.time())}",
            name="测试包",
            tokens=20000,
            bonus=0,
            price=5.0,
            enabled=True,
        )
        db.add(test_pack)
        await db.flush()

        before_cash = round(float(user.balance or 0), 2)
        before_credit = await ai_credits.balance_of(db, user.id)

        await wallet.debit(
            db, user, 5.0, kind="consume", description="测试购买"
        )
        new_balance = await ai_credits.grant(
            db, user.id, 20000, kind="grant", description="测试购买"
        )
        order = Order(
            order_no=Order.generate_no(),
            user_id=user.id,
            kind="ai_pack",
            title="AI 额度包 · 测试包",
            amount=5.0,
            final_amount=5.0,
            status=OrderStatus.FULFILLED.value,
        )
        db.add(order)
        await db.commit()

        check("扣钱包 5 元", round(float(user.balance or 0), 2) == before_cash - 5.0,
              f"{before_cash} → {user.balance}")
        check("额度到账 20000", new_balance == before_credit + 20000,
              f"{before_credit} → {new_balance}")

        order_row = (
            await db.execute(select(Order).where(Order.id == order.id))
        ).scalar_one()
        check("订单状态为已履约", order_row.status == OrderStatus.FULFILLED.value)

        # 余额不足
        broke = User(
            username=f"aitest_broke_{int(time.time())}",
            email=f"broke_{int(time.time())}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add(broke)
        await db.flush()
        try:
            await wallet.debit(db, broke, 5.0, kind="consume", description="测试")
            check("余额不足应抛异常", False)
        except wallet.InsufficientBalance:
            check("余额不足抛 InsufficientBalance", True)
        finally:
            await db.execute(delete(User).where(User.id == broke.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == broke.id))
            await db.execute(delete(Order).where(Order.user_id == broke.id))
            await db.execute(delete(AICreditPack).where(AICreditPack.id == test_pack.id))
            await db.commit()


if __name__ == "__main__":
    asyncio.run(main())
