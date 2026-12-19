"""AI 额度：余额变动的唯一入口。

为什么不复用 ``core/wallet.py``：

- 钱包的单位是**元**，AI 额度的单位是**折合 token**，两者不能混着扣；
- 钱包是「钱」，退款要能原路退回；AI 额度是「用量」，退了只是加回余额；
- 扣减语义不同：钱包要求「先扣钱后交付」，AI 要求「先出结果后扣费」
  （上游失败不能收费），所以扣减发生在一次调用**之后**。

所有加减都必须走这里，保证「改余额」与「写流水」原子成对，
否则对账会出现「扣了额度没记录」或「有记录余额没变」。
"""
from __future__ import annotations

import logging
import json
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_chat import AICreditAccount, AICreditLog, AIUsageLog

logger = logging.getLogger(__name__)

__all__ = [
    "balance_of",
    "ensure_account",
    "grant",
    "refund",
    "snapshot",
    "try_consume",
]


async def ensure_account(session: AsyncSession, user_id: int) -> AICreditAccount:
    """拿到（必要时创建）账号的额度账户。

    用 ``ON CONFLICT DO NOTHING`` 而不是「先查后插」：
    同一个人两台机器人同时收到消息时会并发进来，先查后插必撞唯一键。
    """
    await session.execute(
        pg_insert(AICreditAccount)
        .values(user_id=user_id, balance=0, total_granted=0, total_used=0)
        .on_conflict_do_nothing(constraint="uq_ai_credit_user")
    )
    return (
        await session.execute(
            select(AICreditAccount).where(AICreditAccount.user_id == user_id)
        )
    ).scalar_one()


async def balance_of(session: AsyncSession, user_id: int) -> int:
    """当前额度余额（折合 token）。没账户就当 0，不隐式建行。"""
    row = (
        await session.execute(
            text("SELECT balance FROM ai_credit_accounts WHERE user_id = :uid"),
            {"uid": user_id},
        )
    ).first()
    return int(row[0]) if row else 0


async def grant(
    session: AsyncSession,
    user_id: int,
    tokens: int,
    *,
    kind: str = "grant",
    description: str = "",
    order_id: int | None = None,
) -> int:
    """入账。返回变动后的余额。调用方负责 commit。"""
    tokens = int(tokens)
    if tokens <= 0:
        raise ValueError("入账额度必须为正")

    await ensure_account(session, user_id)
    row = (
        await session.execute(
            text(
                "UPDATE ai_credit_accounts SET "
                "  balance = balance + :n, "
                "  total_granted = total_granted + :n, "
                "  updated_at = now() "
                "WHERE user_id = :uid RETURNING balance"
            ),
            {"n": tokens, "uid": user_id},
        )
    ).first()
    after = int(row[0]) if row else tokens

    session.add(
        AICreditLog(
            user_id=user_id,
            order_id=order_id,
            kind=kind,
            delta=tokens,
            balance_after=after,
            description=(description or "")[:300] or None,
        )
    )
    return after


async def try_consume(
    session: AsyncSession,
    user_id: int,
    tokens: int,
    *,
    description: str = "",
    kind: str = "consume",
) -> tuple[bool, int]:
    """原子扣额度。返回 ``(是否扣成功, 扣完后的余额)``。

    一条 ``UPDATE ... WHERE balance >= n RETURNING`` 完成，
    不做「先查后写」——并发事件下先查后写会扣成负数。

    ``kind`` 默认 ``consume``（用户真实调用）；管理员扣减传 ``adjust``，
    否则月度用量统计会把人工扣减算成用户消费。
    """
    tokens = max(1, int(tokens))

    row = (
        await session.execute(
            text(
                "UPDATE ai_credit_accounts SET "
                "  balance = balance - :n, "
                "  total_used = total_used + :n, "
                "  updated_at = now() "
                "WHERE user_id = :uid AND balance >= :n RETURNING balance"
            ),
            {"n": tokens, "uid": user_id},
        )
    ).first()

    if row is None:
        return False, await balance_of(session, user_id)

    after = int(row[0])
    session.add(
        AICreditLog(
            user_id=user_id,
            kind=kind,
            delta=-tokens,
            balance_after=after,
            description=(description or "")[:300] or None,
        )
    )
    return True, after


async def refund(
    session: AsyncSession,
    user_id: int,
    tokens: int,
    *,
    description: str = "调用失败退还",
) -> int:
    """上游失败 / 回复被拦时把额度还回去。"""
    tokens = int(tokens)
    if tokens <= 0:
        return await balance_of(session, user_id)

    row = (
        await session.execute(
            text(
                "UPDATE ai_credit_accounts SET "
                "  balance = balance + :n, "
                "  total_used = GREATEST(total_used - :n, 0), "
                "  updated_at = now() "
                "WHERE user_id = :uid RETURNING balance"
            ),
            {"n": tokens, "uid": user_id},
        )
    ).first()
    if row is None:
        return 0

    after = int(row[0])
    session.add(
        AICreditLog(
            user_id=user_id,
            kind="refund",
            delta=tokens,
            balance_after=after,
            description=(description or "")[:300] or None,
        )
    )
    return after


async def snapshot(session: AsyncSession, user_id: int) -> dict:
    """账户页要的口径：余额、本月消耗、调用次数、按机器人的分布。"""
    account = (
        await session.execute(
            text(
                "SELECT balance, total_granted, total_used "
                "FROM ai_credit_accounts WHERE user_id = :uid"
            ),
            {"uid": user_id},
        )
    ).first()

    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    usage = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(cost_tokens), 0) AS cost, "
                "       COUNT(*) AS calls, "
                "       COALESCE(SUM(tokens_in), 0) AS tin, "
                "       COALESCE(SUM(tokens_out), 0) AS tout "
                "FROM ai_usage_logs WHERE user_id = :uid AND created_at >= :since"
            ),
            {"uid": user_id, "since": month_start},
        )
    ).first()

    return {
        "balance": int(account[0]) if account else 0,
        "total_granted": int(account[1]) if account else 0,
        "total_used": int(account[2]) if account else 0,
        "month_cost": int(usage[0]) if usage else 0,
        "month_calls": int(usage[1]) if usage else 0,
        "month_tokens_in": int(usage[2]) if usage else 0,
        "month_tokens_out": int(usage[3]) if usage else 0,
        "month": month_start.strftime("%Y-%m"),
    }


def log_usage(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int,
    event_id: str | None,
    scene: str | None,
    model_code: str | None,
    tokens_in: int,
    tokens_out: int,
    cost_tokens: int,
    latency_ms: int | None,
    ok: bool,
    error: str | None = None,
    asker: str | None = None,
    question: str | None = None,
    answer: str | None = None,
    risk_level: str = "none",
    risk_reason: str | None = None,
    streamed: bool = False,
    kb_mode: str = "off",
    kb_hit: bool = False,
    kb_chunks: int = 0,
    kb_citations: list[dict] | str | None = None,
    rerank_used: bool = False,
    retrieval_ms: int | None = None,
) -> AIUsageLog:
    """写一条调用明细（不 commit，跟着调用方的事务走）。

    审计字段（question / answer / risk_*）是后加的：只记 token 数的话，
    管理员事后想知道「机器人到底回了什么」就只能猜。

    知识库字段（kb_* / rerank_used / retrieval_ms）记录这次回答用没用知识、
    哪些来源进了上下文以及答案最终展示了哪些来源，供命中率/成本/准确率报表聚合。
    来源用快照 JSON 保存：文件之后被改或被撤回，历史问答仍可核对当时的依据。
    """
    citations_text: str | None
    if isinstance(kb_citations, str):
        citations_text = kb_citations or None
    elif kb_citations:
        citations_text = json.dumps(kb_citations, ensure_ascii=False, separators=(",", ":"))
    else:
        citations_text = None

    row = AIUsageLog(
        user_id=user_id,
        bot_id=bot_id,
        event_id=(event_id or "")[:256] or None,
        scene=scene,
        model_code=(model_code or "")[:40] or None,
        asker=(asker or "")[:128] or None,
        tokens_in=int(tokens_in or 0),
        tokens_out=int(tokens_out or 0),
        cost_tokens=int(cost_tokens or 0),
        latency_ms=latency_ms,
        ok=ok,
        error=(error or "")[:300] or None,
        question=(question or "")[:2000] or None,
        answer=(answer or "")[:4000] or None,
        risk_level=(risk_level or "none")[:16],
        risk_reason=(risk_reason or "")[:300] or None,
        streamed=bool(streamed),
        kb_mode=(kb_mode or "off")[:16],
        kb_hit=bool(kb_hit),
        kb_chunks=max(0, int(kb_chunks or 0)),
        kb_citations=citations_text,
        rerank_used=bool(rerank_used),
        retrieval_ms=retrieval_ms,
    )
    session.add(row)
    return row
