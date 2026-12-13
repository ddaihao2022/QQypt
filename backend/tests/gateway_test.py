"""网关重连策略测试（不连网、不连库）。

覆盖 2026-12-12 修掉的三个真实问题：

1. **凭据错误必须停**：AppID 被删/Secret 不匹配时，原来的实现会每 60 秒重连一次、
   把日志刷满。现在遇到 ``QQAuthError`` 或 100007/100016/100017 就置
   ``status=error`` + 人话原因并退出循环，只尝试一次。
2. **op7 不算故障**：官方运维时会下发 op7 要求重连，原来被当成普通异常写进
   ``ws_last_error``，前端会闪一个红色错误。现在走「立刻重连」分支。
3. **running 要按任务判断**：凭据失效后 worker 对象还在（为了把最后错误留给前端），
   但任务已结束，``manager.status()["running"]`` 必须是 False。

用法（在 backend 目录）：
    python tests/gateway_test.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.services import qq_gateway as gw  # noqa: E402
from app.services.qq_api import QQApiError, QQAuthError  # noqa: E402

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {extra}")


class Recorder:
    """替换 _set_status：只记录状态变化，不写库。"""

    def __init__(self, worker: "gw.BotGateway") -> None:
        self.worker = worker
        self.seen: list[tuple[str, str | None]] = []
        worker._set_status = self.record  # type: ignore[method-assign]

    async def record(self, status: str, error: str | None = None) -> None:
        self.seen.append((status, error))
        self.worker.status = status
        self.worker.last_error = error

    @property
    def statuses(self) -> list[str]:
        return [s for s, _ in self.seen]


def make_worker() -> "gw.BotGateway":
    return gw.BotGateway(bot_id=1, appid="102000001", secret="S" * 32, intents=gw.DEFAULT_INTENTS)


# ---------------------------------------------------------------- 1) 凭据错误
async def case_auth_error_stops() -> None:
    print("1) Secret/AppID 不匹配 → 停止重连，只试一次")

    calls = {"n": 0}

    async def fake_run_session(self) -> None:
        calls["n"] += 1
        raise QQAuthError(100016, "invalid appid or secret")

    original = gw.BotGateway._run_session
    gw.BotGateway._run_session = fake_run_session  # type: ignore[method-assign]
    try:
        worker = make_worker()
        rec = Recorder(worker)
        await asyncio.wait_for(worker.run(), timeout=5)
    finally:
        gw.BotGateway._run_session = original

    check("只尝试连接 1 次", calls["n"] == 1, f"实际 {calls['n']} 次")
    check("最终状态是 error", worker.status == gw.STATUS_ERROR, worker.status)
    check("原因里带了人话提示", gw.AUTH_FAILURE_HINT in (worker.last_error or ""), str(worker.last_error))
    check("原因里保留了原始错误码", "100016" in (worker.last_error or ""), str(worker.last_error))
    check("没有进入 reconnecting", gw.STATUS_RECONNECTING not in rec.statuses, str(rec.statuses))


async def case_fatal_code_stops() -> None:
    print("2) 普通 QQApiError 但码是 100007（AppID 被删）→ 同样停止")

    calls = {"n": 0}

    async def fake_run_session(self) -> None:
        calls["n"] += 1
        raise QQApiError(100007, "appid invalid")

    original = gw.BotGateway._run_session
    gw.BotGateway._run_session = fake_run_session  # type: ignore[method-assign]
    try:
        worker = make_worker()
        Recorder(worker)
        await asyncio.wait_for(worker.run(), timeout=5)
    finally:
        gw.BotGateway._run_session = original

    check("只尝试连接 1 次", calls["n"] == 1, f"实际 {calls['n']} 次")
    check("状态是 error", worker.status == gw.STATUS_ERROR, worker.status)
    check("原因含 100007", "100007" in (worker.last_error or ""), str(worker.last_error))


async def case_transient_retries() -> None:
    print("3) 网络类错误（非凭据）→ 会重试，不会一次就放弃")

    calls = {"n": 0}

    async def fake_run_session(self) -> None:
        calls["n"] += 1
        if calls["n"] >= 2:
            self._stop.set()          # 第二次后主动收工，避免测试卡住
        raise RuntimeError("connection reset by peer")

    original = gw.BotGateway._run_session
    gw.BotGateway._run_session = fake_run_session  # type: ignore[method-assign]
    try:
        worker = make_worker()
        rec = Recorder(worker)
        await asyncio.wait_for(worker.run(), timeout=10)
    finally:
        gw.BotGateway._run_session = original

    check("至少重试 2 次", calls["n"] >= 2, f"实际 {calls['n']} 次")
    check("出现过 reconnecting", gw.STATUS_RECONNECTING in rec.statuses, str(rec.statuses))
    check("按 stop 结束后是 offline", worker.status == gw.STATUS_OFFLINE, worker.status)


# ---------------------------------------------------------------- 4) op7
async def case_op7_is_not_error() -> None:
    print("4) op7（服务端要求重连）→ 不写错误，带极短间隔重连")

    calls = {"n": 0}

    async def fake_run_session(self) -> None:
        calls["n"] += 1
        raise gw._Reconnect()

    original = gw.BotGateway._run_session
    gw.BotGateway._run_session = fake_run_session  # type: ignore[method-assign]
    try:
        worker = make_worker()
        rec = Recorder(worker)

        task = asyncio.create_task(worker.run())
        # 每轮之间有 RECONNECT_GRACE 的间隔，睡够两轮再收工
        await asyncio.sleep(gw.RECONNECT_GRACE * 2 + 0.4)
        worker._stop.set()
        await asyncio.wait_for(task, timeout=5)
    finally:
        gw.BotGateway._run_session = original

    check("重连了多次", calls["n"] >= 2, f"实际 {calls['n']} 次")
    check("从未进入 error", gw.STATUS_ERROR not in rec.statuses, str(rec.statuses))
    check("每轮都有 reconnecting", rec.statuses.count(gw.STATUS_RECONNECTING) >= 2, str(rec.statuses))
    check("空转有间隔（轮数受限）", calls["n"] <= 8, f"实际 {calls['n']} 次")


# ---------------------------------------------------------------- 5) manager
async def case_manager_running_flag() -> None:
    print("5) 任务结束后 manager.status() 的 running 必须是 False")

    mgr = gw.GatewayManager()
    worker = make_worker()
    worker.status = gw.STATUS_ERROR
    worker.last_error = "凭据无效"

    done = asyncio.get_event_loop().create_future()
    done.set_result(None)             # 已结束的任务
    mgr._workers[1] = worker
    mgr._tasks[1] = done  # type: ignore[assignment]

    live = mgr.status(1)
    check("running=False", live["running"] is False, str(live))
    check("仍能读到最后的错误", live["last_error"] == "凭据无效", str(live))
    check("intents_detail 可读", "group_and_c2c" in live["intents_detail"], str(live))
    check("未登记的机器人返回 offline", mgr.status(99)["status"] == gw.STATUS_OFFLINE)


# ---------------------------------------------------------------- 6) 默认能力位
def case_default_intents() -> None:
    print("6) 默认能力位必须包含群消息（1<<25），否则 WS 只 online 不收消息")
    check("含 group_and_c2c", bool(gw.DEFAULT_INTENTS & (1 << 25)), bin(gw.DEFAULT_INTENTS))
    check("含 interaction", bool(gw.DEFAULT_INTENTS & (1 << 26)), bin(gw.DEFAULT_INTENTS))
    check(
        "描述列表含 group_and_c2c",
        "group_and_c2c" in gw.describe_intents(gw.DEFAULT_INTENTS),
        str(gw.describe_intents(gw.DEFAULT_INTENTS)),
    )


async def main() -> int:
    await case_auth_error_stops()
    await case_fatal_code_stops()
    await case_transient_retries()
    await case_op7_is_not_error()
    await case_manager_running_flag()
    case_default_intents()

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(run_db(main()))
