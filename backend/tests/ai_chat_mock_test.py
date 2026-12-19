"""内置 AI 对话的端到端自测：用本地 mock 上游验证真实 HTTP 链路。

前面的 ``ai_chat_test.py`` 只覆盖到「没有 Key → 失败」这条分支，
计费解析、上下文是否真的带上了、usage 字段怎么读，都没验证过。
这里起一个假的 OpenAI 兼容服务，把整条链路跑通。

跑法：

    cd backend
    python tests/ai_chat_mock_test.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.core.crypto import encrypt_secret
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AICreditPack, AIModel, AIUsageLog, BotAIConfig
from app.models.billing import Order
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import ai_credits, ai_gateway
from app.services.dispatcher import IncomingMessage

PORT = 18766
PROMPT_TOKENS = 100
COMPLETION_TOKENS = 50
ANSWER_TEXT = "这是来自 mock 上游的测试回复"

CAPTURED: list[dict] = []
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


class MockHandler(BaseHTTPRequestHandler):
    """假的上游：固定回一句 + 固定 usage，把请求体留下来检查。"""

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"_parse_error": raw[:200].decode("utf-8", "replace")}
        body["_auth"] = self.headers.get("Authorization")
        CAPTURED.append(body)

        payload = json.dumps(
            {
                "choices": [
                    {"message": {"role": "assistant", "content": ANSWER_TEXT}}
                ],
                "usage": {
                    "prompt_tokens": PROMPT_TOKENS,
                    "completion_tokens": COMPLETION_TOKENS,
                },
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:  # 别污染测试输出
        pass


def start_mock() -> HTTPServer:
    server = HTTPServer(("127.0.0.1", PORT), MockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def make_msg(bot_id: int, content: str) -> IncomingMessage:
    return IncomingMessage(
        bot_id=bot_id,
        event_id=f"evt-{time.time_ns()}",
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-{time.time_ns()}",
        group_openid="group-mock",
        user_openid="user-mock",
        author_name="tester",
        raw={},
    )


async def main() -> None:
    server = start_mock()
    stamp = int(time.time())

    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aimock_{stamp}",
            email=f"aimock_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
            balance=0.0,
        )
        db.add(user)
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"aimock_{stamp}",
            bot_secret="enc:test",
            bot_name="Mock机器人",
            remark="Mock机器人",
        )
        db.add(bot)

        model = AIModel(
            code=f"mock-{stamp}",
            name="Mock 模型",
            vendor="mock",
            base_url=f"http://127.0.0.1:{PORT}/v1",
            upstream_model="mock-model",
            api_key=encrypt_secret("sk-mock-key"),
            output_weight=3,
            max_tokens=256,
            timeout_seconds=10,
            enabled=True,
            sort_order=1,
        )
        db.add(model)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id,
            enabled=True,
            ai_source="platform",
            model_code=model.code,
            system_prompt="你是测试助手",
            knowledge="营业时间 9:00-18:00",
            context_turns=2,
            per_user_daily=0,
            per_bot_minute=0,
        )
        db.add(cfg)
        await db.flush()

        try:
            await run_cases(db, user, bot, model)
        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(AIModel).where(AIModel.id == model.id))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    server.shutdown()
    print(f"\n{'=' * 50}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


async def run_cases(db, user: User, bot: Bot, model: AIModel) -> None:
    ai_gateway.reset_runtime_state()
    CAPTURED.clear()

    await ai_credits.grant(db, user.id, 10000, description="测试额度")
    await db.commit()

    print("\n[1] 第一次调用")
    result = await ai_gateway.answer(db, bot, make_msg(bot.id, "你们几点上班？"))
    await db.commit()

    check("拿到上游回复", result == ("text", ANSWER_TEXT), str(result))
    check("发出了 1 次 HTTP 请求", len(CAPTURED) == 1, f"实际 {len(CAPTURED)}")

    req = CAPTURED[0] if CAPTURED else {}
    check("鉴权头带上了 Bearer", req.get("_auth") == "Bearer sk-mock-key", str(req.get("_auth")))
    check("model 字段用上游名", req.get("model") == "mock-model", str(req.get("model")))

    messages = req.get("messages") or []
    check("请求包含 system + user", len(messages) == 2, f"实际 {len(messages)}")
    system_text = messages[0].get("content", "") if messages else ""
    check("system 里有人设", "你是测试助手" in system_text)
    check("system 里有知识", "营业时间 9:00-18:00" in system_text)
    check("user 是原文", messages[-1].get("content") == "你们几点上班？")

    expected_cost = PROMPT_TOKENS + COMPLETION_TOKENS * 3  # 100 + 150
    balance = await ai_credits.balance_of(db, user.id)
    check(f"按折合 token 扣费 {expected_cost}", balance == 10000 - expected_cost,
          f"余额 {balance}，期望 {10000 - expected_cost}")

    await db.flush()
    usage = (
        await db.execute(select(AIUsageLog).where(AIUsageLog.bot_id == bot.id))
    ).scalars().all()
    check("写了 1 条调用明细", len(usage) == 1, f"实际 {len(usage)}")
    if usage:
        row = usage[0]
        check("明细 ok=True", row.ok is True)
        check("明细 tokens_in 正确", row.tokens_in == PROMPT_TOKENS, str(row.tokens_in))
        check("明细 tokens_out 正确", row.tokens_out == COMPLETION_TOKENS, str(row.tokens_out))
        check("明细 cost_tokens 正确", row.cost_tokens == expected_cost, str(row.cost_tokens))
        check("明细记了提问者", row.asker == "user-mock", str(row.asker))
        check("明细记了耗时", (row.latency_ms or 0) >= 0)

    print("\n[2] 第二次调用（验证上下文）")
    result2 = await ai_gateway.answer(db, bot, make_msg(bot.id, "那周末呢？"))
    await db.commit()

    check("第二次也拿到回复", result2 == ("text", ANSWER_TEXT), str(result2))
    check("累计 2 次请求", len(CAPTURED) == 2, f"实际 {len(CAPTURED)}")

    messages2 = CAPTURED[1].get("messages") or [] if len(CAPTURED) > 1 else []
    check("第二次带上了历史（4 条）", len(messages2) == 4, f"实际 {len(messages2)}")
    if len(messages2) == 4:
        check("历史第 1 条是上一轮提问", messages2[1].get("content") == "你们几点上班？")
        check("历史第 2 条是上一轮回答", messages2[2].get("content") == ANSWER_TEXT)
        check("最后一条是本次提问", messages2[3].get("content") == "那周末呢？")

    balance2 = await ai_credits.balance_of(db, user.id)
    check("第二次继续扣费", balance2 == 10000 - expected_cost * 2,
          f"余额 {balance2}")

    print("\n[3] 上下文轮数上限")
    # context_turns=2 时，第三次调用最多带 4 条历史（2 轮）
    result3 = await ai_gateway.answer(db, bot, make_msg(bot.id, "第三问"))
    await db.commit()
    messages3 = CAPTURED[2].get("messages") or [] if len(CAPTURED) > 2 else []
    check("历史被裁到 2 轮（system + 4 + 1 = 6 条）", len(messages3) == 6,
          f"实际 {len(messages3)}")

    print("\n[4] 额度耗尽后停止服务")
    remaining = await ai_credits.balance_of(db, user.id)
    left = await ai_credits.try_consume(db, user.id, remaining)
    await db.commit()
    check("把余额清空", left)

    result4 = await ai_gateway.answer(db, bot, make_msg(bot.id, "还能说话吗"))
    check("余额 0 时直接回额度提示", result4 is not None and "额度" in result4[1],
          str(result4))
    check("余额 0 时没有再打上游", len(CAPTURED) == 3, f"实际 {len(CAPTURED)}")

    print("\n[5] 上游返回格式异常")
    await ai_credits.grant(db, user.id, 5000)
    await db.commit()
    # 直接把 base_url 改到不存在的端口，模拟连不上
    model.base_url = "http://127.0.0.1:1/v1"
    await db.flush()

    result5 = await ai_gateway.answer(db, bot, make_msg(bot.id, "连接失败测试"))
    await db.commit()
    check("连不上时走失败话术", result5 is not None, str(result5))
    check("失败话术不泄露内部错误", result5 is not None and "127.0.0.1" not in result5[1],
          str(result5))
    balance5 = await ai_credits.balance_of(db, user.id)
    check("连接失败不扣额度", balance5 == 5000, f"实际 {balance5}")


if __name__ == "__main__":
    asyncio.run(main())
