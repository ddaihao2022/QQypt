"""插件自测 —— 不依赖平台，也不依赖真 key。

跑法：
    cd backend/plugins/yifayun-ai-chat
    python self_test.py

覆盖：
1. 所有命令的文案与边界（空参数、未知命令、太长截断）
2. 本地起一个假 OpenAI 服务，真跑 HTTP 往返（含 401/404/429/500/坏 JSON/超时）
3. 主渠道失败 → 备用渠道自动接管
4. 多轮上下文真的被带上、/新对话 真的清空
5. 限流、冷却、会话回收、推广尾巴的 smart/always/off 三种行为
6. 文本清洗（Markdown → QQ 纯文本）与各类配置归一化

为什么不用 mock：`_post_json` 走的是真 socket，路径拼接、Authorization 头、
HTTPError 分支、超时异常都能顺带验一遍 —— 这些恰好是最容易写错的地方。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "sdk", "python"))

import main as plugin  # noqa: E402
import site_kb as kb  # noqa: E402
from ypt_plugin import Config  # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []
REQUESTS: list[dict] = []


def check(name: str, cond, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} {detail}")
        print(f"  FAIL {name} {detail}")


# ---------------------------------------------------------------- 假 OpenAI 服务


class FakeAPI(BaseHTTPRequestHandler):
    """按路径前缀决定怎么应答，用来覆盖插件的每一条错误分支。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 别把访问日志刷到测试输出里
        pass

    def _send(self, code: int, body: str, ctype: str = "application/json") -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            payload = {}
        REQUESTS.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization") or "",
                "payload": payload,
                "at": time.time(),
            }
        )

        path = self.path.split("?")[0]
        segment = path.strip("/").split("/")[0]

        if segment == "ok":
            messages = payload.get("messages") or []
            last_user = ""
            for item in reversed(messages):
                if item.get("role") == "user":
                    last_user = str(item.get("content") or "")
                    break
            answer = f"收到：{last_user}（共 {len(messages)} 条消息）"
            self._send(
                200,
                json.dumps(
                    {
                        "id": "chatcmpl-fake",
                        "model": payload.get("model"),
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}}],
                    },
                    ensure_ascii=False,
                ),
            )
            return
        if segment == "401":
            self._send(401, json.dumps({"error": {"message": "invalid token"}}))
            return
        if segment == "404":
            self._send(404, json.dumps({"error": {"message": "model not found"}}))
            return
        if segment == "429":
            self._send(429, json.dumps({"error": {"message": "rate limited"}}))
            return
        if segment == "410":
            self._send(410, json.dumps({"error": {"message": "model has reached its end of life"}}))
            return
        if segment == "503":
            self._send(503, json.dumps({"error": {"message": "no available upstream"}}))
            return
        if segment == "500":
            self._send(500, "upstream exploded")
            return
        if segment == "slow":
            time.sleep(1.2)
            self._send(200, json.dumps({"choices": [{"message": {"content": "慢但是到了"}}]}))
            return
        if segment == "bad":
            self._send(200, "this is not json", "text/plain")
            return
        if segment == "retry":
            same = [r for r in REQUESTS if r["path"] == self.path]
            if len(same) == 1:
                self._send(429, json.dumps({"error": {"message": "first try limited"}}))
            else:
                self._send(
                    200,
                    json.dumps({"choices": [{"message": {"content": "第二次就通了"}}]}, ensure_ascii=False),
                )
            return
        self._send(404, json.dumps({"error": {"message": "not found"}}))


def start_fake_api() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAPI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server.server_address[1]


PORT = start_fake_api()
BASE_OK = f"http://127.0.0.1:{PORT}/ok"


# ---------------------------------------------------------------- 工具


def payload(content: str, config: dict | None = None, **event) -> dict:
    body = {
        "type": "message",
        "scene": "group",
        "event_type": "GROUP_AT_MESSAGE_CREATE",
        "content": content,
        "msg_id": "m1",
        "group_openid": "G1",
        "user_openid": None,
        "channel_id": None,
        "author": "小明",
    }
    body.update(event)
    return {
        "id": "req-1",
        "type": "message",
        "bot": {"appid": "1020", "name": "易发云助手", "id": 1},
        "config": config or {},
        "event": body,
    }


def reply_of(content: str, config: dict | None = None, **event) -> dict | None:
    return plugin.app.handle(payload(content, config, **event))


def body_of(reply: dict | None) -> str:
    if not reply:
        return ""
    return str(reply.get("content") or (reply.get("markdown") or {}).get("content") or "")


def reset() -> None:
    plugin._SESSIONS.clear()
    plugin._MODELS_CACHE.update({"at": 0.0, "groups": []})
    REQUESTS.clear()


CFG = {
    "api_base": BASE_OK,
    "api_key": "sk-test-1234567890",
    "model": "nvidia/nemotron-3-ultra-550b-a55b",
    "cooldown_seconds": 0,
    "promo_mode": "off",
}


def S(raw: dict) -> plugin.Settings:
    """测试里直接给普通 dict，省得每次手写 Config 包装。"""
    return plugin.Settings(Config(raw))


# ---------------------------------------------------------------- 用例


def test_commands() -> None:
    print("\n[1] 命令文案")
    reset()
    cases = [
        ("/帮助", "能干这些事"),
        ("/中转站", kb.BRAND),
        ("/价格", "倍率"),
        ("/接入", "base_url"),
        ("/注册", "注册入口"),
        ("/模型", "免费池"),
        ("/渠道", "主渠道"),
        ("/新对话", "重新开始"),
    ]
    for cmd, needle in cases:
        out = body_of(reply_of(cmd, CFG))
        check(f"{cmd} 命中「{needle}」", needle in out, out[:80])

    check("/帮助 里有 /渠道 入口", "/渠道" in body_of(reply_of("/帮助", CFG)))
    check("/接入 带 python 示例", "OpenAI(" in body_of(reply_of("/接入", CFG)))
    check("/接入 用配置的 base_url", BASE_OK + "/v1" in body_of(reply_of("/接入", CFG)))
    check("/价格 列出七个分组", body_of(reply_of("/价格", CFG)).count("×") >= 7)

    # 大写/中文别名
    check("/AI 大写也认", "用法" in body_of(reply_of("/AI", CFG)))
    check("/官网 走站点介绍", kb.HOME in body_of(reply_of("/官网", CFG)))
    check("/38yun 走站点介绍", kb.HOME in body_of(reply_of("/38yun", CFG)))
    check("/充值 走注册引导", "注册入口" in body_of(reply_of("/充值", CFG)))

    # /ai 空参数
    out = body_of(reply_of("/ai", CFG))
    check("/ai 空参数给用法", "用法" in out and "SQL" in out)

    # /菜单 是 markdown + 键盘
    menu = reply_of("/菜单", CFG)
    check("/菜单 返回 markdown", (menu or {}).get("kind") == "markdown")
    rows = ((menu or {}).get("keyboard") or {}).get("content", {}).get("rows") or []
    check("/菜单 有 4 个按钮", sum(len(r.get("buttons") or []) for r in rows) == 4)

    # 长度上限：不能把整段文案无限拉长
    for cmd in ("/中转站", "/价格", "/接入", "/模型", "/帮助"):
        length = len(body_of(reply_of(cmd, dict(CFG, max_reply_chars=300))))
        check(f"{cmd} 受 max_reply_chars 约束", length <= 1005, str(length))


def test_no_key() -> None:
    print("\n[2] 没配 Key")
    reset()
    out = body_of(reply_of("你好", {"cooldown_seconds": 0}))
    check("给的是引导不是报错", "没填 API Key" in out)
    check("引导里只有一步（只填 key）", "只差一步" in out)
    check("给出默认地址", kb.HOME in out)
    check("列出免 key 也能用的命令", "/渠道" in out)
    check("没发任何 HTTP 请求", len(REQUESTS) == 0)


def test_chat() -> None:
    print("\n[3] 真跑 HTTP 对话")
    reset()
    reply = reply_of("你好，你是谁", CFG)
    out = body_of(reply)
    check("回复带上了用户内容", "你好，你是谁" in out, out)
    check("用的是 text 类型", (reply or {}).get("kind") == "text")
    check("发出去一次请求", len(REQUESTS) == 1)

    req = REQUESTS[0]
    check("URL 拼对 /v1/chat/completions", req["path"] == "/ok/v1/chat/completions", req["path"])
    check("带上 Bearer 头", req["auth"] == "Bearer sk-test-1234567890", req["auth"])
    check("模型名传对", req["payload"].get("model") == "nvidia/nemotron-3-ultra-550b-a55b")
    check("非流式", req["payload"].get("stream") is False)
    # 这个插件不注入任何 system / 人设：请求里只有用户这句话，跟直接用 SDK 发的一样
    roles = [m["role"] for m in req["payload"]["messages"]]
    check("请求里没有任何 system 消息", "system" not in roles, str(roles))
    check("首次对话只有一条 user", roles == ["user"], str(roles))
    check(
        "请求体只有 model/messages/temperature/stream",
        set(req["payload"].keys()) == {"model", "messages", "temperature", "stream"},
        str(set(req["payload"].keys())),
    )
    # 就算配置里塞了旧字段（老版本遗留），也不会被拿去当 system
    reset()
    reply_of("hi", dict(CFG, persona="说话像老哥", system_prompt="你是客服"))
    roles = [m["role"] for m in REQUESTS[0]["payload"]["messages"]]
    check("旧配置里的 persona/system_prompt 被忽略", "system" not in roles, str(roles))

    # /ai 前缀
    reset()
    out = body_of(reply_of("/ai 帮我算 1+1", CFG))
    check("/ai 把参数当问题", "帮我算 1+1" in out)


def test_context() -> None:
    print("\n[4] 多轮上下文")
    reset()
    cfg = dict(CFG, max_turns=3)
    reply_of("第一句话", cfg)
    reply_of("第二句话", cfg)
    check("第二轮发了两次请求", len(REQUESTS) == 2)

    second = REQUESTS[1]["payload"]["messages"]
    roles = [m["role"] for m in second]
    check("第二轮消息里含历史", len(second) == 3, str(roles))  # u + a + u，没有 system
    check("历史里保留上一轮提问", any(m.get("content") == "第一句话" for m in second))
    check("历史里保留上一轮回答", any(m.get("role") == "assistant" for m in second[1:]))

    # max_turns=0 不记上下文
    reset()
    cfg0 = dict(CFG, max_turns=0)
    reply_of("甲", cfg0)
    reply_of("乙", cfg0)
    check("max_turns=0 时只剩当前这一句", len(REQUESTS[1]["payload"]["messages"]) == 1)

    # /新对话 清空
    reset()
    reply_of("记住我叫阿强", CFG)
    reply_of("/新对话", CFG)
    reply_of("我刚才说了什么", CFG)
    last = REQUESTS[-1]["payload"]["messages"]
    check("/新对话 之后历史被清空", len(last) == 1, str(len(last)))

    # 不同群不串上下文
    reset()
    reply_of("群 A 的话", CFG, group_openid="GA")
    reply_of("群 B 的话", CFG, group_openid="GB")
    check("换群只发当前这句", len(REQUESTS[1]["payload"]["messages"]) == 1)


def test_errors() -> None:
    print("\n[5] 错误分支（每种都要是人话）")
    saved_budget = plugin.RETRY_BUDGET
    plugin.RETRY_BUDGET = 0.0  # 测试里不重试，快

    cases = [
        ("401", "密钥被拒"),
        ("404", "找不到模型"),
        ("410", "已下线"),
        ("429", "限流"),
        ("503", "没有可用的上游"),
        ("500", "上游故障"),
        ("bad", "预期结构"),
    ]
    for segment, needle in cases:
        reset()
        cfg = dict(CFG, api_base=f"http://127.0.0.1:{PORT}/{segment}")
        out = body_of(reply_of("测试一下", cfg))
        check(f"{segment} → 「{needle}」", needle in out, out[:100])
        check(f"{segment} 不返回空内容", bool(out.strip()))

    # 连接被拒（端口没人听）
    reset()
    cfg = dict(CFG, api_base="http://127.0.0.1:1/dead")
    out = body_of(reply_of("测试一下", cfg))
    check("连不上 → 人话", "连不上" in out, out[:100])

    # 超时
    reset()
    plugin.HTTP_TIMEOUT = 0.4
    try:
        cfg = dict(CFG, api_base=f"http://127.0.0.1:{PORT}/slow")
        started = time.time()
        out = body_of(reply_of("测试一下", cfg))
        elapsed = time.time() - started
    finally:
        plugin.HTTP_TIMEOUT = 18.0
    check("超时 → 人话", "连不上" in out or "超时" in out, out[:100])
    check("超时没把管道拖死", elapsed < 6, f"{elapsed:.2f}s")

    plugin.RETRY_BUDGET = saved_budget

    # 重试：第一次 429，第二次 200
    reset()
    cfg = dict(CFG, api_base=f"http://127.0.0.1:{PORT}/retry")
    out = body_of(reply_of("再试一次", cfg))
    check("429 自动重试后成功", "第二次就通了" in out, out[:100])
    check("确实打了两次", len(REQUESTS) == 2, str(len(REQUESTS)))


def test_channels() -> None:
    print("\n[6] 主渠道 + 备用渠道")
    reset()
    cfg = dict(
        CFG,
        api_base=f"http://127.0.0.1:{PORT}/500",
        backup_base=BASE_OK,
        backup_key="sk-backup-999999",
        backup_model="gpt-5.5",
    )
    saved_budget = plugin.RETRY_BUDGET
    plugin.RETRY_BUDGET = 0.0
    out = body_of(reply_of("主挂了怎么办", cfg))
    plugin.RETRY_BUDGET = saved_budget

    check("主渠道 500 后备用接管", "收到" in out, out[:120])
    check("两次请求（主 + 备）", len(REQUESTS) == 2, str(len(REQUESTS)))
    check("备用用自带的 key", REQUESTS[1]["auth"] == "Bearer sk-backup-999999")
    check("备用用自己的模型", REQUESTS[1]["payload"]["model"] == "gpt-5.5")
    check("备用路径打的是备用站点", REQUESTS[1]["path"].startswith("/ok/"))

    # 只填 backup_base 不填 key → 视为没配
    s = S({"backup_base": "http://x", "api_key": "k"})
    check("备缺少 key 时不启用", s.backup is None and len(s.channels) == 1)

    # 两条都挂
    reset()
    plugin.RETRY_BUDGET = 0.0
    cfg2 = dict(
        CFG,
        api_base=f"http://127.0.0.1:{PORT}/500",
        backup_base=f"http://127.0.0.1:{PORT}/429",
        backup_key="sk-b",
    )
    out = body_of(reply_of("都挂了", cfg2))
    plugin.RETRY_BUDGET = saved_budget
    check("两条都挂也给人话", "上游故障" in out, out[:120])
    check("顺带提了备用也失败", "备用渠道也失败" in out)

    # /渠道 展示
    reset()
    out = body_of(reply_of("/渠道", CFG))
    check("/渠道 显示主渠道", "主渠道" in out)
    check("/渠道 显示备用未配置", "未配置" in out)
    check("/渠道 密钥打码", "sk-tes****7890" in out, out[:160])
    check("/渠道 不泄露完整 key", "sk-test-1234567890" not in out)
    check("/渠道 提示换站点要换模型", "模型" in out)


def test_promo() -> None:
    print("\n[7] 推广尾巴")
    hints = ("ai.38yun.cn", "倍率", "免费", "注册")

    reset()
    cfg = dict(CFG, promo_mode="off")
    reply_of("随便聊聊", cfg)
    reply_of("继续聊", cfg)
    check("off 模式不带尾巴", all(not any(h in body_of(r) for h in hints) for r in [reply_of("再聊", cfg)]))

    # 默认（配置里压根没写 promo_mode）就必须是不带
    reset()
    bare = {"api_base": BASE_OK, "api_key": "sk-test-1234567890", "cooldown_seconds": 0}
    out = body_of(reply_of("你好，随便聊聊", bare))
    check("不填 promo_mode 默认不带尾巴", "ai.38yun.cn/register" not in out, out[-120:])
    check("默认模式就是 off", plugin.Settings(Config(bare)).promo_mode == "off")

    reset()
    cfg = dict(CFG, promo_mode="always", site_url="https://ai.38yun.cn/register?aff=abc")
    out = body_of(reply_of("你好", cfg))
    check("always 模式每条都带", "aff=abc" in out, out[-120:])

    reset()
    cfg = dict(CFG, promo_mode="smart", promo_every=3, site_url="https://x.test/r")
    first = body_of(reply_of("第一轮问题", cfg))
    second = body_of(reply_of("第二轮问题", cfg))
    third = body_of(reply_of("第三轮问题", cfg))
    check("smart：首轮带尾巴", "x.test/r" in first)
    check("smart：第二轮不带", "x.test/r" not in second)
    check("smart：第三轮（每 3 轮）带", "x.test/r" in third)

    reset()
    cfg = dict(CFG, promo_mode="smart", promo_every=5, site_url="https://x.test/r")
    reply_of("第一轮", cfg)
    topic = body_of(reply_of("这个模型多少钱", cfg))
    check("smart：聊到模型/价格时也带", "x.test/r" in topic)

    reset()
    cfg = dict(CFG, promo_mode="乱写的值", promo_every=2, site_url="https://x.test/r")
    out = body_of(reply_of("首轮", cfg))
    check("promo_mode 填错时不带（默认保守）", "x.test/r" not in out, out[-80:])

    # 尾巴轮换：连续几轮不该总是同一条
    reset()
    cfg = dict(CFG, promo_mode="always")
    tails = [body_of(reply_of(f"问题{i}", cfg)).split("\n\n")[-1] for i in range(3)]
    check("尾巴会轮换", len(set(tails)) >= 2, str(len(set(tails))))


def test_limits() -> None:
    print("\n[8] 限流 / 冷却 / 会话回收")
    reset()
    cfg = dict(CFG, cooldown_seconds=30)
    first = reply_of("第一条", cfg)
    second = reply_of("第二条", cfg)
    check("冷却内第一条有回复", first is not None)
    check("冷却内第二条静默丢弃", second is None)

    reset()
    cfg = dict(CFG, cooldown_seconds=0)
    replies = []
    for i in range(plugin.RATE_LIMIT + 2):
        replies.append(reply_of(f"刷屏{i}", cfg))
    texts = [body_of(r) for r in replies]
    check("超过限流阈值会提示", any("发得太快" in t for t in texts), str(len(texts)))
    check("限流后仍有正常回复", any("收到：" in t for t in texts))

    # 会话上限淘汰
    reset()
    for i in range(plugin.MAX_SESSIONS + 20):
        plugin._session(f"k{i}")
    check(f"会话数不超过 {plugin.MAX_SESSIONS}", len(plugin._SESSIONS) <= plugin.MAX_SESSIONS)

    # TTL 回收
    reset()
    sess = plugin._session("old")
    sess.updated = time.time() - plugin.SESSION_TTL - 5
    plugin._session("new")
    check("闲置会话被回收", "old" not in plugin._SESSIONS)


def test_text_utils() -> None:
    print("\n[9] 文本与配置工具")
    md = "## 标题\n**加粗** 和 `代码`\n- 项目一\n- 项目二\n\n\n\n结尾"
    plain = plugin._plainify(md)
    check("去掉标题井号", "##" not in plain)
    check("去掉加粗星号", "**" not in plain)
    check("去掉行内反引号", "`" not in plain)
    check("列表变 ·", "· 项目一" in plain)
    check("多余空行压掉", "\n\n\n" not in plain)

    fenced = "看代码：\n```python\nprint(1)\n```\n好了"
    cleaned = plugin._plainify(fenced)
    check("代码围栏去掉但内容保留", "print(1)" in cleaned and "```" not in cleaned)

    check("截断加省略号", plugin._truncate("一二三四五六", 4).endswith("…"))
    check("不超长就原样", plugin._truncate("短", 10) == "短")
    check("上限 0 不截断", plugin._truncate("任意长度", 0) == "任意长度")

    check("base 去尾斜杠", plugin._norm_base("https://a.test/", "x") == "https://a.test")
    check("base 剥掉 /v1", plugin._norm_base("https://a.test/v1/", "x") == "https://a.test")
    check("base 空值走默认", plugin._norm_base("", "https://d.test") == "https://d.test")

    settings = S({"api_base": "https://api.openai.com/v1", "model": "gpt-4o-mini"})
    check("Settings 拼出正确 chat_url", settings.chat_url == "https://api.openai.com/v1/chat/completions")
    check("第三方站点被识别", settings.primary.is_first_party is False)
    check("第三方站点不误报模型提醒", settings.model_hint == "")

    sw = S({"api_base": "https://ai.38yun.cn"})
    check("官方站被识别", sw.primary.is_first_party is True)
    check("官方站不提醒换模型", sw.model_hint == "")

    wrong = S({"api_base": "https://api.openai.com", "model": plugin.DEFAULT_MODEL})
    check("换站点却用默认模型时给提醒", "模型名" in wrong.model_hint)

    check("key 打码保留头尾", sw.primary.masked_key() == "（未填）")
    masked = S({"api_key": "sk-abcdefghijklmn"}).primary.masked_key()
    check("长 key 打码", masked.startswith("sk-abc") and masked.endswith("klmn") and "****" in masked)
    short = S({"api_key": "sk-123"}).primary.masked_key()
    check("短 key 只露前缀", short == "sk-****")

    # 配置夹取
    clamped = S({"max_turns": 999, "max_reply_chars": 5, "promo_every": 0})
    check("max_turns 上限 20", clamped.max_turns == 20)
    check("max_reply 下限 200", clamped.max_reply == 200)
    check("promo_every 至少 1", clamped.promo_every == 1)

    # 返回结构兼容
    check("解析标准结构", plugin._extract_content('{"choices":[{"message":{"content":"hi"}}]}') == "hi")
    check(
        "解析分段 content",
        plugin._extract_content('{"choices":[{"message":{"content":[{"text":"a"},{"text":"b"}]}}]}') == "ab",
    )
    check("解析补全结构", plugin._extract_content('{"choices":[{"text":"plain"}]}') == "plain")
    check("坏 JSON 返回 None", plugin._extract_content("not json") is None)
    check("空 choices 返回 None", plugin._extract_content('{"choices":[]}') is None)


def test_dispatch_edges() -> None:
    print("\n[10] 分派边界")
    reset()
    check("空消息不回复", reply_of("   ", CFG) is None)

    out = body_of(reply_of("你们这个中转站怎么收费", CFG))
    check("站点关键词走客服文案", "/价格" in out or "倍率" in out, out[:80])
    check("客服文案没调模型", len(REQUESTS) == 0)

    reset()
    out = body_of(reply_of("帮我写个冒泡排序", CFG))
    check("普通问题走 AI", "收到" in out)
    check("普通问题确实调了模型", len(REQUESTS) == 1)

    # 测试事件
    reset()
    test_reply = plugin.app.handle(payload("", CFG, event_type="TEST"))
    text_out = body_of(test_reply)
    check("on_test 有自检输出", "自检" in text_out)
    check("on_test 显示主渠道", "主渠道" in text_out)
    check("on_test 显示备用状态", "备用渠道" in text_out)
    check("on_test 不发 HTTP", len(REQUESTS) == 0)

    # 单聊场景
    reset()
    out = body_of(reply_of("你好", CFG, scene="c2c", event_type="C2C_MESSAGE_CREATE", user_openid="U1", group_openid=None))
    check("单聊也能聊", "收到：" in out)

    # 检查会话 key 不把群和单聊混在一起
    reset()
    reply_of("群里说的", CFG, group_openid="G9")
    reply_of("私聊说的", CFG, scene="c2c", event_type="C2C_MESSAGE_CREATE", group_openid=None, user_openid="U9")
    check("群/单聊各自独立（各只发当前这句）", len(REQUESTS[1]["payload"]["messages"]) == 1)

    # 频道消息常带 <@!openid> 这种结构化 @，命令不能被它挡住
    reset()
    out = body_of(reply_of("<@!1234567890> /帮助", CFG, scene="channel", event_type="AT_MESSAGE_CREATE"))
    check("结构化 @ 被清掉后命令仍生效", "能干这些事" in out, out[:80])

    # 超长提问要截断，别把上下文和额度一次性撑爆
    reset()
    reply_of("这是一句特别长的提问" * 200, CFG)
    sent = REQUESTS[0]["payload"]["messages"][-1]["content"]
    check("超长提问截断到 800 字", len(sent) <= 800, str(len(sent)))


def test_site_live_models() -> None:
    print("\n[11] 模型清单：编号、选择、实时/内置两条来源")
    reset()
    cfg = dict(CFG, api_base=f"http://127.0.0.1:{PORT}/ok")  # /api/pricing 会 404
    out = body_of(reply_of("/模型", cfg))
    check("回退到内置清单", "内置清单" in out, out[:80])
    check("内置清单里有免费池", "免费池" in out)
    check("清单含默认模型名", plugin.DEFAULT_MODEL in out, out[:120])
    check("清单带编号", "\n1. " in out or out.startswith("1. "), out[:60])
    check("清单给价格页", kb.PRICING_PAGE in out)
    check("提示用 /用 切换", "/用 3" in out)

    # 缓存：第二次不再请求
    reset()
    reply_of("/模型", cfg)
    check("第二次 /模型 走缓存（无新请求）", len(REQUESTS) == 0, str(len(REQUESTS)))

    # 用编号选模型
    reset()
    sess_cfg = dict(CFG, api_base=f"http://127.0.0.1:{PORT}/ok")
    reply_of("/模型", sess_cfg)
    sess = plugin._SESSIONS[next(iter(plugin._SESSIONS))]
    check("清单被记进会话", len(sess.model_list) >= 5, str(len(sess.model_list)))

    out = body_of(reply_of("/用 2", sess_cfg))
    check("按编号选中", sess.model_override == sess.model_list[1], sess.model_override)
    check("回执里带上模型名", sess.model_list[1] in out, out[:80])

    # 选中之后真的用这个模型发请求（只清请求记录，会话要留着才有 /用 的效果）
    REQUESTS.clear()
    reply_of("随便聊聊", sess_cfg)
    check("请求用的是选中的模型", REQUESTS[0]["payload"]["model"] == sess.model_list[1],
          str(REQUESTS[0]["payload"].get("model")))

    # 直接写模型名
    reply_of("/用 kimi-k3", sess_cfg)
    check("可以直接写模型名", sess.model_override == "kimi-k3", sess.model_override)

    # 回到默认
    out = body_of(reply_of("/用 默认", sess_cfg))
    check("/用 默认 清掉覆盖", sess.model_override == "", sess.model_override)
    check("回执说明回到配置模型", plugin.DEFAULT_MODEL in out, out[:80])

    # 越界 / 空参数
    reply_of("/模型", sess_cfg)
    out = body_of(reply_of("/用 999", sess_cfg))
    check("编号越界给提示", "不在 1~" in out, out[:80])
    out = body_of(reply_of("/用", sess_cfg))
    check("/用 空参数给用法", "用法" in out, out[:60])

    # /渠道 显示临时模型
    reply_of("/用 1", sess_cfg)
    out = body_of(reply_of("/渠道", sess_cfg))
    check("/渠道 显示临时模型", "临时模型" in out, out[:120])


def test_budget() -> None:
    print("\n[12] 总时间预算（平台 25 秒会杀进程）")
    reset()
    saved_total, saved_http = plugin.TOTAL_BUDGET, plugin.HTTP_TIMEOUT
    plugin.TOTAL_BUDGET = 1.0   # 人为把预算压到 1 秒
    plugin.HTTP_TIMEOUT = 3.0
    try:
        cfg = dict(
            CFG,
            api_base=f"http://127.0.0.1:{PORT}/slow",   # 1.2s 才回，必然吃满预算
            backup_base=f"http://127.0.0.1:{PORT}/slow",
            backup_key="sk-backup-1",
        )
        started = time.time()
        out = body_of(reply_of("慢线路试试", cfg))
        elapsed = time.time() - started
    finally:
        plugin.TOTAL_BUDGET, plugin.HTTP_TIMEOUT = saved_total, saved_http

    check("总耗时被预算压住", elapsed < 2.5, f"{elapsed:.2f}s")
    check("超时给的是人话", "连不上" in out or "预算" in out, out[:100])
    check("预算不够时不再等备用渠道", "预算用完" in out, out[:120])
    check("恢复后常量正常", plugin.TOTAL_BUDGET == 22.0 and plugin.HTTP_TIMEOUT == 18.0)


def main() -> int:
    started = time.time()
    test_commands()
    test_no_key()
    test_chat()
    test_context()
    test_errors()
    test_channels()
    test_promo()
    test_limits()
    test_text_utils()
    test_dispatch_edges()
    test_site_live_models()
    test_budget()

    total = PASS + FAIL
    print("\n" + "=" * 56)
    if FAIL:
        print(f"失败 {FAIL} / {total} 项")
        for line in FAILURES:
            print(f"  - {line}")
    else:
        print(f"全部通过：{total} 项断言，用时 {time.time() - started:.1f}s")
    print("=" * 56)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
