"""知识报表服务自测：口径、None 分母、标注、引用覆盖、时窗与清理。

直接调 ``app.services.knowledge_analytics`` 的 ``build_report`` /
``upsert_feedback`` / ``delete_feedback``，不走 HTTP 鉴权。

用法（在 backend 目录，先确保本地 PG 可用）：
    .\\venv\\Scripts\\python.exe tests\\ai_quality_report_test.py

脚本自己建数据、最后清理；使用独立用户，不依赖也不改动已有业务数据。
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows 下默认 GBK 控制台打不出 ✓；统一用 UTF-8 输出，跑测试不因终端编码挂掉。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from sqlalchemy import delete, func, select

from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import AIAnswerFeedback, AIUsageLog
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services.knowledge_analytics import (
    build_report,
    delete_feedback,
    upsert_feedback,
)

PASS = 0
FAIL = 0
_MISSING = object()


def check(name: str, cond: Any, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def check_metrics(prefix: str, actual: dict, expected: dict) -> None:
    """逐字段核对指标；float 用近似比较，int / str / None / bool 精确比较。"""
    for key, exp in expected.items():
        got = actual.get(key, _MISSING)
        if (
            isinstance(exp, float)
            and isinstance(got, (int, float))
            and not isinstance(got, bool)
        ):
            ok = math.isclose(float(got), exp, rel_tol=1e-9, abs_tol=1e-9)
        else:
            ok = got == exp
        check(f"{prefix}.{key} = {exp!r}", ok, f"实际 {got!r}")


def iso(value: datetime) -> str:
    return value.isoformat() + "Z"


SUMMARY_KEYS = [
    "calls",
    "successful_calls",
    "tokens_in",
    "tokens_out",
    "cost_tokens",
    "avg_cost_per_call",
    "avg_cost_per_success",
    "retrieval_attempts",
    "retrieval_hits",
    "hit_rate",
    "full_injection_calls",
    "kb_calls",
    "rerank_calls",
    "labeled_count",
    "correct_count",
    "accuracy_rate",
    "label_coverage",
    "citation_coverage",
]

RECENT_KEYS = {
    "id",
    "bot_id",
    "bot_name",
    "created_at",
    "question",
    "answer",
    "model_code",
    "tokens_in",
    "tokens_out",
    "cost_tokens",
    "kb_mode",
    "kb_hit",
    "kb_chunks",
    "rerank_used",
    "retrieval_ms",
    "ok",
    "error",
    "citations",
    "cited",
    "feedback",
}


def make_log(user_id: int, bot_id: int, created_at: datetime, **kw: Any) -> AIUsageLog:
    defaults: dict[str, Any] = {
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_tokens": 0,
        "ok": True,
        "error": None,
        "model_code": "deepseek-v4.1-flash",
        "question": None,
        "answer": None,
        "kb_mode": "off",
        "kb_hit": False,
        "kb_chunks": 0,
        "kb_citations": None,
        "rerank_used": False,
        "retrieval_ms": None,
    }
    defaults.update(kw)
    return AIUsageLog(user_id=user_id, bot_id=bot_id, created_at=created_at, **defaults)


def cjson(items: list[dict]) -> str:
    return json.dumps(items, ensure_ascii=False)


async def main() -> None:
    global FAIL

    # 其它 AI 测试的惯例：create_all 补新表，run_migrations 补已有表的新列。
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        print(f"[迁移] {ddl}")

    stamp = f"{int(time.time())}_{uuid.uuid4().hex[:6]}"
    now = datetime.utcnow()

    created_user_ids: list[int] = []
    created_bot_ids: list[int] = []

    # 固定到过去的整天，by_day 分组与 recent 排序不受运行时刻影响。
    d3 = (now - timedelta(days=3)).replace(hour=12, minute=0, second=0, microsecond=0)
    d2 = (now - timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)
    d1 = (now - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    old_ts = (now - timedelta(days=40)).replace(hour=11, minute=0, second=0, microsecond=0)
    fb_ts = now - timedelta(hours=2)

    async with AsyncSessionLocal() as db:
        try:
            # ------------------------------------------------------------ 建数据
            main_user = User(
                username=f"qar_main_{stamp}",
                email=f"qar_main_{stamp}@example.com",
                password_hash="x",
                role=UserRole.USER,
                is_active=True,
            )
            other_user = User(
                username=f"qar_other_{stamp}",
                email=f"qar_other_{stamp}@example.com",
                password_hash="x",
                role=UserRole.USER,
                is_active=True,
            )
            empty_user = User(
                username=f"qar_empty_{stamp}",
                email=f"qar_empty_{stamp}@example.com",
                password_hash="x",
                role=UserRole.USER,
                is_active=True,
            )
            parse_user = User(
                username=f"qar_parse_{stamp}",
                email=f"qar_parse_{stamp}@example.com",
                password_hash="x",
                role=UserRole.USER,
                is_active=True,
            )
            win_user = User(
                username=f"qar_win_{stamp}",
                email=f"qar_win_{stamp}@example.com",
                password_hash="x",
                role=UserRole.USER,
                is_active=True,
            )
            db.add_all([main_user, other_user, empty_user, parse_user, win_user])
            await db.flush()
            created_user_ids = [
                main_user.id,
                other_user.id,
                empty_user.id,
                parse_user.id,
                win_user.id,
            ]

            bot1 = Bot(
                user_id=main_user.id,
                bot_appid=f"qar_b1_{stamp}",
                bot_secret="enc:test",
                bot_name="客服一号",
                remark="备注不应显示",
            )
            bot2 = Bot(
                user_id=main_user.id,
                bot_appid=f"qar_b2_{stamp}",
                bot_secret="enc:test",
                bot_name="测试机器人二号",
                remark="另一个备注",
            )
            bot3 = Bot(
                user_id=other_user.id,
                bot_appid=f"qar_b3_{stamp}",
                bot_secret="enc:test",
                bot_name="他人的机器人",
            )
            db.add_all([bot1, bot2, bot3])
            await db.flush()
            created_bot_ids = [bot1.id, bot2.id, bot3.id]

            # 引用快照按前端契约的字段形状构造。
            cit_a = [
                {
                    "source_id": "S-A1",
                    "file_id": 101,
                    "filename": "退货政策.txt",
                    "paragraph": 1,
                    "kind": "chunk",
                    "faq_id": None,
                    "chunk_id": 1001,
                    "quote": "7天无理由退货",
                    "cited": True,
                },
                {
                    "source_id": "S-A2",
                    "file_id": 102,
                    "filename": "运费说明.txt",
                    "paragraph": 0,
                    "kind": "chunk",
                    "faq_id": None,
                    "chunk_id": 1002,
                    "quote": "满99包邮",
                    "cited": False,
                },
            ]
            cit_b = [
                {
                    "source_id": "S-B1",
                    "file_id": 101,
                    "filename": "退货政策.txt",
                    "paragraph": 2,
                    "kind": "chunk",
                    "faq_id": None,
                    "chunk_id": 1003,
                    "quote": "需保持商品完好",
                    "cited": False,
                }
            ]
            cit_d = [
                {
                    "source_id": "S-D1",
                    "file_id": 103,
                    "filename": "售后政策.txt",
                    "paragraph": 0,
                    "kind": "file",
                    "faq_id": None,
                    "chunk_id": None,
                    "quote": "整篇售后资料",
                    "cited": True,
                }
            ]
            cit_g = [
                {
                    "source_id": "S-G1",
                    "file_id": 104,
                    "filename": "发票说明.txt",
                    "paragraph": 2,
                    "kind": "chunk",
                    "faq_id": None,
                    "chunk_id": 1004,
                    "quote": "电子发票在订单详情申请",
                    "cited": True,
                }
            ]

            # ---- 主用户 8 条窗口内调用（7 成功 1 失败） ----
            # A: b1 d3 12:00 retrieval 命中、rerank、混有 cited True/False
            log_a = make_log(
                main_user.id, bot1.id, d3,
                tokens_in=100, tokens_out=50, cost_tokens=250,
                ok=True, model_code="deepseek-v4.1-flash",
                question="怎么退货？", answer="7 天内可无理由退货。",
                kb_mode="retrieval", kb_hit=True, kb_chunks=3,
                rerank_used=True, retrieval_ms=120, kb_citations=cjson(cit_a),
            )
            # B: b1 d3 13:00 retrieval 命中、未 rerank、引用都未在答案中标注
            log_b = make_log(
                main_user.id, bot1.id, d3 + timedelta(hours=1),
                tokens_in=80, tokens_out=40, cost_tokens=200,
                ok=True, question="退货运费谁出？", answer="买家承担。",
                kb_mode="retrieval", kb_hit=True, kb_chunks=2,
                rerank_used=False, retrieval_ms=80, kb_citations=cjson(cit_b),
            )
            # C: b2 d2 12:00 全量注入（kb_hit True 但 citations 是空数组）
            log_c = make_log(
                main_user.id, bot2.id, d2,
                tokens_in=200, tokens_out=30, cost_tokens=290,
                ok=True, question="售后电话是多少？", answer="400-000-0000",
                kb_mode="full", kb_hit=True, kb_chunks=5,
                rerank_used=False, retrieval_ms=None, kb_citations="[]",
            )
            # D: b2 d2 13:00 fallback_full：kb_hit True 但不是检索命中，cited True
            log_d = make_log(
                main_user.id, bot2.id, d2 + timedelta(hours=1),
                tokens_in=50, tokens_out=10, cost_tokens=80,
                ok=True, question="保修多久？", answer="整机保修一年。",
                kb_mode="fallback_full", kb_hit=True, kb_chunks=4,
                rerank_used=False, retrieval_ms=300, kb_citations=cjson(cit_d),
            )
            # E: b1 d1 12:00 检索未命中且无兜底
            log_e = make_log(
                main_user.id, bot1.id, d1,
                tokens_in=40, tokens_out=20, cost_tokens=100,
                ok=True, question="支持开专票吗？", answer="暂不支持。",
                kb_mode="miss", kb_hit=False, kb_chunks=0,
                rerank_used=False, retrieval_ms=50, kb_citations=None,
            )
            # F: b1 d1 13:00 上游失败的 miss 调用（成本仍计入总消耗）
            log_f = make_log(
                main_user.id, bot1.id, d1 + timedelta(hours=1),
                tokens_in=10, tokens_out=0, cost_tokens=30,
                ok=False, error="上游超时",
                question="今天天气？", answer=None,
                kb_mode="miss", kb_hit=False, kb_chunks=0,
                rerank_used=False, retrieval_ms=400, kb_citations=None,
            )
            # H: b1 d1 14:00 未启用知识库的普通成功调用
            log_h = make_log(
                main_user.id, bot1.id, d1 + timedelta(hours=2),
                tokens_in=30, tokens_out=15, cost_tokens=75,
                ok=True, question="你好", answer="你好，请问有什么可以帮您？",
                kb_mode="off", kb_hit=False, kb_chunks=0,
                rerank_used=False, retrieval_ms=None, kb_citations=None,
            )
            # G: b2 d1 15:00 retrieval 命中、rerank、cited True（最新一条）
            log_g = make_log(
                main_user.id, bot2.id, d1 + timedelta(hours=3),
                tokens_in=120, tokens_out=60, cost_tokens=300,
                ok=True, question="怎么开电子发票？", answer="在订单详情申请。",
                kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                rerank_used=True, retrieval_ms=60, kb_citations=cjson(cit_g),
            )
            # O: 40 天前的老调用，用于验证时窗（days=30 排除 / days=60 纳入）
            log_old = make_log(
                main_user.id, bot1.id, old_ts,
                tokens_in=1000, tokens_out=500, cost_tokens=2500,
                ok=True, question="很久以前的问题", answer="很久以前的回答",
                kb_mode="off", kb_hit=False, kb_chunks=0,
                rerank_used=False, retrieval_ms=None, kb_citations=None,
            )
            # 他人的日志：不能出现在主用户的任何结果里
            log_other = make_log(
                other_user.id, bot3.id, now - timedelta(hours=1),
                tokens_in=1000, tokens_out=500, cost_tokens=9999,
                ok=True, question="别人的问题", answer="别人的回答",
                kb_mode="off", kb_hit=False, kb_chunks=0,
                rerank_used=False, retrieval_ms=None, kb_citations=None,
            )
            db.add_all(
                [log_a, log_b, log_c, log_d, log_e, log_f, log_h, log_g, log_old, log_other]
            )
            await db.flush()

            # 预置反馈：A correct / B incorrect / D correct 是有效标注；
            # F 是失败调用上的标注，必须被准确率口径排除。
            db.add_all(
                [
                    AIAnswerFeedback(
                        log_id=log_a.id, user_id=main_user.id,
                        label="correct", note="依据准确",
                        created_at=fb_ts, updated_at=fb_ts,
                    ),
                    AIAnswerFeedback(
                        log_id=log_b.id, user_id=main_user.id,
                        label="incorrect", note=None,
                        created_at=fb_ts, updated_at=fb_ts,
                    ),
                    AIAnswerFeedback(
                        log_id=log_d.id, user_id=main_user.id,
                        label="correct", note="覆盖了保修场景",
                        created_at=fb_ts, updated_at=fb_ts,
                    ),
                    AIAnswerFeedback(
                        log_id=log_f.id, user_id=main_user.id,
                        label="correct", note="误标到失败调用",
                        created_at=fb_ts, updated_at=fb_ts,
                    ),
                ]
            )

            # ---- 边界用户：坏/怪 JSON 的 citations 解析 ----
            parse_bot_id = 987654321
            parse_logs = [
                make_log(parse_user.id, parse_bot_id, now - timedelta(hours=2),
                         kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                         kb_citations="{not-json",
                         question="p1", answer="a1"),
                make_log(parse_user.id, parse_bot_id, now - timedelta(hours=3),
                         kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                         kb_citations='{"cited": true}',
                         question="p2", answer="a2"),
                make_log(parse_user.id, parse_bot_id, now - timedelta(hours=4),
                         kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                         kb_citations="[]",
                         question="p3", answer="a3"),
                make_log(parse_user.id, parse_bot_id, now - timedelta(hours=5),
                         kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                         kb_citations='[{"cited": true, "quote": "x"}, {"cited": false}]',
                         question="p4", answer="a4"),
                # 字符串 "true" 不算布尔 true（避免误把任意真值当已标注）
                make_log(parse_user.id, parse_bot_id, now - timedelta(hours=6),
                         kb_mode="retrieval", kb_hit=True, kb_chunks=1,
                         kb_citations='[{"cited": "true"}]',
                         question="p5", answer="a5"),
            ]
            db.add_all(parse_logs)

            # ---- 时窗用户 ----
            win_w1 = make_log(win_user.id, 0, now - timedelta(minutes=30),
                              tokens_in=10, tokens_out=5, cost_tokens=25,
                              question="w1", answer="a")
            win_w2 = make_log(win_user.id, 0, now - timedelta(hours=6),
                              tokens_in=10, tokens_out=5, cost_tokens=25,
                              question="w2", answer="a")
            win_w3 = make_log(win_user.id, 0, now - timedelta(days=2),
                              tokens_in=100, tokens_out=50, cost_tokens=1000,
                              question="w3", answer="a")
            db.add_all([win_w1, win_w2, win_w3])
            await db.commit()

            # ============================================================ 1. 空数据
            print("\n[1] 空数据：全 0 计数 + None 分母")
            rep_empty = await build_report(db, empty_user.id)
            check("空报表含 summary/by_day/by_bot/recent",
                  {"summary", "by_day", "by_bot", "recent"} <= set(rep_empty))
            check_metrics(
                "empty.summary",
                rep_empty["summary"],
                {
                    "calls": 0,
                    "successful_calls": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "cost_tokens": 0,
                    "avg_cost_per_call": None,
                    "avg_cost_per_success": None,
                    "retrieval_attempts": 0,
                    "retrieval_hits": 0,
                    "hit_rate": None,
                    "full_injection_calls": 0,
                    "kb_calls": 0,
                    "rerank_calls": 0,
                    "labeled_count": 0,
                    "correct_count": 0,
                    "accuracy_rate": None,
                    "label_coverage": None,
                    "citation_coverage": None,
                },
            )
            check("空数据 by_day=[]", rep_empty["by_day"] == [])
            check("空数据 by_bot=[]", rep_empty["by_bot"] == [])
            check("空数据 recent=[]", rep_empty["recent"] == [])
            check("空数据 summary 字段与约定完全一致",
                  set(rep_empty["summary"]) == set(SUMMARY_KEYS),
                  str(sorted(rep_empty["summary"])))
            check("默认窗口 days=30、bot_id=None",
                  rep_empty["days"] == 30 and rep_empty["bot_id"] is None)
            check("since/until 是带 Z 的 UTC ISO 字符串",
                  rep_empty["since"].endswith("Z") and rep_empty["until"].endswith("Z"))
            _since = datetime.fromisoformat(rep_empty["since"].replace("Z", "+00:00"))
            _until = datetime.fromisoformat(rep_empty["until"].replace("Z", "+00:00"))
            check("since = until - 30 天",
                  abs((_until - _since) - timedelta(days=30)) < timedelta(seconds=2),
                  f"{_since} ~ {_until}")

            # ============================================================ 2. 总体口径
            print("\n[2] 总体口径（主用户近 30 天，8 次调用）")
            rep = await build_report(db, main_user.id)
            summary = rep["summary"]
            check("summary 字段齐全且无多余字段",
                  set(summary) == set(SUMMARY_KEYS),
                  f"缺少 {set(SUMMARY_KEYS) - set(summary)} / 多余 {set(summary) - set(SUMMARY_KEYS)}")
            check("summary 全部是原生 int/float/None（无 Decimal）",
                  all(isinstance(v, (int, float)) or v is None for v in summary.values()),
                  str({k: type(v).__name__ for k, v in summary.items()}))
            check("成功数 7、失败 1 均计入 calls=8",
                  summary["calls"] == 8 and summary["successful_calls"] == 7)
            check_metrics(
                "summary",
                summary,
                {
                    "calls": 8,
                    "successful_calls": 7,
                    "tokens_in": 630,
                    "tokens_out": 225,
                    "cost_tokens": 1325,
                    "avg_cost_per_call": 1325 / 8,
                    "avg_cost_per_success": 1325 / 7,
                    # 尝试：A/B(retrieval)+D(fallback)+E/F(miss)+G(retrieval)=6
                    "retrieval_attempts": 6,
                    # 命中仅 kb_mode==retrieval：A/B/G=3；D(fallback, kb_hit=True) 不算
                    "retrieval_hits": 3,
                    "hit_rate": 3 / 6,
                    # 仅 C 为 full；D 的 fallback_full 不算全量直投
                    "full_injection_calls": 1,
                    # kb_hit True：A/B/C/D/G=5（E/F/H 否）
                    "kb_calls": 5,
                    # rerank_used True：A/G=2
                    "rerank_calls": 2,
                    # ok 且合法标注：A(correct)/B(incorrect)/D(correct)=3
                    # F 是失败调用上的标注，不计入分母/分子
                    "labeled_count": 3,
                    "correct_count": 2,
                    "accuracy_rate": 2 / 3,
                    "label_coverage": 3 / 7,
                    # ok 且 kb_hit：A/B/C/D/G=5；至少一条 cited=True：A/D/G=3
                    # 其中 C 的 citations 是 []，B 的 cited 全 False
                    "citation_coverage": 3 / 5,
                },
            )
            check("bot_id 过滤默认不启用", rep["bot_id"] is None and rep["days"] == 30)

            # ============================================================ 3. by_day
            print("\n[3] by_day：按 UTC 日期升序 + 分日指标/None 分母")
            k3, k2, k1 = d3.date().isoformat(), d2.date().isoformat(), d1.date().isoformat()
            check("三天日期互不重复", len({k3, k2, k1}) == 3)
            day_dates = [row["date"] for row in rep["by_day"]]
            check("by_day 只有 3 天且升序",
                  day_dates == [k3, k2, k1] == sorted(day_dates), str(day_dates))
            day_map = {row["date"]: row for row in rep["by_day"]}
            check("by_day 每行字段 = date + 全部指标",
                  all(set(row) == {"date", *SUMMARY_KEYS} for row in rep["by_day"]))
            check_metrics(
                f"by_day[{k3}]（A+B：retrieval 成功×2）",
                day_map[k3],
                {
                    "calls": 2, "successful_calls": 2,
                    "tokens_in": 180, "tokens_out": 90, "cost_tokens": 450,
                    "avg_cost_per_call": 225.0, "avg_cost_per_success": 225.0,
                    "retrieval_attempts": 2, "retrieval_hits": 2, "hit_rate": 1.0,
                    "full_injection_calls": 0, "kb_calls": 2, "rerank_calls": 1,
                    "labeled_count": 2, "correct_count": 1,
                    "accuracy_rate": 0.5, "label_coverage": 1.0,
                    "citation_coverage": 0.5,
                },
            )
            check_metrics(
                f"by_day[{k2}]（C full + D fallback_full）",
                day_map[k2],
                {
                    "calls": 2, "successful_calls": 2,
                    "tokens_in": 250, "tokens_out": 40, "cost_tokens": 370,
                    "avg_cost_per_call": 185.0, "avg_cost_per_success": 185.0,
                    # 当天只有 D 的 fallback_full 算一次尝试且不算命中；C 是 full 不算尝试
                    "retrieval_attempts": 1, "retrieval_hits": 0, "hit_rate": 0.0,
                    "full_injection_calls": 1, "kb_calls": 2, "rerank_calls": 0,
                    "labeled_count": 1, "correct_count": 1,
                    "accuracy_rate": 1.0, "label_coverage": 0.5,
                    "citation_coverage": 0.5,
                },
            )
            check_metrics(
                f"by_day[{k1}]（E/F miss + H off + G retrieval）",
                day_map[k1],
                {
                    "calls": 4, "successful_calls": 3,
                    "tokens_in": 200, "tokens_out": 95, "cost_tokens": 505,
                    "avg_cost_per_call": 126.25, "avg_cost_per_success": 505 / 3,
                    "retrieval_attempts": 3, "retrieval_hits": 1, "hit_rate": 1 / 3,
                    "full_injection_calls": 0, "kb_calls": 1, "rerank_calls": 1,
                    # 当天没有成功样本被标注：准确率 None，但覆盖率是 0/3=0.0
                    "labeled_count": 0, "correct_count": 0,
                    "accuracy_rate": None, "label_coverage": 0.0,
                    # 当天成功且 kb_hit 的只有 G，且 G 的 cited=True
                    "citation_coverage": 1.0,
                },
            )

            # ============================================================ 4. by_bot
            print("\n[4] by_bot：Bot.bot_name + 分机器人指标")
            bot_ids = [row["bot_id"] for row in rep["by_bot"]]
            check("by_bot 按 bot_id 升序且只有主用户的两台机器人",
                  bot_ids == [bot1.id, bot2.id] == sorted(bot_ids), str(bot_ids))
            check("by_bot 每行字段 = bot_id/bot_name + 全部指标",
                  all(set(row) == {"bot_id", "bot_name", *SUMMARY_KEYS} for row in rep["by_bot"]))
            bot_map = {row["bot_id"]: row for row in rep["by_bot"]}
            b1_expected = {
                "calls": 5, "successful_calls": 4,
                "tokens_in": 260, "tokens_out": 125, "cost_tokens": 655,
                "avg_cost_per_call": 131.0, "avg_cost_per_success": 163.75,
                "retrieval_attempts": 4, "retrieval_hits": 2, "hit_rate": 0.5,
                "full_injection_calls": 0, "kb_calls": 2, "rerank_calls": 1,
                "labeled_count": 2, "correct_count": 1,
                "accuracy_rate": 0.5, "label_coverage": 0.5,
                "citation_coverage": 0.5,
            }
            b2_expected = {
                "calls": 3, "successful_calls": 3,
                "tokens_in": 370, "tokens_out": 100, "cost_tokens": 670,
                "avg_cost_per_call": 670 / 3, "avg_cost_per_success": 670 / 3,
                "retrieval_attempts": 2, "retrieval_hits": 1, "hit_rate": 0.5,
                "full_injection_calls": 1, "kb_calls": 3, "rerank_calls": 1,
                "labeled_count": 1, "correct_count": 1,
                "accuracy_rate": 1.0, "label_coverage": 1 / 3,
                "citation_coverage": 2 / 3,
            }
            check("bot1 名称取 bot_name（不是 remark）",
                  bot_map[bot1.id]["bot_name"] == "客服一号", bot_map[bot1.id]["bot_name"])
            check("bot2 名称取 bot_name",
                  bot_map[bot2.id]["bot_name"] == "测试机器人二号", bot_map[bot2.id]["bot_name"])
            check("by_bot 不含他人机器人",
                  bot3.id not in bot_map and len(rep["by_bot"]) == 2)
            check_metrics("by_bot[客服一号]", bot_map[bot1.id], b1_expected)
            check_metrics("by_bot[测试机器人二号]", bot_map[bot2.id], b2_expected)

            # ============================================================ 5. bot 过滤
            print("\n[5] bot_id 过滤：只统计指定机器人")
            rep_b1 = await build_report(db, main_user.id, bot_id=bot1.id)
            check("过滤后 bot_id 回显正确", rep_b1["bot_id"] == bot1.id)
            check("过滤后 summary = 该机器人的分组指标",
                  {k: rep_b1["summary"][k] for k in b1_expected} ==
                  {k: bot_map[bot1.id][k] for k in b1_expected})
            check_metrics("filtered_b1.summary", rep_b1["summary"], b1_expected)
            check("过滤后 by_bot 只剩 1 台",
                  [r["bot_id"] for r in rep_b1["by_bot"]] == [bot1.id])
            check("过滤后 by_day 只保留有该机器人调用的日期",
                  [r["date"] for r in rep_b1["by_day"]] == [k3, k1],
                  str([r["date"] for r in rep_b1["by_day"]]))
            check("过滤后 recent 只含该机器人且最新在前",
                  [r["id"] for r in rep_b1["recent"]] ==
                  [log_h.id, log_f.id, log_e.id, log_b.id, log_a.id],
                  str([r["id"] for r in rep_b1["recent"]]))
            check("过滤后 recent 的 bot_name 都是客服一号",
                  all(r["bot_name"] == "客服一号" for r in rep_b1["recent"]))
            rep_b3 = await build_report(db, main_user.id, bot_id=bot3.id)
            check("用别人的 bot_id 过滤主用户日志 → 空报表",
                  rep_b3["summary"]["calls"] == 0 and rep_b3["recent"] == []
                  and rep_b3["summary"]["hit_rate"] is None)

            # ============================================================ 6. 用户隔离
            print("\n[6] 用户隔离：只查 user_id 的日志")
            rep_other = await build_report(db, other_user.id)
            check_metrics(
                "other.summary",
                rep_other["summary"],
                {
                    "calls": 1, "successful_calls": 1,
                    "tokens_in": 1000, "tokens_out": 500, "cost_tokens": 9999,
                    "avg_cost_per_call": 9999.0, "avg_cost_per_success": 9999.0,
                    "retrieval_attempts": 0, "retrieval_hits": 0, "hit_rate": None,
                    "full_injection_calls": 0, "kb_calls": 0, "rerank_calls": 0,
                    "labeled_count": 0, "correct_count": 0,
                    "accuracy_rate": None, "label_coverage": 0.0,
                    "citation_coverage": None,
                },
            )
            check("他人报表 recent 只有自己的日志",
                  [r["id"] for r in rep_other["recent"]] == [log_other.id])
            check("他人机器人名称正确",
                  rep_other["recent"][0]["bot_name"] == "他人的机器人"
                  and rep_other["by_bot"][0]["bot_name"] == "他人的机器人")
            all_recent_ids = [r["id"] for r in rep["recent"]]
            check("主用户 recent 不含他人日志",
                  log_other.id not in all_recent_ids and len(all_recent_ids) == 8)
            check("主用户总额不含他人 9999 消耗", rep["summary"]["cost_tokens"] == 1325)
            check("主用户 by_bot 不含他人机器人",
                  bot3.id not in [r["bot_id"] for r in rep["by_bot"]])

            # ============================================================ 7. recent 明细
            print("\n[7] recent：最新在前、大字段/引用解析/标注/失败样本")
            recent = rep["recent"]
            expected_order = [
                log_g.id, log_h.id, log_f.id, log_e.id,
                log_d.id, log_c.id, log_b.id, log_a.id,
            ]
            check("recent 最新在前（created_at desc, id desc）",
                  [r["id"] for r in recent] == expected_order,
                  str([r["id"] for r in recent]))
            check("recent 每行字段与前端契约完全一致",
                  all(set(r) == RECENT_KEYS for r in recent),
                  str([set(r) ^ RECENT_KEYS for r in recent if set(r) != RECENT_KEYS][:1]))
            check("recent.created_at 均为 UTC ISO 带 Z",
                  all(isinstance(r["created_at"], str) and r["created_at"].endswith("Z")
                      for r in recent))

            r_g, r_h, r_f, r_e, r_d, r_c, r_b, r_a = recent
            check("G 是 retrieval 命中/rerank/最新",
                  r_g["bot_id"] == bot2.id and r_g["bot_name"] == "测试机器人二号"
                  and r_g["created_at"] == iso(d1 + timedelta(hours=3))
                  and r_g["question"] == "怎么开电子发票？"
                  and r_g["answer"] == "在订单详情申请。"
                  and r_g["model_code"] == "deepseek-v4.1-flash"
                  and r_g["tokens_in"] == 120 and r_g["tokens_out"] == 60
                  and r_g["cost_tokens"] == 300
                  and r_g["kb_mode"] == "retrieval" and r_g["kb_hit"] is True
                  and r_g["kb_chunks"] == 1 and r_g["rerank_used"] is True
                  and r_g["retrieval_ms"] == 60 and r_g["ok"] is True
                  and r_g["error"] is None and r_g["feedback"] is None,
                  str(r_g))
            check("G citations 解析出完整 list 且 cited=True",
                  r_g["citations"] == cit_g and r_g["cited"] is True, str(r_g["citations"]))
            check("H 普通 off 调用：citations 空、cited=False、retrieval_ms=None",
                  r_h["kb_mode"] == "off" and r_h["kb_hit"] is False
                  and r_h["kb_chunks"] == 0 and r_h["rerank_used"] is False
                  and r_h["retrieval_ms"] is None and r_h["citations"] == []
                  and r_h["cited"] is False and r_h["feedback"] is None
                  and r_h["cost_tokens"] == 75,
                  str(r_h))
            check("F 失败样本原样回显 ok/error/answer=None",
                  r_f["ok"] is False and r_f["error"] == "上游超时"
                  and r_f["answer"] is None and r_f["kb_mode"] == "miss"
                  and r_f["kb_hit"] is False and r_f["retrieval_ms"] == 400,
                  str(r_f))
            check("F 的标注回显 label/note/updated_at",
                  r_f["feedback"] == {"label": "correct", "note": "误标到失败调用",
                                      "updated_at": iso(fb_ts)},
                  str(r_f["feedback"]))
            check("E 无标注 feedback=None、miss 不计引用",
                  r_e["feedback"] is None and r_e["citations"] == []
                  and r_e["cited"] is False and r_e["kb_mode"] == "miss",
                  str(r_e))
            check("D fallback_full 的引用解析且 cited=True",
                  r_d["citations"] == cit_d and r_d["cited"] is True
                  and r_d["kb_mode"] == "fallback_full" and r_d["kb_hit"] is True
                  and r_d["rerank_used"] is False and r_d["retrieval_ms"] == 300,
                  str(r_d["citations"]))
            check("D 的 before/after 标注回显正确",
                  r_d["feedback"] == {"label": "correct", "note": "覆盖了保修场景",
                                      "updated_at": iso(fb_ts)},
                  str(r_d["feedback"]))
            check("C full 模式 citations='[]' 解析成 []、cited=False",
                  r_c["kb_mode"] == "full" and r_c["kb_hit"] is True
                  and r_c["kb_chunks"] == 5 and r_c["citations"] == []
                  and r_c["cited"] is False and r_c["feedback"] is None,
                  str(r_c))
            check("B 的引用只有 cited=False → cited=False",
                  r_b["citations"] == cit_b and r_b["cited"] is False
                  and r_b["rerank_used"] is False and r_b["retrieval_ms"] == 80,
                  str(r_b))
            check("B 的标注 note=None 原样回显",
                  r_b["feedback"] == {"label": "incorrect", "note": None,
                                      "updated_at": iso(fb_ts)},
                  str(r_b["feedback"]))
            check("A 混有 cited True/False → cited=True，引用 list 完整",
                  r_a["citations"] == cit_a and r_a["cited"] is True
                  and r_a["rerank_used"] is True and r_a["retrieval_ms"] == 120
                  and r_a["kb_chunks"] == 3,
                  str(r_a["citations"]))
            check("A 的标注回显 label/note",
                  r_a["feedback"] == {"label": "correct", "note": "依据准确",
                                      "updated_at": iso(fb_ts)},
                  str(r_a["feedback"]))

            rep_lim = await build_report(db, main_user.id, recent_limit=3)
            check("recent_limit=3 只回最新 3 条但 summary 仍是全量",
                  [r["id"] for r in rep_lim["recent"]] ==
                  [log_g.id, log_h.id, log_f.id]
                  and rep_lim["summary"]["calls"] == 8,
                  str([r["id"] for r in rep_lim["recent"]]))
            rep_zero = await build_report(db, main_user.id, recent_limit=0)
            check("recent_limit=0 不查明细、recent=[]",
                  rep_zero["recent"] == [] and rep_zero["summary"]["calls"] == 8)
            rep_neg = await build_report(db, main_user.id, recent_limit=-5)
            check("recent_limit 负数按 0 处理、recent=[]", rep_neg["recent"] == [])

            # ============================================================ 8. 坏 JSON / 兜底名
            print("\n[8] citations 坏 JSON/非数组/字符串 true 的健壮性 + 已删机器人兜底名")
            rep_parse = await build_report(db, parse_user.id)
            pr = rep_parse["recent"]
            check("parse 用户 5 条明细最新在前",
                  [r["question"] for r in pr] == ["p1", "p2", "p3", "p4", "p5"],
                  str([r["question"] for r in pr]))
            check("坏 JSON → citations=[]、cited=False",
                  pr[0]["citations"] == [] and pr[0]["cited"] is False, str(pr[0]["citations"]))
            check("JSON 对象（不是数组）→ citations=[]、cited=False",
                  pr[1]["citations"] == [] and pr[1]["cited"] is False, str(pr[1]["citations"]))
            check("空数组 → citations=[]、cited=False",
                  pr[2]["citations"] == [] and pr[2]["cited"] is False)
            check("正常数组解析并判断 cited=True",
                  pr[3]["citations"] == [{"cited": True, "quote": "x"}, {"cited": False}]
                  and pr[3]["cited"] is True, str(pr[3]["citations"]))
            check('字符串 "true" 不算 cited=True，且补成布尔 False',
                  pr[4]["citations"] == [{"cited": False}] and pr[4]["cited"] is False,
                  str(pr[4]["citations"]))
            check("坏引用不中断报表；仅 1/5 条含 cited=True",
                  math.isclose(rep_parse["summary"]["citation_coverage"], 0.2),
                  str(rep_parse["summary"]["citation_coverage"]))
            check("retrieval_hits 按 kb_mode 统计：5 条 retrieval 全算命中",
                  rep_parse["summary"]["retrieval_attempts"] == 5
                  and rep_parse["summary"]["retrieval_hits"] == 5
                  and rep_parse["summary"]["hit_rate"] == 1.0)
            check("无标注但有成功调用：accuracy=None、label_coverage=0.0",
                  rep_parse["summary"]["accuracy_rate"] is None
                  and rep_parse["summary"]["label_coverage"] == 0.0)
            fallback_name = f"机器人 #{parse_bot_id}"
            check("Bot 不存在时 by_bot / recent 用兜底名",
                  rep_parse["by_bot"][0]["bot_name"] == fallback_name
                  and all(r["bot_name"] == fallback_name for r in pr),
                  str(rep_parse["by_bot"][0]["bot_name"]))

            # ============================================================ 9. 时窗
            print("\n[9] 时窗：since = UTC now - days")
            check("主用户 days=30 不含 40 天前的老日志", rep["summary"]["calls"] == 8)
            rep60 = await build_report(db, main_user.id, days=60)
            check_metrics(
                "days=60.summary",
                rep60["summary"],
                {
                    "calls": 9, "successful_calls": 8,
                    "tokens_in": 1630, "tokens_out": 725, "cost_tokens": 3825,
                    "avg_cost_per_call": 425.0, "avg_cost_per_success": 478.125,
                    "retrieval_attempts": 6, "retrieval_hits": 3, "hit_rate": 0.5,
                    "full_injection_calls": 1, "kb_calls": 5, "rerank_calls": 2,
                    "labeled_count": 3, "correct_count": 2,
                    "accuracy_rate": 2 / 3, "label_coverage": 3 / 8,
                    "citation_coverage": 3 / 5,
                },
            )
            old_key = old_ts.date().isoformat()
            check("days=60 的 by_day 最前面多出老日志那天（升序）",
                  [r["date"] for r in rep60["by_day"]] ==
                  [old_key, k3, k2, k1] == sorted(r["date"] for r in rep60["by_day"]),
                  str([r["date"] for r in rep60["by_day"]]))
            old_day = next(r for r in rep60["by_day"] if r["date"] == old_key)
            check_metrics(
                f"days=60.by_day[{old_key}]",
                old_day,
                {
                    "calls": 1, "successful_calls": 1,
                    "tokens_in": 1000, "tokens_out": 500, "cost_tokens": 2500,
                    "avg_cost_per_call": 2500.0, "avg_cost_per_success": 2500.0,
                    "retrieval_attempts": 0, "retrieval_hits": 0, "hit_rate": None,
                    "full_injection_calls": 0, "kb_calls": 0, "rerank_calls": 0,
                    "labeled_count": 0, "correct_count": 0,
                    "accuracy_rate": None, "label_coverage": 0.0,
                    "citation_coverage": None,
                },
            )
            check("days=60 的 recent 才包含老日志（且在最后）",
                  rep60["recent"][-1]["id"] == log_old.id
                  and log_old.id not in [r["id"] for r in rep["recent"]])
            rep_w1 = await build_report(db, win_user.id, days=1)
            check("时窗用户 days=1：近 6h/30min 的 2 条纳入，2 天前的排除",
                  rep_w1["summary"]["calls"] == 2
                  and rep_w1["summary"]["cost_tokens"] == 50
                  and [r["id"] for r in rep_w1["recent"]] == [win_w1.id, win_w2.id],
                  str(rep_w1["summary"]))
            rep_w3 = await build_report(db, win_user.id, days=3)
            check("时窗用户 days=3：3 条全部纳入",
                  rep_w3["summary"]["calls"] == 3
                  and rep_w3["summary"]["cost_tokens"] == 1050,
                  str(rep_w3["summary"]))
            rep_w07 = await build_report(db, win_user.id, days=0)
            check("days=0 → since=now，无调用、比率全部 None",
                  rep_w07["summary"]["calls"] == 0
                  and rep_w07["summary"]["avg_cost_per_call"] is None
                  and rep_w07["summary"]["citation_coverage"] is None)

            # ============================================================ 10. 标注
            print("\n[10] 人工标注：新增/重复更新/清空备注/归属/删除")
            # 10.1 新增 E 的 correct 标注
            fb_e = await upsert_feedback(db, main_user.id, log_e.id, "correct", "首次标注")
            check("upsert 返回 AIAnswerFeedback 且字段正确",
                  isinstance(fb_e, AIAnswerFeedback) and fb_e.id is not None
                  and fb_e.log_id == log_e.id and fb_e.user_id == main_user.id
                  and fb_e.label == "correct" and fb_e.note == "首次标注"
                  and isinstance(fb_e.created_at, datetime)
                  and isinstance(fb_e.updated_at, datetime),
                  repr(fb_e))
            fb_e_id, fb_e_created, fb_e_updated = fb_e.id, fb_e.created_at, fb_e.updated_at
            rep_fe = await build_report(db, main_user.id)
            s_fe = rep_fe["summary"]
            check("标注成功调用后：labeled=4、correct=3、accuracy=0.75、覆盖率=4/7",
                  s_fe["labeled_count"] == 4 and s_fe["correct_count"] == 3
                  and math.isclose(s_fe["accuracy_rate"], 0.75)
                  and math.isclose(s_fe["label_coverage"], 4 / 7),
                  str(s_fe))
            day1_fe = next(r for r in rep_fe["by_day"] if r["date"] == k1)
            check("当天 d1 标注指标随之更新",
                  day1_fe["labeled_count"] == 1 and day1_fe["correct_count"] == 1
                  and day1_fe["accuracy_rate"] == 1.0
                  and math.isclose(day1_fe["label_coverage"], 1 / 3),
                  str(day1_fe))
            item_e_fe = next(r for r in rep_fe["recent"] if r["id"] == log_e.id)
            check("recent 的 E 回显 feedback label/note/updated_at 带 Z",
                  item_e_fe["feedback"] is not None
                  and item_e_fe["feedback"]["label"] == "correct"
                  and item_e_fe["feedback"]["note"] == "首次标注"
                  and item_e_fe["feedback"]["updated_at"].endswith("Z"),
                  str(item_e_fe["feedback"]))

            # 10.2 重复标注 E → incorrect，note=None（覆盖旧备注），原地更新同一行
            fb_e2 = await upsert_feedback(db, main_user.id, log_e.id, "incorrect", None)
            check("重复标注更新原记录（id/created_at 不变，label/note 更新）",
                  fb_e2.id == fb_e_id and fb_e2.created_at == fb_e_created
                  and fb_e2.label == "incorrect" and fb_e2.note is None
                  and fb_e2.updated_at is not None
                  and fb_e2.updated_at >= fb_e_updated,
                  f"id={fb_e2.id} created={fb_e2.created_at} updated={fb_e2.updated_at}")
            fb_count = await db.scalar(
                select(func.count()).select_from(AIAnswerFeedback)
                .where(AIAnswerFeedback.log_id == log_e.id)
            )
            check("同一 log_id 仍只有 1 条标注记录（无重复插入）", fb_count == 1, str(fb_count))
            rep_fe2 = await build_report(db, main_user.id)
            s_fe2 = rep_fe2["summary"]
            check("改判 incorrect 后：labeled=4、correct=2、accuracy=0.5",
                  s_fe2["labeled_count"] == 4 and s_fe2["correct_count"] == 2
                  and math.isclose(s_fe2["accuracy_rate"], 0.5),
                  str(s_fe2))
            day1_fe2 = next(r for r in rep_fe2["by_day"] if r["date"] == k1)
            check("当天 d1：labeled=1、correct=0、accuracy=0.0",
                  day1_fe2["labeled_count"] == 1 and day1_fe2["correct_count"] == 0
                  and day1_fe2["accuracy_rate"] == 0.0, str(day1_fe2))
            item_e_fe2 = next(r for r in rep_fe2["recent"] if r["id"] == log_e.id)
            check("更新后 recent 的 note 被清空为 None",
                  item_e_fe2["feedback"]["label"] == "incorrect"
                  and item_e_fe2["feedback"]["note"] is None,
                  str(item_e_fe2["feedback"]))

            # 10.3 删除 E 的标注 → True；再次删除 → False；报表回退
            check("delete_feedback 首次删除返回 True",
                  await delete_feedback(db, main_user.id, log_e.id) is True)
            check("delete_feedback 对不存在/已删记录返回 False",
                  await delete_feedback(db, main_user.id, log_e.id) is False)
            rep_del = await build_report(db, main_user.id)
            s_del = rep_del["summary"]
            check("删除后汇总回到种子状态：labeled=3、correct=2、accuracy=2/3",
                  s_del["labeled_count"] == 3 and s_del["correct_count"] == 2
                  and math.isclose(s_del["accuracy_rate"], 2 / 3),
                  str(s_del))
            item_e_del = next(r for r in rep_del["recent"] if r["id"] == log_e.id)
            check("删除后 recent 的 E feedback=None",
                  item_e_del["feedback"] is None, str(item_e_del["feedback"]))
            day1_del = next(r for r in rep_del["by_day"] if r["date"] == k1)
            check("删除后 d1 回到无标注：accuracy=None、label_coverage=0.0",
                  day1_del["accuracy_rate"] is None and day1_del["label_coverage"] == 0.0,
                  str(day1_del))

            # 10.4 首次标注允许 note 省略（None）
            fb_h = await upsert_feedback(db, main_user.id, log_h.id, "correct")
            check("首次标注省略 note → note is None 且已持久化",
                  fb_h.id is not None and fb_h.note is None
                  and fb_h.label == "correct" and fb_h.log_id == log_h.id)
            rep_fh = await build_report(db, main_user.id)
            check("H 标 correct 后：labeled=4、correct=3",
                  rep_fh["summary"]["labeled_count"] == 4
                  and rep_fh["summary"]["correct_count"] == 3)
            item_h_fh = next(r for r in rep_fh["recent"] if r["id"] == log_h.id)
            check("H 的 recent feedback note=None",
                  item_h_fh["feedback"]["label"] == "correct"
                  and item_h_fh["feedback"]["note"] is None,
                  str(item_h_fh["feedback"]))
            check("清理 H 的标注返回 True",
                  await delete_feedback(db, main_user.id, log_h.id) is True)

            # 10.5 归属校验：别人的日志/用户不能读改，非法 label 不落库
            print("\n[11] 标注归属与参数校验")
            # 他人尝试标注主用户的日志 → LookupError，原标注不变
            try:
                await upsert_feedback(db, other_user.id, log_a.id, "incorrect", "越权")
                check("他人 upsert 主用户日志抛 LookupError", False, "未抛异常")
            except LookupError:
                check("他人 upsert 主用户日志抛 LookupError", True)
            except Exception as exc:  # noqa: BLE001
                check("他人 upsert 主用户日志抛 LookupError", False, repr(exc))
            rep_auth = await build_report(db, main_user.id)
            item_a_auth = next(r for r in rep_auth["recent"] if r["id"] == log_a.id)
            check("越权尝试后 A 的标注仍为 correct/依据准确",
                  item_a_auth["feedback"] == {"label": "correct", "note": "依据准确",
                                              "updated_at": iso(fb_ts)},
                  str(item_a_auth["feedback"]))
            check("主用户报表标注计数未受越权影响",
                  rep_auth["summary"]["labeled_count"] == 3
                  and rep_auth["summary"]["correct_count"] == 2)

            # 主用户标注他人日志 → LookupError
            try:
                await upsert_feedback(db, main_user.id, log_other.id, "correct")
                check("主用户 upsert 他人日志抛 LookupError", False, "未抛异常")
            except LookupError:
                check("主用户 upsert 他人日志抛 LookupError", True)
            except Exception as exc:  # noqa: BLE001
                check("主用户 upsert 他人日志抛 LookupError", False, repr(exc))

            # 日志不存在 → LookupError
            try:
                await upsert_feedback(db, main_user.id, 999_999_999, "correct")
                check("不存在的 log_id 抛 LookupError", False, "未抛异常")
            except LookupError:
                check("不存在的 log_id 抛 LookupError", True)
            except Exception as exc:  # noqa: BLE001
                check("不存在的 log_id 抛 LookupError", False, repr(exc))

            # 非法 label → ValueError，且不会落库
            try:
                await upsert_feedback(db, main_user.id, log_h.id, "maybe", "非法标签")
                check("非法 label 抛 ValueError", False, "未抛异常")
            except ValueError:
                check("非法 label 抛 ValueError", True)
            except Exception as exc:  # noqa: BLE001
                check("非法 label 抛 ValueError", False, repr(exc))
            bad_count = await db.scalar(
                select(func.count()).select_from(AIAnswerFeedback)
                .where(AIAnswerFeedback.log_id == log_h.id)
            )
            check("非法 label 没有写入任何反馈行", bad_count == 0, str(bad_count))

            # 删除他人对 A 的标注 → False（feedback.user_id 是主人），A 标注仍在
            check("其他用户 delete A 的标注返回 False",
                  await delete_feedback(db, other_user.id, log_a.id) is False)
            rep_auth2 = await build_report(db, main_user.id)
            check("其他用户删除无效后 A 的标注仍在",
                  next(r for r in rep_auth2["recent"] if r["id"] == log_a.id)["feedback"]
                  is not None)

            # 他人对自己日志的标注独立可增删
            fb_other = await upsert_feedback(
                db, other_user.id, log_other.id, "correct", "别人的标注"
            )
            check("他人标注自己的日志成功", fb_other.user_id == other_user.id
                  and fb_other.log_id == log_other.id)
            rep_other2 = await build_report(db, other_user.id)
            check("他人报表 labeled=1/correct=1/accuracy=1.0",
                  rep_other2["summary"]["labeled_count"] == 1
                  and rep_other2["summary"]["correct_count"] == 1
                  and rep_other2["summary"]["accuracy_rate"] == 1.0)
            check("主用户报表不因他人自标而变化",
                  (await build_report(db, main_user.id))["summary"]["labeled_count"] == 3)
            check("他人删除自己的标注返回 True",
                  await delete_feedback(db, other_user.id, log_other.id) is True)
            rep_other3 = await build_report(db, other_user.id)
            check("他人删除后 labeled=0/accuracy=None",
                  rep_other3["summary"]["labeled_count"] == 0
                  and rep_other3["summary"]["accuracy_rate"] is None)

            # 最终一致性：所有增删后主用户回到种子状态
            rep_final = await build_report(db, main_user.id)
            check("最终主用户报表回到种子口径（8 calls/3 labeled/2 correct）",
                  rep_final["summary"]["calls"] == 8
                  and rep_final["summary"]["labeled_count"] == 3
                  and rep_final["summary"]["correct_count"] == 2
                  and rep_final["summary"]["hit_rate"] == 0.5
                  and math.isclose(rep_final["summary"]["citation_coverage"], 0.6)
                  and [r["id"] for r in rep_final["recent"]] == expected_order,
                  str(rep_final["summary"]))
        finally:
            # ------------------------------------------------------------ 清理
            await db.rollback()
            if created_user_ids:
                await db.execute(
                    delete(AIAnswerFeedback).where(
                        AIAnswerFeedback.user_id.in_(created_user_ids)
                    )
                )
                await db.execute(
                    delete(AIUsageLog).where(AIUsageLog.user_id.in_(created_user_ids))
                )
            if created_bot_ids:
                await db.execute(delete(Bot).where(Bot.id.in_(created_bot_ids)))
            if created_user_ids:
                await db.execute(delete(User).where(User.id.in_(created_user_ids)))
            await db.commit()

            print("\n[清理] 测试数据收尾")
            left_fb = await db.scalar(
                select(func.count()).select_from(AIAnswerFeedback)
                .where(AIAnswerFeedback.user_id.in_(created_user_ids))
            )
            left_logs = await db.scalar(
                select(func.count()).select_from(AIUsageLog)
                .where(AIUsageLog.user_id.in_(created_user_ids))
            )
            left_bots = await db.scalar(
                select(func.count()).select_from(Bot)
                .where(Bot.id.in_(created_bot_ids))
            )
            left_users = await db.scalar(
                select(func.count()).select_from(User)
                .where(User.id.in_(created_user_ids))
            )
            check("测试产生的 feedback/logs/bots/users 全部清理干净",
                  left_fb == 0 and left_logs == 0 and left_bots == 0 and left_users == 0,
                  f"feedback={left_fb}, logs={left_logs}, bots={left_bots}, users={left_users}")
            await engine.dispose()

    print(f"\n{'=' * 44}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
