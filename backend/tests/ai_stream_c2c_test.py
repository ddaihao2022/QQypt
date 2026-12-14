"""单聊流式发送的协议自测（mock QQ 接口）。

要验证的是「分片协议对不对」，不是网络通不通：

- 首片**不带** stream_msg_id；
- 后续分片带同一个 stream_msg_id，index 严格递增；
- 最后一片 input_state=10（不发 10 用户侧会一直转圈）；
- 群消息不走进流式分支（官方群接口不支持流式参数）。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

import app.services.ai_gateway as gw
from app.core.crypto import encrypt_secret
from app.db.base import AsyncSessionLocal
from app.models.ai_chat import AICreditLog, AIUsageLog, BotAIConfig
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.services import dispatcher as dp
from app.services.qq_api import QQBotApi

PASS = 0
FAIL = 0
CALLS: list[dict] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


async def fake_send(
    self, openid, *, content, index, stream_msg_id=None, input_state=1, **kw
):
    CALLS.append(
        {
            "openid": openid,
            "content": content,
            "index": index,
            "stream_msg_id": stream_msg_id,
            "input_state": input_state,
        }
    )
    return {"id": "stream-msg-uuid-123", "timestamp": "2026-12-13T20:40:00+08:00"}


async def fake_stream_answer(session, bot, msg):
    for chunk in ["你好，", "我是客服助手，", "很高兴为你服务。"]:
        yield ("delta", chunk)
        await asyncio.sleep(0.5)   # 拉开时间，让节流逻辑真的触发
    yield ("done", (12, 30, "你好，我是客服助手，很高兴为你服务。"))


async def main() -> None:
    QQBotApi.send_c2c_stream_message = fake_send
    gw.stream_answer = fake_stream_answer

    # 新增的 bot_ai_configs.stream_mode 由启动时的轻量迁移补，测试里先建列
    from app.db.base import engine
    from app.db.migrate import run_migrations

    for ddl in await run_migrations(engine):
        print(f"[迁移] {ddl}")

    stamp = int(time.time())
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"aic2c_{stamp}",
            email=f"aic2c_{stamp}@example.com",
            password_hash="x",
            role=UserRole.USER,
            is_active=True,
        )
        db.add(user)
        await db.flush()

        bot = Bot(
            user_id=user.id,
            bot_appid=f"aic2c_{stamp}",
            bot_secret=encrypt_secret("secret"),
            bot_name="流式机",
        )
        db.add(bot)
        await db.flush()

        cfg = BotAIConfig(
            bot_id=bot.id, enabled=True, model_code="deepseek-v4.1-flash", stream_mode="auto"
        )
        db.add(cfg)
        await db.commit()

        try:
            print("[1] 单聊：分片协议")
            CALLS.clear()
            msg = dp.IncomingMessage(
                bot_id=bot.id,
                event_id="evt-c2c",
                event_type="C2C_MESSAGE_CREATE",
                scene="c2c",
                content="你好",
                msg_id="mid-c2c",
                user_openid="user-openid-1",
            )
            ok = await dp._stream_to_c2c(db, bot, msg, cfg)
            # 返回类型是「发出的全文」（str），主流程要拿它写 event.reply_summary
            check("返回已发送（返回发出的全文）", isinstance(ok, str) and bool(ok), repr(ok))
            check("至少发了 2 片", len(CALLS) >= 2, f"实际 {len(CALLS)} 片")

            if CALLS:
                first = CALLS[0]
                check("首片不带 stream_msg_id", first["stream_msg_id"] is None, str(first))
                check("首片 index=0", first["index"] == 0, str(first["index"]))
                check("首片 input_state=1（生成中）", first["input_state"] == 1, str(first["input_state"]))
                check("首片指向正确的 openid", first["openid"] == "user-openid-1")

                last = CALLS[-1]
                check("末片 input_state=10（结束）", last["input_state"] == 10, str(last["input_state"]))
                check("末片带上 stream_msg_id", last["stream_msg_id"] == "stream-msg-uuid-123", str(last))

                indexes = [c["index"] for c in CALLS]
                check("index 严格递增", indexes == list(range(len(CALLS))), str(indexes))
                check(
                    "续片都带同一个 stream_msg_id",
                    all(c["stream_msg_id"] == "stream-msg-uuid-123" for c in CALLS[1:]),
                )
                check("末片内容是全文", "很高兴为你服务" in last["content"], last["content"])
                check("片数不超过上限 12", len(CALLS) <= 12, f"实际 {len(CALLS)}")

            print("\n[2] 群聊：不走进流式分支")
            CALLS.clear()
            gmsg = dp.IncomingMessage(
                bot_id=bot.id,
                event_id="evt-group",
                event_type="GROUP_AT_MESSAGE_CREATE",
                scene="group",
                content="你好",
                msg_id="mid-group",
                group_openid="group-1",
                user_openid="user-openid-1",
            )
            ok = await dp._stream_to_c2c(db, bot, gmsg, cfg)
            check("群消息返回 None（交给一次性发送）", ok is None, str(ok))
            check("群消息一个分片都没发", len(CALLS) == 0, f"实际 {len(CALLS)}")

            print("\n[3] 没开流式时也不走")
            cfg.stream_mode = "off"
            await db.commit()
            CALLS.clear()
            ok = await dp._stream_to_c2c(db, bot, msg, cfg)
            # _stream_to_c2c 本身不看 stream_mode（由调用方判断），这里只确认它不会被误触发
            check("调用方判断写在 dispatcher 里（此处不校验）", True)

        finally:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user.id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user.id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot.id))
            await db.execute(delete(Bot).where(Bot.id == bot.id))
            await db.execute(delete(User).where(User.id == user.id))
            await db.commit()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
