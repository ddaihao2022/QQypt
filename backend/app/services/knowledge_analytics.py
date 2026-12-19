"""AI 问答质量报表：知识库命中率、人工正确性标注与单次 token 成本。

口径（全部按 UTC 自然日聚合，与前端「知识报表」契约一致）：

- 统计范围：``ai_usage_logs`` 中 ``user_id`` 为当前用户、``created_at >= UTC now - days``
  的调用，可按 ``bot_id`` 过滤；失败调用同样计入 calls / tokens / cost 与检索类计数。
- ``retrieval_attempts``：``kb_mode in (retrieval, fallback_full, miss)`` 的调用数。
- ``retrieval_hits``：上述调用中 ``kb_mode == "retrieval"`` 的数量；``fallback_full`` /
  ``miss`` 不算命中（回退全量没有检索成功）。
- ``hit_rate = retrieval_hits / retrieval_attempts``，分母为 0 返回 None。
- ``full_injection_calls``：``kb_mode == "full"`` 的调用数（``fallback_full`` 不算）。
- ``kb_calls``：``kb_hit`` 为 True（回答确实带上了知识库内容）的调用数。
- ``rerank_calls``：``rerank_used`` 为 True 的调用数。
- ``labeled_count`` / ``correct_count``：仅统计 ``ok=True`` 且带合法 ``correct/incorrect``
  标注的调用；``accuracy_rate = correct_count / labeled_count``，分母 0 返回 None。
- ``label_coverage = labeled_count / successful_calls``，分母 0 返回 None。
- ``citation_coverage``：``ok=True`` 且 ``kb_hit=True`` 的调用中，``kb_citations`` 解析后
  至少有一条 ``cited=True`` 的占比；分母 0 返回 None。空值 / 坏 JSON 按没有引用处理。
- ``avg_cost_per_call = cost_tokens / calls``；``avg_cost_per_success =
  cost_tokens / successful_calls``；分母 0 返回 None。cost_tokens 是折合 token
  （见 ``models.ai_chat`` 顶部说明），不是人民币。
- 空值兼容：``kb_mode`` 为空按 ``off``，布尔为空按 False，数值为空按 0。

关于大字段：聚合只让数据库返回计数 / 求和，以及计算引用覆盖必需的 ``kb_citations``；
不会把全量 ``answer`` / ``question`` 拉进聚合。``recent`` 明细单独查询并限制条数。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_chat import AIAnswerFeedback, AIUsageLog
from app.models.bot import Bot

__all__ = [
    "VALID_LABELS",
    "build_report",
    "upsert_feedback",
    "delete_feedback",
]

#: 参与「检索尝试」的 kb_mode：大库检索命中 / 检索未命中退回全量 / 检索未命中无兜底。
ATTEMPT_MODES: tuple[str, ...] = ("retrieval", "fallback_full", "miss")
#: 合法的人工标注。
VALID_LABELS: frozenset[str] = frozenset({"correct", "incorrect"})


# ---------------------------------------------------------------- 小工具


def _iso_utc(value: datetime | None) -> str | None:
    """数据库里的无时区时间按 UTC 理解，输出带 Z 的 ISO 字符串。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat() + "Z"


def _rate(numerator: int, denominator: int) -> float | None:
    """比率统一返回 0..1 的 float；分母为 0 时返回 None（前端显示「暂无数据」）。"""
    if not denominator:
        return None
    return numerator / denominator


def _day_key(value: Any) -> str:
    """把 PostgreSQL date / datetime 统一成 ``YYYY-MM-DD``。"""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _parse_citations(raw: Any) -> list[Any]:
    """把 ``kb_citations`` 的 JSON 文本解析成 list；None / 坏数据一律返回 []。

    老快照可能缺 ``cited`` 字段，这里补成 False，前端可以直接当 bool 使用；
    只有 JSON 里明确是布尔 true 才算「已在答案里标注来源」。
    """
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, (list, tuple)):
        return []
    citations: list[Any] = []
    for item in raw:
        if isinstance(item, dict):
            entry = dict(item)
            entry["cited"] = entry.get("cited") is True
            citations.append(entry)
        else:
            citations.append(item)
    return citations


def _has_cited(citations: Iterable[Any]) -> bool:
    """citations 里是否至少有一条 cited=True。"""
    return any(
        isinstance(item, dict) and item.get("cited") is True for item in citations
    )


def _bot_display_name(bot_id: int, raw_name: Any) -> str:
    """by_bot / recent 统一用 Bot.bot_name；机器人已删除或没起名时给可读兜底。"""
    if isinstance(raw_name, str):
        name = raw_name.strip()
        if name:
            return name
    return f"机器人 #{bot_id}"


def _coverage(bucket: list[int] | None) -> float | None:
    """bucket = [分母（ok 且 kb_hit 的调用数）, 分子（其中至少一条 cited=True）]。"""
    if not bucket or not bucket[0]:
        return None
    return _rate(bucket[1], bucket[0])


# ---------------------------------------------------------------- 聚合


def _aggregate_stmt(
    group_exprs: list[Any], conditions: list[Any], user_id: int
):
    """只 SELECT 聚合所需的列，绝不把 answer / question / kb_citations 带进聚合。"""
    mode = func.coalesce(AIUsageLog.kb_mode, "off")
    return (
        select(
            *group_exprs,
            func.count().label("calls"),
            func.count()
            .filter(AIUsageLog.ok.is_(True))
            .label("successful_calls"),
            func.coalesce(func.sum(AIUsageLog.tokens_in), 0).label("tokens_in"),
            func.coalesce(func.sum(AIUsageLog.tokens_out), 0).label("tokens_out"),
            func.coalesce(func.sum(AIUsageLog.cost_tokens), 0).label("cost_tokens"),
            # 所有检索尝试（含失败调用）
            func.count()
            .filter(mode.in_(ATTEMPT_MODES))
            .label("retrieval_attempts"),
            # 仅真正检索命中的 retrieval；fallback_full / miss 不算
            func.count()
            .filter(mode == "retrieval")
            .label("retrieval_hits"),
            func.count()
            .filter(mode == "full")
            .label("full_injection_calls"),
            func.count()
            .filter(AIUsageLog.kb_hit.is_(True))
            .label("kb_calls"),
            func.count()
            .filter(AIUsageLog.rerank_used.is_(True))
            .label("rerank_calls"),
            # 标注只认成功调用 + 合法标签；失败调用上误点的标注不污染准确率
            func.count(AIAnswerFeedback.id)
            .filter(
                and_(
                    AIUsageLog.ok.is_(True),
                    AIAnswerFeedback.label.in_(tuple(VALID_LABELS)),
                )
            )
            .label("labeled_count"),
            func.count(AIAnswerFeedback.id)
            .filter(
                and_(
                    AIUsageLog.ok.is_(True),
                    AIAnswerFeedback.label == "correct",
                )
            )
            .label("correct_count"),
        )
        .select_from(AIUsageLog)
        .outerjoin(
            AIAnswerFeedback,
            and_(
                AIAnswerFeedback.log_id == AIUsageLog.id,
                AIAnswerFeedback.user_id == user_id,
            ),
        )
        .where(*conditions)
    )


def _metrics_from_row(row: Any) -> dict[str, Any]:
    """把一个聚合结果行翻译成报表指标（不含 citation_coverage，调用方补）。"""
    calls = int(row.calls or 0)
    successful_calls = int(row.successful_calls or 0)
    tokens_in = int(row.tokens_in or 0)
    tokens_out = int(row.tokens_out or 0)
    cost_tokens = int(row.cost_tokens or 0)
    retrieval_attempts = int(row.retrieval_attempts or 0)
    retrieval_hits = int(row.retrieval_hits or 0)
    labeled_count = int(row.labeled_count or 0)
    correct_count = int(row.correct_count or 0)
    return {
        "calls": calls,
        "successful_calls": successful_calls,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_tokens": cost_tokens,
        "avg_cost_per_call": _rate(cost_tokens, calls),
        "avg_cost_per_success": _rate(cost_tokens, successful_calls),
        "retrieval_attempts": retrieval_attempts,
        "retrieval_hits": retrieval_hits,
        "hit_rate": _rate(retrieval_hits, retrieval_attempts),
        "full_injection_calls": int(row.full_injection_calls or 0),
        "kb_calls": int(row.kb_calls or 0),
        "rerank_calls": int(row.rerank_calls or 0),
        "labeled_count": labeled_count,
        "correct_count": correct_count,
        "accuracy_rate": _rate(correct_count, labeled_count),
        "label_coverage": _rate(labeled_count, successful_calls),
    }


# ---------------------------------------------------------------- 报表


async def build_report(
    session: AsyncSession,
    user_id: int,
    bot_id: int | None = None,
    days: int = 30,
    recent_limit: int = 20,
) -> dict[str, Any]:
    """组装用户的 AI 问答质量报表。

    Args:
        session: 异步数据库会话。
        user_id: 机器人主人（= ``ai_usage_logs.user_id``）；只统计该用户的日志。
        bot_id: 可选，只看某台机器人。
        days: 时间窗口，``since = UTC now - days``（含边界）。
        recent_limit: ``recent`` 返回的最新条数；<=0 时返回空列表（不查明细）。

    Returns:
        含 ``since / until / days / bot_id / summary / by_day / by_bot / recent`` 的 dict。
        ``by_day`` 按 UTC 日期升序，元素形如 ``{"date": "YYYY-MM-DD", **指标}``；
        ``by_bot`` 按 bot_id 升序，元素形如 ``{"bot_id", "bot_name", **指标}``。
        所有比率都是 0..1 的 float 或 None。
    """
    now = datetime.utcnow()
    since = now - timedelta(days=days)
    conditions: list[Any] = [
        AIUsageLog.user_id == user_id,
        AIUsageLog.created_at >= since,
    ]
    if bot_id is not None:
        conditions.append(AIUsageLog.bot_id == bot_id)

    # 1) 总览：一条聚合查询，只返回计数 / 求和。
    overall_row = (
        await session.execute(_aggregate_stmt([], conditions, user_id))
    ).one()
    summary = _metrics_from_row(overall_row)

    # 2) 按 UTC 日期 / 按机器人：同样只取聚合列。
    day_expr = func.date(AIUsageLog.created_at).label("day")
    day_rows = (
        await session.execute(
            _aggregate_stmt([day_expr], conditions, user_id)
            .group_by(day_expr)
            .order_by(day_expr.asc())
        )
    ).all()

    bot_expr = AIUsageLog.bot_id.label("bot_id")
    bot_rows = (
        await session.execute(
            _aggregate_stmt([bot_expr], conditions, user_id)
            .group_by(AIUsageLog.bot_id)
            .order_by(AIUsageLog.bot_id.asc())
        )
    ).all()

    # 3) 引用覆盖：只取成功且 kb_hit 的 kb_citations（以及分组键），逐条判断
    #    是否至少含一条 cited=True；坏 JSON 当没有引用。answer 等大字段不参与。
    overall_cited: list[int] = [0, 0]  # [分母, 分子]
    day_cited: dict[str, list[int]] = {}
    bot_cited: dict[int, list[int]] = {}
    citation_rows = (
        await session.execute(
            select(
                func.date(AIUsageLog.created_at).label("day"),
                AIUsageLog.bot_id.label("bot_id"),
                AIUsageLog.kb_citations,
            ).where(
                *conditions,
                AIUsageLog.ok.is_(True),
                AIUsageLog.kb_hit.is_(True),
            )
        )
    ).all()
    for crow in citation_rows:
        cited = _has_cited(_parse_citations(crow.kb_citations))
        overall_cited[0] += 1
        if cited:
            overall_cited[1] += 1
        day_bucket = day_cited.setdefault(_day_key(crow.day), [0, 0])
        day_bucket[0] += 1
        bot_bucket = bot_cited.setdefault(int(crow.bot_id), [0, 0])
        bot_bucket[0] += 1
        if cited:
            day_bucket[1] += 1
            bot_bucket[1] += 1

    summary["citation_coverage"] = _coverage(overall_cited)

    by_day: list[dict[str, Any]] = []
    for row in day_rows:
        key = _day_key(row.day)
        metrics = _metrics_from_row(row)
        metrics["citation_coverage"] = _coverage(day_cited.get(key))
        by_day.append({"date": key, **metrics})

    # 机器人名称单独取（不把 Bot 的其它字段带进聚合）；已删除的机器人给兜底名。
    bot_ids = [int(row.bot_id) for row in bot_rows]
    bot_names: dict[int, Any] = {}
    if bot_ids:
        name_rows = (
            await session.execute(
                select(Bot.id, Bot.bot_name).where(Bot.id.in_(bot_ids))
            )
        ).all()
        bot_names = {int(r.id): r.bot_name for r in name_rows}

    by_bot: list[dict[str, Any]] = []
    for row in bot_rows:
        key = int(row.bot_id)
        metrics = _metrics_from_row(row)
        metrics["citation_coverage"] = _coverage(bot_cited.get(key))
        by_bot.append(
            {
                "bot_id": key,
                "bot_name": _bot_display_name(key, bot_names.get(key)),
                **metrics,
            }
        )

    # 4) 最近问答明细：单独查询并 LIMIT；这是唯一读取 question / answer 的地方。
    limit = max(0, int(recent_limit))
    recent: list[dict[str, Any]] = []
    if limit:
        recent_rows = (
            await session.execute(
                select(
                    AIUsageLog.id,
                    AIUsageLog.bot_id,
                    Bot.bot_name.label("bot_name"),
                    AIUsageLog.created_at,
                    AIUsageLog.question,
                    AIUsageLog.answer,
                    AIUsageLog.model_code,
                    AIUsageLog.tokens_in,
                    AIUsageLog.tokens_out,
                    AIUsageLog.cost_tokens,
                    AIUsageLog.kb_mode,
                    AIUsageLog.kb_hit,
                    AIUsageLog.kb_chunks,
                    AIUsageLog.rerank_used,
                    AIUsageLog.retrieval_ms,
                    AIUsageLog.ok,
                    AIUsageLog.error,
                    AIUsageLog.kb_citations,
                    AIAnswerFeedback.label.label("fb_label"),
                    AIAnswerFeedback.note.label("fb_note"),
                    AIAnswerFeedback.updated_at.label("fb_updated_at"),
                    AIAnswerFeedback.created_at.label("fb_created_at"),
                )
                .select_from(AIUsageLog)
                .outerjoin(Bot, Bot.id == AIUsageLog.bot_id)
                .outerjoin(
                    AIAnswerFeedback,
                    and_(
                        AIAnswerFeedback.log_id == AIUsageLog.id,
                        AIAnswerFeedback.user_id == user_id,
                    ),
                )
                .where(*conditions)
                .order_by(AIUsageLog.created_at.desc(), AIUsageLog.id.desc())
                .limit(limit)
            )
        ).all()
        for row in recent_rows:
            items = _parse_citations(row.kb_citations)
            feedback: dict[str, Any] | None = None
            if row.fb_label is not None:
                feedback = {
                    "label": row.fb_label,
                    "note": row.fb_note,
                    "updated_at": _iso_utc(
                        row.fb_updated_at or row.fb_created_at
                    ),
                }
            rid = int(row.id)
            rbot_id = int(row.bot_id)
            recent.append(
                {
                    "id": rid,
                    "bot_id": rbot_id,
                    "bot_name": _bot_display_name(rbot_id, row.bot_name),
                    "created_at": _iso_utc(row.created_at),
                    "question": row.question,
                    "answer": row.answer,
                    "model_code": row.model_code,
                    "tokens_in": int(row.tokens_in or 0),
                    "tokens_out": int(row.tokens_out or 0),
                    "cost_tokens": int(row.cost_tokens or 0),
                    "kb_mode": row.kb_mode or "off",
                    "kb_hit": bool(row.kb_hit),
                    "kb_chunks": int(row.kb_chunks or 0),
                    "rerank_used": bool(row.rerank_used),
                    "retrieval_ms": row.retrieval_ms,
                    "ok": bool(row.ok),
                    "error": row.error,
                    "citations": items,
                    # 前端「来源卡片」据此提示「有来源但未在答案中标注」；
                    # 与 citation_coverage 同口径：只认 JSON 里显式 cited=True。
                    "cited": _has_cited(items),
                    "feedback": feedback,
                }
            )

    return {
        "since": _iso_utc(since),
        "until": _iso_utc(now),
        "days": days,
        "bot_id": bot_id,
        "summary": summary,
        "by_day": by_day,
        "by_bot": by_bot,
        "recent": recent,
    }


# ---------------------------------------------------------------- 人工标注


async def upsert_feedback(
    session: AsyncSession,
    user_id: int,
    log_id: int,
    label: str,
    note: str | None = None,
) -> AIAnswerFeedback:
    """新建或更新一条人工正确性标注（一个日志最多一条，重复标注原地更新）。

    - ``label`` 必须是 ``correct`` / ``incorrect``，否则抛 ``ValueError``；
    - 日志不存在或不属于该用户抛 ``LookupError``（不泄露别人的日志是否存在）；
    - ``note`` 允许为 None；重复标注时按本次传入的 note 覆盖（可清空旧备注）；
    - 成功时提交事务并返回 ``AIAnswerFeedback``。
    """
    if label not in VALID_LABELS:
        raise ValueError("label 必须是 correct 或 incorrect")

    # 锁住日志行：同一日志的并发首次标注串行化，避免撞 log_id 唯一约束。
    owner_log_id = await session.scalar(
        select(AIUsageLog.id)
        .where(AIUsageLog.id == log_id, AIUsageLog.user_id == user_id)
        .with_for_update()
    )
    if owner_log_id is None:
        raise LookupError("问答日志不存在或不属于当前用户")

    now = datetime.utcnow()
    feedback = await session.scalar(
        select(AIAnswerFeedback).where(AIAnswerFeedback.log_id == log_id)
    )
    if feedback is None:
        feedback = AIAnswerFeedback(
            log_id=log_id,
            user_id=user_id,
            label=label,
            note=note,
            created_at=now,
            updated_at=now,
        )
        session.add(feedback)
    else:
        # 日志归属已校验；feedback.user_id 以日志主人为准（修复历史脏数据）。
        feedback.user_id = user_id
        feedback.label = label
        feedback.note = note
        feedback.updated_at = now

    await session.commit()
    await session.refresh(feedback)
    return feedback


async def delete_feedback(
    session: AsyncSession,
    user_id: int,
    log_id: int,
) -> bool:
    """清除当前用户对某条日志的标注；确实删掉一行返回 True，否则 False。"""
    result = await session.execute(
        delete(AIAnswerFeedback).where(
            AIAnswerFeedback.log_id == log_id,
            AIAnswerFeedback.user_id == user_id,
        )
    )
    deleted = bool(result.rowcount and result.rowcount > 0)
    await session.commit()
    return deleted
