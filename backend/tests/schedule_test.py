"""定时消息测试：cron/daily/interval 的下次时间 + 接口 + 调度器真跑一轮。

用法（在 backend 目录，后端在 8000 跑着，且已加载最新代码）：
    python tests\\schedule_test.py

分两段：
1. **纯函数段**：直接调 ``app.services.scheduler`` 的 cron 解析 / 下次时间计算，
   用固定时间点断言，结果与机器时间无关，可重复。
2. **接口 + 调度器段**：走真实 HTTP，最后把 interval 规则的 ``next_run_at``
   改到 1 秒前，等调度器自己扫到并执行（凭据是假的，发送必然失败，
   但 run_count 与 last_result 必须被写上 —— 这才能证明它真的跑过）。
"""
from __future__ import annotations

import asyncio
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from app.services import scheduler as sched  # noqa: E402

BASE = "http://127.0.0.1:8000"
SECRET = "S" * 32
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {str(extra)[:300]}")


# ---------------------------------------------------------------- 直接改库


def run_db(fn):
    """每次开一个独立引擎：asyncio.run 会新建事件循环，复用连接池会串 loop。"""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.core.config import settings

    async def _main():
        engine = create_async_engine(settings.DATABASE_URL)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with factory() as session:
                return await fn(session)
        finally:
            await engine.dispose()

    return asyncio.run(_main())


def force_due(schedule_id: int) -> None:
    """把 next_run_at 改到 1 秒前，让调度器这一轮就能扫到。"""
    from app.models.schedule import ScheduledMessage

    async def _fn(session):
        row = await session.get(ScheduledMessage, schedule_id)
        if row is None:
            return
        row.next_run_at = datetime.now() - timedelta(seconds=1)
        await session.commit()

    run_db(_fn)


def read_db(schedule_id: int) -> dict:
    from app.models.schedule import ScheduledMessage

    async def _fn(session):
        row = await session.get(ScheduledMessage, schedule_id)
        if row is None:
            return {}
        return {
            "run_count": row.run_count or 0,
            "last_result": row.last_result,
            "last_run_at": row.last_run_at,
            "next_run_at": row.next_run_at,
            "enabled": bool(row.enabled),
        }

    return run_db(_fn)


# ---------------------------------------------------------------- 纯函数段


def unit_tests() -> None:
    print("1) cron 解析与下次时间（固定时间点，与机器时间无关）")

    spec = sched.parse_cron("0 9 * * 1-5")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 10, 0))  # 周六 10:00
    check("工作日 9 点：周六 → 下周一 09:00", got == datetime(2026, 12, 14, 9, 0), got)

    spec = sched.parse_cron("*/15 * * * *")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 10, 7))
    check("*/15：10:07 → 10:15", got == datetime(2026, 12, 12, 10, 15), got)

    spec = sched.parse_cron("5,35 8-9 * * *")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 9, 20))
    check("逗号 + 区间：09:20 → 09:35", got == datetime(2026, 12, 12, 9, 35), got)

    spec = sched.parse_cron("0 9 * * 7")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 10, 0))
    check("周字段 7 当周日：周六 → 周日 09:00", got == datetime(2026, 12, 13, 9, 0), got)

    spec = sched.parse_cron("0 0 1 * *")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 10, 0))
    check("每月 1 号：→ 2027-01-01 00:00", got == datetime(2027, 1, 1, 0, 0), got)

    spec = sched.parse_cron("0 0 30 2 *")
    got = sched.next_cron_time(spec, datetime(2026, 12, 12, 10, 0))
    check("2 月 30 号一年内无解 → None", got is None, got)

    for bad in ("61 * * * *", "0 9 * *", "* * * * * *", "*/0 * * * *", "abc * * * *", "9-5 * * * *"):
        raised = False
        try:
            sched.parse_cron(bad)
        except ValueError:
            raised = True
        check(f"非法 cron 被拒：{bad}", raised)

    print("2) daily / interval 的下次时间")
    row = SimpleNamespace(schedule_type="daily", daily_time="09:30")
    got = sched.compute_next_run(row, datetime(2026, 12, 12, 8, 0))
    check("daily 未到点 → 当天 09:30", got == datetime(2026, 12, 12, 9, 30), got)

    got = sched.compute_next_run(row, datetime(2026, 12, 12, 10, 0))
    check("daily 已过点 → 次日 09:30", got == datetime(2026, 12, 13, 9, 30), got)

    row = SimpleNamespace(schedule_type="interval", interval_minutes=7)
    got = sched.compute_next_run(row, datetime(2026, 12, 12, 8, 0))
    check("interval = now + N 分钟", got == datetime(2026, 12, 12, 8, 7), got)

    row = SimpleNamespace(schedule_type="cron", cron_expr="0 0 30 2 *")
    raised = False
    try:
        sched.compute_next_run(row, datetime(2026, 12, 12, 8, 0))
    except ValueError as exc:
        raised = "无法匹配" in str(exc)
    check("算不出来的 cron 抛「无法匹配」", raised)


# ---------------------------------------------------------------- 接口段


def main() -> int:
    unit_tests()

    client = httpx.Client(base_url=BASE, timeout=60.0)

    print("3) 注册账号、绑定机器人")
    user_name = f"sched_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": user_name, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": user_name, "password": PASSWORD})
    headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    appid = f"1071{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": SECRET, "skip_verify": True, "remark": "定时消息测试"},
        headers=headers,
    )
    check("绑定机器人", r.status_code == 201, r.text)
    bot_id = r.json()["bot"]["id"]

    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    check("初始列表为空", r.status_code == 200 and r.json() == [], r.text[:200])

    print("4) daily：下次时间 = 未来一分钟内的那个 HH:MM")
    now = datetime.now()
    target = (now + timedelta(minutes=2)).replace(second=0, microsecond=0)
    daily_time = target.strftime("%H:%M")
    r = client.post(
        "/api/v1/schedule",
        json={
            "bot_id": bot_id,
            "name": "每天定时",
            "content": "早安，今天的任务清单已更新",
            "kind": "text",
            "scene": "group",
            "target": "GROUP_SCHEDULE_TEST",
            "schedule_type": "daily",
            "daily_time": daily_time,
        },
        headers=headers,
    )
    check("创建 daily 规则", r.status_code == 201, r.text)
    daily_row = r.json() if r.status_code == 201 else {}
    daily_id = daily_row.get("id")
    next_run = daily_row.get("next_run_at")
    check("daily 有 next_run_at", bool(next_run), str(daily_row))
    if next_run:
        nxt = datetime.fromisoformat(next_run)
        check("daily next_run_at 在将来", nxt > now, str(nxt))
        check(
            "daily next_run_at 落在同一天（按本机时间）",
            nxt.date() == target.date(),
            f"{nxt} vs {target}",
        )
        check(
            "daily next_run_at 是目标 HH:MM",
            (nxt.hour, nxt.minute) == (target.hour, target.minute),
            str(nxt),
        )

    print("5) cron：下次时间落在 5 分钟内且秒为 0")
    r = client.post(
        "/api/v1/schedule",
        json={
            "bot_id": bot_id,
            "name": "每 5 分钟",
            "content": "整点提醒：别忘了喝水",
            "kind": "text",
            "scene": "c2c",
            "target": "USER_SCHEDULE_TEST",
            "schedule_type": "cron",
            "cron_expr": "*/5 * * * *",
        },
        headers=headers,
    )
    check("创建 cron 规则", r.status_code == 201, r.text)
    cron_row = r.json() if r.status_code == 201 else {}
    cron_id = cron_row.get("id")
    if cron_row.get("next_run_at"):
        nxt = datetime.fromisoformat(cron_row["next_run_at"])
        delta = (nxt - datetime.now()).total_seconds()
        check("cron next_run_at 在 0~5 分钟内", 0 < delta <= 300, f"{delta}s")
        check("cron next_run_at 秒数为 0", nxt.second == 0 and nxt.microsecond == 0, str(nxt))

    print("6) 非法 cron → 400")
    for bad in ("61 * * * *", "0 9 * *", "0 0 30 2 *"):
        r = client.post(
            "/api/v1/schedule",
            json={
                "bot_id": bot_id,
                "content": "坏表达式",
                "scene": "group",
                "target": "GROUP_SCHEDULE_TEST",
                "schedule_type": "cron",
                "cron_expr": bad,
            },
            headers=headers,
        )
        check(f"非法 cron 创建被拒 400：{bad}", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

    r = client.post(
        "/api/v1/schedule",
        json={
            "bot_id": bot_id,
            "content": "奇怪的时间",
            "scene": "group",
            "target": "GROUP_SCHEDULE_TEST",
            "schedule_type": "daily",
            "daily_time": "25:99",
        },
        headers=headers,
    )
    check("非法 daily_time 被拒 400", r.status_code == 400, f"{r.status_code} {r.text[:120]}")

    print("7) interval：每 1 分钟")
    r = client.post(
        "/api/v1/schedule",
        json={
            "bot_id": bot_id,
            "name": "每分钟",
            "content": "定时消息调度器自检",
            "kind": "text",
            "scene": "group",
            "target": "GROUP_SCHEDULE_TEST",
            "schedule_type": "interval",
            "interval_minutes": 1,
        },
        headers=headers,
    )
    check("创建 interval 规则", r.status_code == 201, r.text)
    interval_row = r.json() if r.status_code == 201 else {}
    interval_id = interval_row.get("id")
    if interval_row.get("next_run_at"):
        delta = (datetime.fromisoformat(interval_row["next_run_at"]) - datetime.now()).total_seconds()
        check("interval next_run_at ≈ 1 分钟后", 0 < delta <= 130, f"{delta}s")

    print("8) /run 立即执行：run_count +1，排期不变")
    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    before = {row["id"]: row for row in (r.json() if r.status_code == 200 else [])}
    before_cron = before.get(cron_id, {})
    r = client.post(f"/api/v1/schedule/{cron_id}/run", headers=headers)
    check("立即执行返回 200", r.status_code == 200, r.text[:200])
    after_cron = r.json() if r.status_code == 200 else {}
    check(
        "run_count 从 %s → %s" % (before_cron.get("run_count"), after_cron.get("run_count")),
        (after_cron.get("run_count") or 0) == (before_cron.get("run_count") or 0) + 1,
        str(after_cron.get("run_count")),
    )
    check("立即执行写了 last_result", bool(after_cron.get("last_result")), str(after_cron.get("last_result")))
    check(
        "立即执行不改原有排期",
        after_cron.get("next_run_at") == before_cron.get("next_run_at"),
        f'{before_cron.get("next_run_at")} -> {after_cron.get("next_run_at")}',
    )

    print("9) toggle：关闭后 next_run_at 变 null，开启后重算")
    r = client.post(f"/api/v1/schedule/{interval_id}/toggle", json={"enabled": False}, headers=headers)
    check("关闭返回 200", r.status_code == 200, r.text[:200])
    check("关闭后 next_run_at 为 null", (r.json() or {}).get("next_run_at") is None, r.text[:200])

    r = client.post(f"/api/v1/schedule/{interval_id}/toggle", json={"enabled": True}, headers=headers)
    check("开启返回 200", r.status_code == 200, r.text[:200])
    check("开启后重新算出 next_run_at", bool((r.json() or {}).get("next_run_at")), r.text[:200])

    print("10) 调度器真跑一轮：改库到 1 秒前，等它自己扫到")
    before_db = read_db(interval_id)
    force_due(interval_id)
    deadline = time.time() + 75
    fired = {}
    while time.time() < deadline:
        time.sleep(5)
        fired = read_db(interval_id)
        if (fired.get("run_count") or 0) > (before_db.get("run_count") or 0):
            break
    check(
        "run_count 增加了（%s → %s）" % (before_db.get("run_count"), fired.get("run_count")),
        (fired.get("run_count") or 0) > (before_db.get("run_count") or 0),
        str(fired),
    )
    check("last_result 被写入（凭据是假的，必然是 failed）", bool(fired.get("last_result")), str(fired))
    check("last_run_at 被写入", bool(fired.get("last_run_at")), str(fired))
    check("执行后已重算下次时间", bool(fired.get("next_run_at")), str(fired))

    # 调度器必须留一条主动推送的发送日志
    r = client.get("/api/v1/ops/send-logs", headers=headers, params={"bot_id": bot_id})
    logs = (r.json() or {}).get("items", []) if r.status_code == 200 else []
    check(
        "send_logs 里有 passive=False 的主动消息",
        any(log.get("passive") is False for log in logs),
        str([(log.get("passive"), log.get("status")) for log in logs[:5]]),
    )

    print("11) 启动兜底：enabled 但 next_run_at 为空的记录会被补算")
    from app.models.schedule import ScheduledMessage

    async def _make_orphan(session):
        row = ScheduledMessage(
            bot_id=bot_id,
            name="补算用例",
            content="x",
            scene="group",
            target="GROUP_BOOT_TEST",
            schedule_type="interval",
            interval_minutes=10,
            enabled=True,
            next_run_at=None,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id

    orphan_id = run_db(_make_orphan)
    check("插入一条未排期规则", bool(orphan_id), str(orphan_id))
    fixed = run_db(lambda session: sched.bootstrap())
    check("bootstrap 补算了规则", fixed >= 1, str(fixed))
    check("补算后 next_run_at 有值", bool(read_db(orphan_id).get("next_run_at")), str(read_db(orphan_id)))

    print("12) 越权访问别人的规则 → 404")
    other = f"other_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": other, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": other, "password": PASSWORD})
    other_headers = {"Authorization": f"Bearer {(r.json() or {}).get('access_token', '')}"}

    r = client.get("/api/v1/schedule", headers=other_headers, params={"bot_id": bot_id})
    check("别人的机器人列表 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")
    r = client.patch(f"/api/v1/schedule/{daily_id}", json={"name": "篡改"}, headers=other_headers)
    check("改别人的规则 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")
    r = client.post(f"/api/v1/schedule/{daily_id}/run", headers=other_headers)
    check("执行别人的规则 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")
    r = client.post(
        f"/api/v1/schedule/{daily_id}/toggle", json={"enabled": False}, headers=other_headers
    )
    check("启停别人的规则 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")
    r = client.delete(f"/api/v1/schedule/{daily_id}", headers=other_headers)
    check("删别人的规则 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")

    print("13) 更新与删除")
    r = client.patch(
        f"/api/v1/schedule/{daily_id}",
        json={"content": "早安，今天有 3 个待办", "interval_minutes": 5},
        headers=headers,
    )
    check("修改规则 200", r.status_code == 200 and "3 个待办" in r.json().get("content", ""), r.text[:200])
    check("修改后重算了 next_run_at", bool((r.json() or {}).get("next_run_at")), r.text[:200])

    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    check("列表包含三条规则", r.status_code == 200 and len(r.json()) >= 3, r.text[:200])

    r = client.delete(f"/api/v1/schedule/{daily_id}", headers=headers)
    check("删除 204", r.status_code == 204, f"{r.status_code} {r.text[:120]}")
    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    left = [row["id"] for row in (r.json() if r.status_code == 200 else [])]
    check("删除后不在列表里", daily_id not in left, str(left))

    print("14) 清理：删掉本次创建的规则（否则它们会每分钟撞一次假凭据）")
    for row_id in left:
        client.delete(f"/api/v1/schedule/{row_id}", headers=headers)
    r = client.get("/api/v1/schedule", headers=headers, params={"bot_id": bot_id})
    check("清理后列表为空", r.status_code == 200 and r.json() == [], r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
