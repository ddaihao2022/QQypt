"""定时消息调度器：常驻 asyncio 任务 + 标准库 cron 解析。

设计取舍
--------
* **一个常驻任务，每 30 秒扫一次**。不引入 APScheduler / croniter：只需要
  「到点了发出去」，多一个后台线程、多一套 jobstore 反而更难排查。
* **时间用本机本地时间（naive）**。``daily_time="09:30"`` 就是用户眼里的 9:30；
  前端把 ``next_run_at`` 直接 ``new Date(...)`` 也是按本地时间解释的，两边一致。
  （库里其他表的 ``created_at`` 用的是 utcnow，那是历史包袱，与调度无关。）
* **单条失败不许炸循环**：每条规则独立开 DB 会话、独立 try，异常只写进
  ``last_result``，然后继续下一条。
* **复用 dispatcher 的发送链路**：``Reply`` + ``deliver()`` + ``log_send()``。
  主动消息和被动回复因此共用同一套 payload 组装、同一张 ``send_logs`` 表
  （``passive=False``），「到底发出去没」只需要看一个地方。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.db.base import AsyncSessionLocal
from app.models.bot import Bot
from app.models.schedule import ScheduledMessage
from app.services.dispatcher import IncomingMessage, Reply, deliver, log_send
from app.services.qq_api import QQApiError

logger = logging.getLogger(__name__)

#: 扫描间隔（秒）
SCAN_INTERVAL_SECONDS = 30
#: 每次最多处理几条，防止一次积压把事件循环占太久
BATCH_SIZE = 20
#: cron 往后找多少天，找不到就认为这条表达式没救了
CRON_SEARCH_DAYS = 365
#: 单条发送的超时，避免凭据错误时把 30 秒的节拍拖垮
SEND_TIMEOUT_SECONDS = 20

_SCENES = ("group", "c2c")


# ---------------------------------------------------------------- cron 解析


def _cron_int(text: str) -> int:
    value = (text or "").strip()
    if not value.isdigit():
        raise ValueError(f"cron 里的「{text}」不是数字")
    return int(value)


def _parse_cron_field(
    raw: str, low: int, high: int, *, weekday: bool = False
) -> tuple[list[int], bool]:
    """解析单个 cron 字段，返回 (取值列表, 是否写了限制)。

    支持 ``*``、数字、``a-b``、``*/n``、``a-b/n``、``a/n`` 与逗号列表。
    ``weekday=True`` 时把 7 归一成 0（周日两种写法都认）。
    """
    expr = (raw or "").strip()
    if not expr:
        raise ValueError(f"cron 缺少字段，应为 {'分 时 日 月 周'}")

    bound = 7 if weekday else high
    values: set[int] = set()
    restricted = expr != "*"

    for chunk in expr.split(","):
        item = chunk.strip()
        if not item:
            raise ValueError(f"cron 字段「{raw}」里有空项")

        step = 1
        if "/" in item:
            item, _, step_raw = item.partition("/")
            step = _cron_int(step_raw)
            if step <= 0:
                raise ValueError("cron 步长必须大于 0")
            item = item.strip() or "*"

        if item == "*":
            start, end = low, bound
        elif "-" in item:
            left, _, right = item.partition("-")
            start, end = _cron_int(left), _cron_int(right)
            if step > 1:
                end = min(end, bound)
        else:
            start = _cron_int(item)
            # "5/10" 等价于 "5-最大值/10"
            end = bound if step > 1 else start

        if start > end:
            raise ValueError(f"cron 字段「{raw}」的区间 {start}-{end} 不合法")
        if start < low or end > bound:
            raise ValueError(f"cron 字段「{raw}」超出取值范围 {low}-{high}")

        values.update(range(start, end + 1, step))

    if weekday:
        values = {v % 7 for v in values}
    if not values:
        raise ValueError(f"cron 字段「{raw}」没有可取的值")
    return sorted(values), restricted


@dataclass(frozen=True)
class CronSpec:
    """解析后的 5 段表达式，匹配时只用集合查表。"""

    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: tuple[int, ...]
    months: tuple[int, ...]
    weekdays: tuple[int, ...]  # 0=周日
    days_restricted: bool
    weekdays_restricted: bool

    def matches_day(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        in_days = day.day in self.days
        # isoweekday: 周一 1 ... 周日 7，取模后与 cron 的 0=周日 对齐
        in_week = (day.isoweekday() % 7) in self.weekdays
        # 与 vixie cron 一致：日、周都写了限制时取「或」，否则谁写了听谁
        if self.days_restricted and self.weekdays_restricted:
            return in_days or in_week
        if self.days_restricted:
            return in_days
        if self.weekdays_restricted:
            return in_week
        return True


def parse_cron(expr: str | None) -> CronSpec:
    """解析 5 段 cron；不合法就抛 ValueError（消息直接给人看）。"""
    parts = (expr or "").split()
    if len(parts) != 5:
        raise ValueError("cron 表达式必须是 5 段：分 时 日 月 周")

    minutes, _ = _parse_cron_field(parts[0], 0, 59)
    hours, _ = _parse_cron_field(parts[1], 0, 23)
    days, days_restricted = _parse_cron_field(parts[2], 1, 31)
    months, _ = _parse_cron_field(parts[3], 1, 12)
    weekdays, weekdays_restricted = _parse_cron_field(parts[4], 0, 6, weekday=True)

    return CronSpec(
        minutes=tuple(minutes),
        hours=tuple(hours),
        days=tuple(days),
        months=tuple(months),
        weekdays=tuple(weekdays),
        days_restricted=days_restricted,
        weekdays_restricted=weekdays_restricted,
    )


def next_cron_time(spec: CronSpec, base: datetime) -> datetime | None:
    """算出 ``base`` 之后第一个匹配时刻；``CRON_SEARCH_DAYS`` 天内找不到返回 None。

    先按天筛（月 / 日 / 周），再在命中的那天里按时、分取最小可行时刻，
    最多 24*60 次比较，比逐分钟扫一年小三个数量级。
    """
    start = (base + timedelta(minutes=1)).replace(second=0, microsecond=0)
    deadline = base + timedelta(days=CRON_SEARCH_DAYS)

    day = start.date()
    last_day = deadline.date()
    while day <= last_day:
        if spec.matches_day(day):
            for hour in spec.hours:
                for minute in spec.minutes:
                    candidate = datetime(day.year, day.month, day.day, hour, minute)
                    if start <= candidate <= deadline:
                        return candidate
        day += timedelta(days=1)
    return None


# ---------------------------------------------------------------- 下次时间


def parse_daily_time(raw: str | None) -> tuple[int, int]:
    """把 "09:30" 拆成 (9, 30)；不合法抛 ValueError。"""
    text = (raw or "").strip()
    if not text:
        raise ValueError("每天定时需要填写 HH:MM，例如 09:30")
    parts = text.split(":")
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        raise ValueError(f"时间「{text}」格式不对，应为 HH:MM，例如 09:30")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间「{text}」超出范围，应为 00:00 - 23:59")
    return hour, minute


def compute_next_run(row: ScheduledMessage, now: datetime | None = None) -> datetime:
    """按 ``schedule_type`` 算下一次执行时间；配置不合法抛 ValueError。"""
    now = now or datetime.now()
    stype = (row.schedule_type or "interval").strip()

    if stype == "interval":
        minutes = int(row.interval_minutes or 0)
        if minutes <= 0:
            raise ValueError("间隔模式需要填写大于 0 的分钟数")
        return now + timedelta(minutes=minutes)

    if stype == "daily":
        hour, minute = parse_daily_time(row.daily_time)
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)  # 今天这个点已经过了，明天见
        return candidate

    if stype == "cron":
        spec = parse_cron(row.cron_expr)
        nxt = next_cron_time(spec, now)
        if nxt is None:
            raise ValueError("cron 表达式无法匹配")
        return nxt

    raise ValueError(f"未知的调度方式：{stype}")


# ---------------------------------------------------------------- 发什么


def build_reply(row: ScheduledMessage) -> Reply:
    """把库里的配置还原成统一的 Reply（与快捷回复共用同一套发送逻辑）。"""
    try:
        extra = json.loads(row.extra_json or "{}")
    except (TypeError, ValueError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}

    kind = row.kind or "text"
    if kind == "markdown":
        return Reply(
            kind="markdown",
            content=row.content,
            markdown={"content": row.content},
            keyboard=extra.get("keyboard") or None,
        )
    if kind == "card":
        return Reply(
            kind="card",
            content=row.content,
            card=extra.get("card") or {"type": "tuwen", "content": {}},
        )
    if kind == "ark":
        return Reply(kind="ark", content=row.content, ark=extra.get("ark") or {})
    return Reply(kind="text", content=row.content)


def build_message(row: ScheduledMessage, bot_id: int) -> IncomingMessage:
    """构造一条「没有 msg_id」的消息：这就是主动推送，不占被动回复次数。"""
    scene = row.scene if row.scene in _SCENES else "group"
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"scheduled:{row.id}",
        event_type="SCHEDULED_MESSAGE",
        scene=scene,
        content=row.content or "",
        msg_id=None,
        group_openid=row.target if scene == "group" else None,
        user_openid=row.target if scene == "c2c" else None,
    )


# ---------------------------------------------------------------- 执行一条


async def fire_once(
    row_id: int, *, manual: bool = False, now: datetime | None = None
) -> tuple[bool, str]:
    """执行一条规则，返回 (是否成功, last_result)。

    ``manual=True`` 是「立即执行」：写 last_run_at / run_count，
    但**不动** next_run_at，原有排期照旧。
    """
    started = time.perf_counter()
    now = now or datetime.now()

    async with AsyncSessionLocal() as session:
        row = await session.get(ScheduledMessage, row_id)
        if row is None:
            return False, "规则不存在"

        bot = await session.get(Bot, row.bot_id)
        if bot is None:
            row.last_run_at = now
            row.run_count = (row.run_count or 0) + 1
            row.last_result = "failed: 机器人不存在"
            row.enabled = False
            row.next_run_at = None
            await session.commit()
            return False, row.last_result

        reply = build_reply(row)
        msg = build_message(row, bot.id)

        result: dict | None = None
        error: Exception | None = None
        try:
            result = await asyncio.wait_for(
                deliver(bot, msg, reply), timeout=SEND_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            error = QQApiError(0, f"发送超时（超过 {SEND_TIMEOUT_SECONDS} 秒）")
        except Exception as exc:  # noqa: BLE001 - 单条失败不许炸循环
            error = exc

        row.last_run_at = now
        row.run_count = (row.run_count or 0) + 1
        if error is None:
            row.last_result = "success"
        else:
            message = getattr(error, "message", None) or str(error)
            code = getattr(error, "code", None)
            row.last_result = (f"failed: [{code}] {message}" if code else f"failed: {message}")[:200]

        if not manual:
            try:
                row.next_run_at = compute_next_run(row, now)
            except ValueError as exc:
                # 表达式救不回来：停掉，别每 30 秒重试一次刷日志
                row.next_run_at = None
                row.enabled = False
                row.last_result = f"failed: {exc}"[:200]

        try:
            await log_send(
                session,
                bot,
                msg,
                reply,
                result=result,
                error=error,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:  # noqa: BLE001 - 日志写失败不影响调度
            logger.warning("定时消息 %s 写发送日志失败：%s", row_id, exc)

        await session.commit()
        return error is None, row.last_result or ""


# ---------------------------------------------------------------- 扫描


async def run_due(now: datetime | None = None) -> int:
    """扫一轮到期规则，返回本轮处理条数。"""
    now = now or datetime.now()

    async with AsyncSessionLocal() as session:
        row_ids = (
            await session.execute(
                select(ScheduledMessage.id)
                .where(
                    ScheduledMessage.enabled.is_(True),
                    ScheduledMessage.next_run_at.is_not(None),
                    ScheduledMessage.next_run_at <= now,
                )
                .order_by(ScheduledMessage.next_run_at.asc())
                .limit(BATCH_SIZE)
            )
        ).scalars().all()

    for row_id in row_ids:
        try:
            await fire_once(row_id, now=now)
        except Exception:  # noqa: BLE001
            logger.exception("定时消息 %s 执行异常，跳过", row_id)
    return len(row_ids)


async def bootstrap(now: datetime | None = None) -> int:
    """启动兜底：enabled 但没有 ``next_run_at`` 的记录补算一次。

    「把开关打开但没算时间」最容易发生在老数据 / 手工改库之后，
    不补算这些规则会静默地永不触发。
    """
    now = now or datetime.now()
    fixed = 0

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(ScheduledMessage).where(
                    ScheduledMessage.enabled.is_(True),
                    ScheduledMessage.next_run_at.is_(None),
                )
            )
        ).scalars().all()

        for row in rows:
            try:
                row.next_run_at = compute_next_run(row, now)
                fixed += 1
            except ValueError as exc:
                row.enabled = False
                row.last_result = f"failed: {exc}"[:200]
                logger.warning("定时消息 %s 无法排期（%s），已停用", row.id, exc)
        await session.commit()

    if fixed:
        logger.info("定时消息：补算 %d 条的下次执行时间", fixed)
    return fixed


# ---------------------------------------------------------------- 生命周期

_task: asyncio.Task | None = None


async def _loop() -> None:
    logger.info("定时消息调度器已启动（每 %d 秒扫一次）", SCAN_INTERVAL_SECONDS)
    while True:
        try:
            count = await run_due()
            if count:
                logger.info("定时消息：本批执行 %d 条", count)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 循环不能死
            logger.exception("定时消息扫描出错，%d 秒后重试", SCAN_INTERVAL_SECONDS)
        await asyncio.sleep(SCAN_INTERVAL_SECONDS)


async def start_scheduler() -> None:
    """在 lifespan 里调用；重复调用是安全的。"""
    global _task
    if _task is not None and not _task.done():
        return
    try:
        await bootstrap()
    except Exception:  # noqa: BLE001
        logger.exception("定时消息补算失败，仍继续启动调度器")
    _task = asyncio.create_task(_loop(), name="scheduled-messages")


async def stop_scheduler() -> None:
    global _task
    task, _task = _task, None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    logger.info("定时消息调度器已停止")
