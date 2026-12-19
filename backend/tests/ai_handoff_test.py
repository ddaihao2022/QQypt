"""AI 人工接管通知自测（飞书机器人 + 邮件）。

覆盖：
1. 默认/自定义转人工关键词、AI 标记 [[NEED_HUMAN]] 提取、提示词规则；
2. 飞书 webhook 白名单校验、签名校验、业务错误/HTTP 失败；邮件通知；
3. 配置 API 加密保存/不回显密钥、启用必须有渠道、测试通知接口；
4. 正式回答：显式关键词不调模型直接接管；AI 标记/转人工建议只发接管话术，不发 AI 草稿；
   通知内容含用户原问题、AI 草稿、原因与会话直达链接；普通回答不误通知；
5. 流式正式回答开启人工接管时缓冲输出，接管不泄漏标记/草稿；普通回答仍正常 delta+done；
6. preview/stream_preview 显示 handoff_required 但不真正发通知；
7. 同一会话重复触发有冷却，不重复通知。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.v1.endpoints import handoff as handoff_api
from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret, is_encrypted
from app.db.base import AsyncSessionLocal, Base, engine
from app.db.migrate import run_migrations
from app.models.ai_chat import (
    AICreditAccount,
    AICreditLog,
    AIHandoffConfig,
    AIUsageLog,
    BotAIConfig,
    TokenDanceAuthorization,
)
from app.models.bot import Bot
from app.models.user import User, UserRole
from app.schemas.ai_chat import AIHandoffUpdateIn
from app.services import ai_credits, ai_gateway, ai_handoff, mailer
from app.services.dispatcher import IncomingMessage

PASS = 0
FAIL = 0
HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/handoff-token-abcd"


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}" + (f"  → {detail}" if detail else ""))


def msg(bot_id: int, openid: str, content: str, event_id: str | None = None) -> IncomingMessage:
    eid = event_id or f"evt-handoff-{time.time_ns()}"
    return IncomingMessage(
        bot_id=bot_id,
        event_id=eid,
        event_type="GROUP_AT_MESSAGE_CREATE",
        scene="group",
        content=content,
        msg_id=f"mid-{eid}",
        group_openid="group-handoff",
        user_openid=openid,
        author_name="测试用户",
        raw={},
    )


async def latest_log(db, bot_id: int) -> AIUsageLog:
    return (
        await db.execute(
            select(AIUsageLog).where(AIUsageLog.bot_id == bot_id).order_by(AIUsageLog.id.desc()).limit(1)
        )
    ).scalar_one()


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    for ddl in await run_migrations(engine):
        if "ai_handoff" in ddl:
            print(f"[迁移] {ddl}")

    real_gw_complete = ai_gateway._complete
    real_gw_stream = ai_gateway.stream_complete
    real_schedule = ai_handoff.schedule_notification
    real_td_client = ai_handoff.get_http_client
    real_mail = mailer.send_mail
    real_bg = ai_handoff._deliver_background
    real_public = settings.PUBLIC_BASE_URL
    real_front = settings.FRONTEND_BASE_URL
    settings.PUBLIC_BASE_URL = "https://qbot.example.test"
    settings.FRONTEND_BASE_URL = ""

    captured_payloads: list[dict] = []
    ai_handoff.schedule_notification = lambda payload: captured_payloads.append(payload)

    print("\n[1] 关键词、AI 标记、提示词规则、webhook/邮箱规范化")
    cfg_dummy = AIHandoffConfig(bot_id=0, enabled=True, keywords="", ai_detect_enabled=True)
    check("默认关键词包含转人工/退款/投诉", ai_handoff.match_keyword(cfg_dummy, "你好，帮我转人工") == "转人工" and ai_handoff.match_keyword(cfg_dummy, "我要退款") == "退款" and ai_handoff.match_keyword(cfg_dummy, "怎么投诉") == "投诉")
    check("普通问题不命中默认关键词", ai_handoff.match_keyword(cfg_dummy, "套餐多少钱") is None)
    cfg_dummy.enabled = False
    check("关闭人工接管后即使命中关键词也不触发", ai_handoff.match_keyword(cfg_dummy, "转人工") is None)
    cfg_dummy.enabled = True
    cfg_dummy.keywords = "人工，老板；custom"
    check("自定义关键词覆盖默认列表并按中英文分隔", ai_handoff.match_keyword(cfg_dummy, "找老板") == "老板" and ai_handoff.match_keyword(cfg_dummy, "CUSTOM 处理") == "custom" and ai_handoff.match_keyword(cfg_dummy, "我要退款") is None)
    prompt = ai_handoff.prompt_instruction(cfg_dummy)
    check("开启 AI 判断时系统提示带 NEED_HUMAN 标记规则", "[[NEED_HUMAN]]" in prompt and "人工" in prompt)
    cfg_dummy.ai_detect_enabled = False
    check("关闭 AI 判断时不再向提示词加标记规则", ai_handoff.prompt_instruction(cfg_dummy) == "")
    cfg_dummy.ai_detect_enabled = True
    cleaned, marked = ai_handoff.extract_marker("这个问题需要人工确认。\n[[NEED_HUMAN]]")
    check("提取标记并清理正文尾随空白", marked is True and cleaned == "这个问题需要人工确认。" and "NEED_HUMAN" not in cleaned, repr(cleaned))
    check("大小写/单层方括号标记也兼容", ai_handoff.extract_marker("转人工 [need_human]") == ("转人工", True))
    check("AI 建议联系人工的兜底短语可识别", ai_handoff.suggests_human("抱歉，建议您联系人工客服处理。") is True and ai_handoff.suggests_human("营业时间 9:00-18:00。") is False)
    check("webhook 白名单只允许飞书/Lark 官方 HTTPS 域名", ai_handoff.normalize_webhook(HOOK) == HOOK and ai_handoff.normalize_webhook("https://open.larksuite.com/open-apis/bot/v2/hook/x") == "https://open.larksuite.com/open-apis/bot/v2/hook/x")
    bad_hook = None
    try:
        ai_handoff.normalize_webhook("http://127.0.0.1:8080/hook")
    except ValueError as exc:
        bad_hook = exc
    check("拒绝非飞书域名/HTTP/非 hook 路径的 webhook", bad_hook is not None)
    check("邮箱按中英文逗号/分号解析去重", ai_handoff.parse_emails("owner@example.com；ops@example.com, owner@example.com") == ["owner@example.com", "ops@example.com"])
    bad_mail = None
    try:
        ai_handoff.parse_emails("owner@example.com, not-an-email")
    except ValueError as exc:
        bad_mail = exc
    check("非法邮箱格式报错", bad_mail is not None)

    stamp = time.time_ns()
    tag = str(stamp)[-8:]
    async with AsyncSessionLocal() as db:
        user = User(username=f"handoff_{tag}", email=f"handoff_{tag}@example.com", password_hash="x", role=UserRole.USER, is_active=True)
        db.add(user)
        await db.flush()
        user_id = user.id
        bot = Bot(user_id=user.id, bot_appid=f"handoff_{tag}", bot_secret="enc:test", bot_name="人工接管测试机")
        db.add(bot)
        await db.flush()
        bot_id = bot.id
        cfg = BotAIConfig(
            bot_id=bot.id, enabled=True, model_code="deepseek-v4.1-flash",
            system_prompt="你是客服助手", context_turns=0, per_bot_minute=0, per_user_daily=0,
        )
        db.add(cfg)
        db.add(
            TokenDanceAuthorization(
                user_id=user.id,
                api_key_encrypted=encrypt_secret("td_handoff_test_key"),
                key_masked="td_h********_key",
                status="connected",
                app_url=settings.TOKENDANCE_APP_URL,
            )
        )
        await db.commit()
        await db.refresh(cfg)

        try:
            print("\n[2] 配置接口：校验、AES-GCM 保存、不回显密钥、测试通知")
            st0 = await handoff_api.get_handoff_config(bot.id, user=user, db=db)
            check("默认未启用、无渠道、带默认话术/关键词/邮箱配置状态", st0["enabled"] is False and st0["feishu_configured"] is False and st0["reply_text"] == ai_handoff.DEFAULT_REPLY_TEXT and "转人工" in st0["default_keywords"])
            no_channel = None
            try:
                await handoff_api.save_handoff_config(bot.id, AIHandoffUpdateIn(enabled=True), user=user, db=db)
            except HTTPException as exc:
                no_channel = exc
            check("启用但没有渠道返回 400", no_channel is not None and no_channel.status_code == 400 and "至少配置" in str(no_channel.detail))
            bad_host = None
            try:
                await handoff_api.save_handoff_config(bot.id, AIHandoffUpdateIn(enabled=False, feishu_webhook="https://evil.example.com/hook"), user=user, db=db)
            except HTTPException as exc:
                bad_host = exc
            check("保存非飞书 webhook 被拒绝", bad_host is not None and bad_host.status_code == 400)
            bad_email = None
            try:
                await handoff_api.save_handoff_config(bot.id, AIHandoffUpdateIn(enabled=False, emails="ok@example.com,bad"), user=user, db=db)
            except HTTPException as exc:
                bad_email = exc
            check("保存非法邮箱被拒绝", bad_email is not None and bad_email.status_code == 400)

            saved = await handoff_api.save_handoff_config(
                bot.id,
                AIHandoffUpdateIn(
                    enabled=True,
                    feishu_webhook=HOOK,
                    feishu_secret="test-sign-secret",
                    emails="owner@example.com；ops@example.com",
                    keywords="人工, 退款",
                    ai_detect_enabled=True,
                    reply_text="已通知人工同事，请稍等。",
                ),
                user=user, db=db,
            )
            row = await ai_handoff.load_config(db, bot.id)
            check("保存成功并返回脱敏 hint，不回显 webhook token/签名密钥", saved["enabled"] is True and saved["feishu_configured"] is True and "handoff-token-abcd" not in json.dumps(saved, ensure_ascii=False) and saved["feishu_webhook_hint"].endswith("abcd") and "test-sign-secret" not in json.dumps(saved, ensure_ascii=False), str(saved))
            check("数据库中 webhook 与签名密钥均为 AES-GCM 密文", row is not None and is_encrypted(row.feishu_webhook_encrypted) and HOOK not in row.feishu_webhook_encrypted and decrypt_secret(row.feishu_webhook_encrypted) == HOOK and is_encrypted(row.feishu_secret_encrypted) and decrypt_secret(row.feishu_secret_encrypted) == "test-sign-secret")
            check("邮箱规范化、自定义关键词与接管话术已保存", row.emails == "owner@example.com, ops@example.com" and row.keywords == "人工, 退款" and row.reply_text == "已通知人工同事，请稍等。" and row.ai_detect_enabled is True)

            # 不传 webhook/secret 时保留已存密钥
            kept = await handoff_api.save_handoff_config(bot.id, AIHandoffUpdateIn(enabled=True, emails="owner@example.com", keywords="人工, 退款", reply_text="已通知人工同事，请稍等。"), user=user, db=db)
            check("更新其他字段不覆盖已保存的 webhook/密钥", kept["feishu_configured"] is True and kept["feishu_secret_configured"] is True)
            # 恢复双邮箱供后面测试
            await handoff_api.save_handoff_config(bot.id, AIHandoffUpdateIn(enabled=True, emails="owner@example.com, ops@example.com", keywords="人工, 退款", reply_text="已通知人工同事，请稍等。"), user=user, db=db)

            test_calls: list[dict] = []
            async def fake_deliver(payload: dict):
                test_calls.append(payload)
                return [{"channel": "feishu", "ok": True, "message": "ok"}, {"channel": "email", "ok": True, "message": "ok"}]
            real_td_deliver = ai_handoff.deliver_notification
            ai_handoff.deliver_notification = fake_deliver
            test_res = await handoff_api.test_handoff_notification(bot.id, user=user, db=db)
            check("测试通知接口返回各渠道成功并构造测试文案", test_res["ok"] is True and len(test_res["results"]) == 2 and test_calls and "QBot 人工接管测试通知" in test_calls[0]["text"] and "人工接管测试机" in test_calls[0]["text"])
            async def fake_deliver_fail(payload: dict):
                return [{"channel": "feishu", "ok": False, "message": "飞书返回 HTTP 500"}]
            ai_handoff.deliver_notification = fake_deliver_fail
            test_fail = await handoff_api.test_handoff_notification(bot.id, user=user, db=db)
            check("测试通知某渠道失败时 ok=False 并返回明细", test_fail["ok"] is False and "HTTP 500" in test_fail["results"][0]["message"])
            ai_handoff.deliver_notification = real_td_deliver

            print("\n[3] 飞书签名/webhook 请求与邮件投递")
            feishu_requests: list[httpx.Request] = []
            feishu_mode = {"fail": False}
            def feishu_handler(request: httpx.Request) -> httpx.Response:
                feishu_requests.append(request)
                if feishu_mode["fail"]:
                    return httpx.Response(200, json={"code": 19021, "msg": "sign match fail"})
                body = json.loads(request.content.decode("utf-8"))
                if "sign" in body:
                    import hmac, hashlib, base64
                    expected = ai_handoff.feishu_signature("test-sign-secret", body["timestamp"])
                    if not hmac.compare_digest(body["sign"], expected):
                        return httpx.Response(200, json={"code": 19021, "msg": "sign match fail"})
                return httpx.Response(200, json={"code": 0, "msg": "success"})
            mock_client = httpx.AsyncClient(transport=httpx.MockTransport(feishu_handler), timeout=None)
            ai_handoff.get_http_client = lambda: mock_client
            ok_feishu, msg_feishu = await ai_handoff.send_feishu(HOOK, "test-sign-secret", "飞书测试正文")
            req = feishu_requests[-1]
            body = json.loads(req.content.decode("utf-8"))
            check("飞书 webhook 请求结构/文本消息/签名正确", ok_feishu is True and str(req.url) == HOOK and body["msg_type"] == "text" and body["content"]["text"] == "飞书测试正文" and body["sign"] == ai_handoff.feishu_signature("test-sign-secret", body["timestamp"]))
            ok_no_sign, _ = await ai_handoff.send_feishu(HOOK, "", "无签名")
            check("无签名密钥时不发送 sign/timestamp", ok_no_sign is True and "sign" not in json.loads(feishu_requests[-1].content.decode("utf-8")))
            feishu_mode["fail"] = True
            ok_biz_fail, reason_biz = await ai_handoff.send_feishu(HOOK, "test-sign-secret", "签名不对")
            check("飞书业务错误码返回失败及原因", ok_biz_fail is False and "19021" in reason_biz or "sign match fail" in reason_biz, reason_biz)
            feishu_mode["fail"] = False
            bad_res, bad_reason = await ai_handoff.send_feishu("https://evil.example/hook", "", "x")
            check("发送层再次拦截非飞书 webhook", bad_res is False and "open.feishu.cn" in bad_reason)

            mail_calls: list[dict] = []
            async def fake_send_mail(to: str, subject: str, body: str, html: str | None = None):
                mail_calls.append({"to": to, "subject": subject, "body": body})
                return True, "已发送"
            mailer.send_mail = fake_send_mail
            payload_demo = await ai_handoff.build_test_payload(bot, row)
            results = await ai_handoff.deliver_notification(payload_demo)
            check("同时配置两种渠道时分别发送飞书与邮件", len(results) == 2 and [r["channel"] for r in results] == ["feishu", "email"] and all(r["ok"] for r in results) and mail_calls and mail_calls[0]["to"] == "owner@example.com, ops@example.com" and "人工接管" in mail_calls[0]["subject"])
            await mock_client.aclose()
            ai_handoff.get_http_client = real_td_client

            print("\n[4] 正式回答：显式关键词直接接管、AI 标记/提示转人工、普通回答不受影响")
            reply_state = {"text": "这是正常的 AI 回答。"}
            complete_calls: list[dict] = []
            async def fake_complete(model, messages, cfg_arg):
                complete_calls.append({"model": model, "messages": messages})
                return True, reply_state["text"], 100, 20
            ai_gateway._complete = fake_complete
            ai_gateway.reset_runtime_state()
            ai_gateway.clear_answer_cache()
            captured_payloads.clear()

            # 4.1 显式关键词不调用模型
            before = len(complete_calls)
            r_kw = await ai_gateway.answer(db, bot, msg(bot.id, "u1", "我要转人工处理退款"))
            await db.flush()
            log_kw = await latest_log(db, bot.id)
            check("命中关键词不调用 AI 模型，直接回复接管话术", len(complete_calls) == before and r_kw is not None and r_kw[1] == "已通知人工同事，请稍等。", str(r_kw))
            check("关键词接管通知含原因/原问题/会话链接，草稿标记未调 AI", len(captured_payloads) == 1 and captured_payloads[0]["reason"] == "keyword" and captured_payloads[0]["keyword"] == "人工" and "我要转人工处理退款" in captured_payloads[0]["text"] and "未调用 AI" in captured_payloads[0]["text"] and f"/chat?bot_id={bot.id}&scene=group&target=group-handoff" in captured_payloads[0]["text"], str(captured_payloads[-1])[:260] if captured_payloads else "none")
            check("接管日志记 0 token/0 成本/ok=True，answer=接管话术", log_kw.ok is True and log_kw.tokens_in == 0 and log_kw.tokens_out == 0 and log_kw.cost_tokens == 0 and log_kw.answer == "已通知人工同事，请稍等。")

            # 4.2 AI 标记：发接管话术不发草稿，通知带草稿
            captured_payloads.clear()
            reply_state["text"] = "这个需要人工核对订单。\n[[NEED_HUMAN]]"
            r_mark = await ai_gateway.answer(db, bot, msg(bot.id, "u2", "我上周下的单怎么还没到"))
            await db.flush()
            log_mark = await latest_log(db, bot.id)
            check("AI 判断需人工时只发接管话术，不泄露 AI 草稿/标记", r_mark is not None and r_mark[1] == "已通知人工同事，请稍等。" and "人工核对" not in r_mark[1] and "NEED_HUMAN" not in r_mark[1], str(r_mark))
            check("通知原因为 ai_marker，带清理后的 AI 草稿与用户原问题/链接", len(captured_payloads) == 1 and captured_payloads[0]["reason"] == "ai_marker" and "这个需要人工核对订单。" in captured_payloads[0]["text"] and "NEED_HUMAN" not in captured_payloads[0]["text"] and "我上周下的单怎么还没到" in captured_payloads[0]["text"] and f"/chat?bot_id={bot.id}" in captured_payloads[0]["text"], str(captured_payloads[-1])[:220] if captured_payloads else "none")
            check("AI 标记接管记录真实 usage 但成本 0、answer 是接管话术", log_mark.ok is True and log_mark.tokens_in == 100 and log_mark.tokens_out == 20 and log_mark.cost_tokens == 0 and log_mark.answer == "已通知人工同事，请稍等。")
            # 4.3 AI 提示转人工（无标记）
            captured_payloads.clear()
            reply_state["text"] = "抱歉，这个情况建议您联系人工客服处理。"
            r_hint = await ai_gateway.answer(db, bot, msg(bot.id, "u3", "我的账号登录不了"))
            await db.flush()
            check("AI 回答明显让用户联系人工时兜底转接管", r_hint is not None and r_hint[1] == "已通知人工同事，请稍等。" and len(captured_payloads) == 1 and captured_payloads[0]["reason"] == "ai_hint" and "建议您联系人工客服" in captured_payloads[0]["text"])
            # 4.4 普通回答不应误通知
            captured_payloads.clear()
            reply_state["text"] = "套餐有专业版和旗舰版，专业版每月 89 元。"
            r_ok = await ai_gateway.answer(db, bot, msg(bot.id, "u4", "套餐多少钱"))
            await db.flush()
            log_ok = await latest_log(db, bot.id)
            check("普通问题正常返回 AI 答案且不发通知", r_ok is not None and r_ok[1] == reply_state["text"] and captured_payloads == [] and log_ok.answer == reply_state["text"] and log_ok.ok is True)
            check("开启人工接管时系统提示确实带上判断规则（仅作用于提示词）", any("[[NEED_HUMAN]]" in m["messages"][0]["content"] for m in complete_calls))

            print("\n[5] 流式正式回答：显式关键词 / AI 标记 / 正常流式")
            async def fake_stream(model, messages, cfg_arg):
                yield ("delta", reply_state["text"])
                yield ("done", (100, 20, reply_state["text"]))
            ai_gateway.stream_complete = fake_stream
            captured_payloads.clear()
            before = len(complete_calls)
            ev_kw = [e async for e in ai_gateway.stream_answer(db, bot, msg(bot.id, "u5", "转人工"))]
            await db.flush()
            log_skw = await latest_log(db, bot.id)
            check("流式显式关键词直接 fallback 接管话术，不调用上游", ev_kw == [("fallback", "已通知人工同事，请稍等。")] and len(captured_payloads) == 1 and captured_payloads[0]["reason"] == "keyword" and log_skw.streamed is True and log_skw.tokens_in == 0, str(ev_kw))
            captured_payloads.clear()
            reply_state["text"] = "这部分需要人工处理。\n[[NEED_HUMAN]]"
            ev_mark = [e async for e in ai_gateway.stream_answer(db, bot, msg(bot.id, "u6", "订单有问题需要确认"))]
            await db.flush()
            log_smark = await latest_log(db, bot.id)
            check("流式 AI 标记接管：不发送含标记/草稿的 delta，只 fallback 接管话术", all(k != "delta" or ("NEED_HUMAN" not in str(d) and "人工处理" not in str(d)) for k, d in ev_mark) and ev_mark[-1] == ("fallback", "已通知人工同事，请稍等。") and len(captured_payloads) == 1 and captured_payloads[0]["reason"] == "ai_marker" and "这部分需要人工处理。" in captured_payloads[0]["text"], str(ev_mark))
            check("流式 AI 标记接管日志记 usage/0 成本", log_smark.streamed is True and log_smark.tokens_in == 100 and log_smark.cost_tokens == 0 and log_smark.answer == "已通知人工同事，请稍等。")
            captured_payloads.clear()
            reply_state["text"] = "你好，这是普通流式回答。"
            ev_ok = [e async for e in ai_gateway.stream_answer(db, bot, msg(bot.id, "u7", "你好"))]
            await db.flush()
            log_sok = await latest_log(db, bot.id)
            check("开启人工接管时普通流式回答仍完整返回（缓冲后一次 delta + done）", ev_ok == [("delta", reply_state["text"]), ("done", (100, 20, reply_state["text"]))] and captured_payloads == [] and log_sok.ok is True and log_sok.tokens_in == 100, str(ev_ok))

            print("\n[6] 试跑 preview / stream_preview 显示接管判定但不真的发通知")
            captured_payloads.clear()
            reply_state["text"] = "需要人工看一下。\n[[NEED_HUMAN]]"
            prev = await ai_gateway.preview(db, bot, "订单异常需要核对")
            check("preview 返回 handoff_required/draft/接管话术，草稿不含标记", prev.get("handoff_required") is True and prev.get("handoff_reason") == "ai_marker" and prev.get("handoff_draft") == "需要人工看一下。" and prev.get("answer") == "已通知人工同事，请稍等。" and captured_payloads == [], str({k: prev.get(k) for k in ("handoff_required", "handoff_reason", "handoff_draft", "answer")}))
            prev_kw = await ai_gateway.preview(db, bot, "我要转人工")
            check("preview 关键词接管不调模型、0 token、不发通知", prev_kw.get("handoff_required") is True and prev_kw.get("handoff_reason") == "keyword" and prev_kw.get("tokens_in") == 0 and prev_kw.get("answer") == "已通知人工同事，请稍等。" and captured_payloads == [], str(prev_kw))
            stream_prev_events = [e async for e in ai_gateway.stream_preview(db, bot, "订单异常需要核对")]
            meta_prev = next((d for k, d in stream_prev_events if k == "meta"), {})
            deltas_prev = [d for k, d in stream_prev_events if k == "delta"]
            check("stream_preview 不泄漏标记，meta 带 handoff_required/draft", meta_prev.get("handoff_required") is True and meta_prev.get("handoff_draft") == "需要人工看一下。" and deltas_prev == ["已通知人工同事，请稍等。"] and captured_payloads == [], str(stream_prev_events)[:220])

            print("\n[7] 通知冷却：同一会话短时间内不重复通知")
            ai_handoff._LAST_NOTIFIED.clear()
            bg_calls: list[dict] = []
            real_bg = ai_handoff._deliver_background
            async def fake_bg(payload: dict):
                bg_calls.append(payload)
            ai_handoff._deliver_background = fake_bg
            ai_handoff.schedule_notification = real_schedule
            demo_payload = await ai_handoff.build_test_payload(bot, row)
            demo_payload["dedupe_key"] = "cooldown:test"
            ai_handoff.schedule_notification(demo_payload)
            ai_handoff.schedule_notification(demo_payload)
            await asyncio.sleep(0.05)
            check("同一会话冷却期内只调度一次通知任务", len(bg_calls) == 1, str(len(bg_calls)))
            ai_handoff._deliver_background = real_bg
            ai_handoff.schedule_notification = real_schedule

            print("\n[8] 断开渠道与清除密钥")
            cleared = await handoff_api.save_handoff_config(
                bot.id,
                AIHandoffUpdateIn(enabled=False, clear_feishu_webhook=True, clear_feishu_secret=True, emails=""),
                user=user, db=db,
            )
            check("清除 webhook/密钥/邮箱并关闭人工接管成功", cleared["enabled"] is False and cleared["feishu_configured"] is False and cleared["feishu_secret_configured"] is False and cleared["emails"] == "")
            row2 = await ai_handoff.load_config(db, bot_id)
            check("数据库中密文字段已清除", row2.feishu_webhook_encrypted == "" and row2.feishu_secret_encrypted == "")
        finally:
            settings.PUBLIC_BASE_URL = real_public
            settings.FRONTEND_BASE_URL = real_front
            ai_gateway._complete = real_gw_complete
            ai_gateway.stream_complete = real_gw_stream
            ai_handoff.schedule_notification = real_schedule
            ai_handoff.get_http_client = real_td_client
            mailer.send_mail = real_mail
            ai_handoff._deliver_background = real_bg
            try:
                await db.rollback()
            except Exception:
                pass
            await db.execute(delete(AIUsageLog).where(AIUsageLog.user_id == user_id))
            await db.execute(delete(AICreditLog).where(AICreditLog.user_id == user_id))
            await db.execute(delete(AICreditAccount).where(AICreditAccount.user_id == user_id))
            await db.execute(delete(AIHandoffConfig).where(AIHandoffConfig.bot_id == bot_id))
            await db.execute(delete(TokenDanceAuthorization).where(TokenDanceAuthorization.user_id == user_id))
            await db.execute(delete(BotAIConfig).where(BotAIConfig.bot_id == bot_id))
            await db.execute(delete(Bot).where(Bot.id == bot_id))
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
            ai_gateway.reset_runtime_state()
            ai_handoff._LAST_NOTIFIED.clear()
            print("\n（测试数据已清理）")

    print(f"\n{'=' * 46}")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
