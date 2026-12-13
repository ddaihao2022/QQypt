"""易发云 AI 助手 —— 一个真能聊天的 QQ 机器人插件，顺带把中转站讲清楚。

能干什么
--------
1. **AI 对话**：任何 @ 它的话都丢给 OpenAI 兼容接口，带多轮上下文
   （默认走易发云中心免费池里实测可用的大模型，零成本起步）。
2. **站点客服**：`/中转站 /模型 /价格 /接入 /注册 /帮助` 直接回结构化答案，
   不烧 token，也不怕模型答歪。
3. **推广位**：`smart` 模式下首次对话、每 N 轮、或聊到模型/接口/价格时，
   在回答末尾带一句短推广（轮换 5 条，不重复轰炸）。

工程要点
--------
- 只用标准库（urllib），不引入第三方依赖，插件进程随平台 python 跑；
- 不读系统代理（`ProxyHandler({})`）—— 后端那台机器上常挂着 VPN，
  走代理会把 QQ/中转站的请求塞进隧道，报错信息会变得没法排查；
- 会话记忆在进程内，闲置 30 分钟回收、上限 300 个，超了按最久未用淘汰；
- 单会话冷却 + 每分钟次数上限，防刷也防把免费额度一口气打光；
- 所有异常都变成人话，且不返回空字符串（空字符串会被当成有效回复发出去）。

调试
----
    python self_test.py        # 60+ 断言，含本地假 API 的真实 HTTP 往返
    python main.py             # 手动喂 JSON 行（一般不需要，用平台控制台更方便）
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

# 插件目录要进 sys.path：平台只把 SDK 目录塞进 PYTHONPATH，
# site_kb 是插件自己的模块，得自己找得到。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import site_kb as kb  # noqa: E402  （必须在 sys.path 调整之后）
from ypt_plugin import Plugin, keyboard, button, markdown, text  # noqa: E402


def _manifest_version(default: str = "1.1.0") -> str:
    """版本号只维护在 manifest.json 里，自检与日志都跟它对齐，避免两处写不一致。"""
    try:
        path = os.path.join(os.environ.get("YPT_PLUGIN_DIR") or _HERE, "manifest.json")
        with open(path, encoding="utf-8") as handle:
            return str(json.load(handle).get("version") or default)
    except Exception:  # noqa: BLE001 - 读不到就用默认值，不值得因此起不来
        return default


app = Plugin(name="易发云 AI 助手", version=_manifest_version())

# ---------------------------------------------------------------- 常量

DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
SESSION_TTL = 1800           # 秒，会话闲置回收
MAX_SESSIONS = 300           # 进程内最多记多少个会话
RATE_WINDOW = 60             # 秒
RATE_LIMIT = 12              # 每个会话每分钟最多几次 AI 请求
COMMAND_CAP = 1000           # 命令类回复的字数上限（QQ 文本太长会被拒）
HTTP_TIMEOUT = 18.0          # 单次请求超时上限
RETRY_BUDGET = 8.0           # 只有在这段时间内失败才重试，避免总时长爆掉
TOTAL_BUDGET = 22.0          # 一次问答（含主备两条线路）的总预算，平台 25 秒会杀进程

#: 命令词 → 内部动作。中英文都收，`/ai` 也认 `/AI`。
COMMANDS: dict[str, str] = {
    "/ai": "ai", "/问": "ai", "/chat": "ai", "/聊": "ai",
    "/新对话": "reset", "/清空": "reset", "/reset": "reset", "/重置": "reset",
    "/模型": "models", "/models": "models",
    "/用": "pick", "/切换": "pick", "/选": "pick", "/换模型": "pick",
    "/价格": "price", "/收费": "price", "/倍率": "price", "/多少钱": "price",
    "/接入": "access", "/api": "access", "/key": "access", "/令牌": "access",
    "/注册": "register", "/开通": "register", "/充值": "register",
    "/中转站": "site", "/官网": "site", "/易发云": "site", "/38yun": "site",
    "/渠道": "channels", "/channel": "channels", "/线路": "channels",
    "/帮助": "help", "/help": "help", "/命令": "help", "/菜单": "menu",
}

#: 认作"官方默认站"的域名。填这些时错误提示走站点话术，填别的走通用话术。
FIRST_PARTY_HOSTS = ("38yun.cn", "sg65.cn")

#: 命中这些词就直接给站点答案（比让模型自由发挥更准，也省 token）
SITE_HINTS = (
    "中转站", "易发云", "38yun", "这个站", "你们站", "你们平台", "怎么接入",
    "如何接入", "base_url", "baseurl", "base url", "令牌在哪", "免费模型有哪些",
)


# ---------------------------------------------------------------- 配置


def _norm_base(raw: str | None, default: str) -> str:
    """Base URL 归一化：去空格、去尾斜杠、剥掉用户顺手粘进来的 /v1。"""
    value = str(raw or default).strip() or default
    value = value.rstrip("/")
    if value.endswith("/v1"):
        value = value[: -len("/v1")]
    return value.rstrip("/")


@dataclass
class Channel:
    """一条可用的接口线路（主渠道 / 备用渠道）。"""

    name: str
    base: str
    key: str
    model: str

    @property
    def chat_url(self) -> str:
        return f"{self.base}/v1/chat/completions"

    @property
    def is_first_party(self) -> bool:
        return any(host in self.base for host in FIRST_PARTY_HOSTS)

    def masked_key(self) -> str:
        if not self.key:
            return "（未填）"
        if len(self.key) <= 10:
            return self.key[:3] + "****"
        return f"{self.key[:6]}****{self.key[-4:]}"


class Settings:
    """把平台里的 JSON 配置读成一个快照，缺什么用什么默认值。

    默认就是易发云中心：用户只需要填一个 Key，其余全是默认值；
    想换别家的中转站，改 `api_base`（和模型名）即可；
    想要主站限流时自动兜底，把备用渠道那三项也填上。
    """

    __slots__ = (
        "api_base", "api_key", "model", "backup_base", "backup_key", "backup_model",
        "promo_mode", "promo_every", "max_turns", "max_reply",
        "cooldown", "site_url", "use_env_proxy",
    )

    def __init__(self, config):
        self.api_base = _norm_base(config.get("api_base"), kb.HOME)
        self.api_key = str(config.get("api_key") or "").strip()
        self.model = str(config.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL

        self.backup_base = _norm_base(config.get("backup_base"), "") if config.get("backup_base") else ""
        self.backup_key = str(config.get("backup_key") or "").strip()
        self.backup_model = str(config.get("backup_model") or "").strip()

        self.promo_mode = str(config.get("promo_mode") or "off").strip().lower()
        self.promo_every = max(1, config.get("promo_every", 3, type=int))
        self.max_turns = max(0, min(20, config.get("max_turns", 6, type=int)))
        self.max_reply = max(200, min(1500, config.get("max_reply_chars", 700, type=int)))
        self.cooldown = max(0.0, float(config.get("cooldown_seconds", 4, type=int)))
        self.site_url = str(config.get("site_url") or kb.REGISTER).strip() or kb.REGISTER
        self.use_env_proxy = config.get("use_env_proxy", False, type=bool)

    # ------------------------------------------------------------ 线路

    @property
    def primary(self) -> Channel:
        return Channel("主渠道", self.api_base, self.api_key, self.model)

    @property
    def backup(self) -> Channel | None:
        """备用渠道：填了 key 才算数；只填 base 不填 key 属于半配状态，忽略。"""
        if not self.backup_key:
            return None
        return Channel(
            "备用渠道",
            self.backup_base or self.api_base,
            self.backup_key,
            self.backup_model or self.model,
        )

    @property
    def channels(self) -> list[Channel]:
        out = [self.primary]
        backup = self.backup
        if backup is not None:
            out.append(backup)
        return out

    @property
    def chat_url(self) -> str:
        return self.primary.chat_url

    @property
    def base_url(self) -> str:
        return f"{self.api_base}/v1"

    @property
    def model_hint(self) -> str:
        """换了站点却还用着易发云的模型名时，给一句提醒（自检和 `/渠道` 都会用）。"""
        if not self.primary.is_first_party and self.model == DEFAULT_MODEL:
            return "你换了接口站点，但模型名还是易发云的默认值，记得改成那家站点的型号"
        return ""



# ---------------------------------------------------------------- 会话记忆


@dataclass
class Session:
    history: list[dict] = field(default_factory=list)
    turns: int = 0                 # 本会话已经聊了几轮
    tail_idx: int = 0              # 推广尾巴轮换指针
    last_ai_at: float = 0.0        # 上次真正调 AI 的时间（冷却用）
    last_warn_at: float = 0.0      # 上次提示"太频繁"的时间
    asked: list[float] = field(default_factory=list)  # 最近一分钟的请求时间戳
    updated: float = field(default_factory=time.time)
    #: `/模型` 列出来的候选，`/用 3` 按这里的编号取
    model_list: list[str] = field(default_factory=list)
    #: `/用` 选定的模型，只在本会话内覆盖配置里的 model
    model_override: str = ""


_SESSIONS: dict[str, Session] = {}
#: 实时模型清单缓存（10 分钟）：groups 是「分组标题 + [(模型名, 备注)]」
_MODELS_CACHE: dict[str, Any] = {"at": 0.0, "groups": []}


def _session_key(msg, ctx) -> str:
    """同一个人（或同一个群）算一个会话，别让不同群串上下文。"""
    target = msg.group_openid or msg.user_openid or msg.channel_id or msg.author or "anon"
    return f"{ctx.appid or 'x'}|{msg.scene}|{target}"


def _prune(now: float) -> None:
    """回收闲置会话；还超量就按最久未用淘汰。"""
    for key, sess in list(_SESSIONS.items()):
        if now - sess.updated > SESSION_TTL:
            _SESSIONS.pop(key, None)
    if len(_SESSIONS) <= MAX_SESSIONS:
        return
    ordered = sorted(_SESSIONS.items(), key=lambda kv: kv[1].updated)
    for key, _ in ordered[: len(_SESSIONS) - MAX_SESSIONS]:
        _SESSIONS.pop(key, None)


def _session(key: str) -> Session:
    now = time.time()
    _prune(now)
    sess = _SESSIONS.get(key)
    if sess is None:
        sess = Session()
        _SESSIONS[key] = sess
        _prune(now)  # 新键也算数：保证任何时候都不越过上限
    sess.updated = now
    return sess


def _too_fast(sess: Session, now: float) -> bool:
    """同一会话一分钟内请求过多，判为刷屏。"""
    sess.asked = [t for t in sess.asked if now - t < RATE_WINDOW]
    if len(sess.asked) >= RATE_LIMIT:
        return True
    sess.asked.append(now)
    return False


# ---------------------------------------------------------------- HTTP


def _opener(use_env_proxy: bool):
    """默认不吃系统代理：后端机器常挂 VPN，走代理会把错误变得莫名其妙。"""
    if use_env_proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post_json(url: str, payload: dict, headers: dict, timeout: float, use_env_proxy: bool):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    for key, value in headers.items():
        req.add_header(key, value)
    with _opener(use_env_proxy).open(req, timeout=timeout) as resp:
        return int(getattr(resp, "status", 200)), resp.read().decode("utf-8", "replace")


def _explain_status(code: int, body: str, channel: Channel, cfg: Settings) -> str:
    """把 HTTP 错误翻译成用户能照做的人话（自家站和第三方站说法不一样）。"""
    snippet = (body or "").strip().replace("\n", " ")[:160]
    site = cfg.site_url if channel.is_first_party else channel.base

    if code in (401, 403):
        return (
            f"{channel.name}的密钥被拒了（{code}）。\n"
            f"· 确认令牌还在、没被停用、没贴多空格：{site}\n"
            "· 顺便看一眼额度/余额是不是用完了"
        )
    if code == 402:
        return (
            f"{channel.name}提示额度不足（402）。\n"
            f"· 免费池的模型不花钱，先把 model 换成 {DEFAULT_MODEL}\n"
            f"· 要充值去控制台：{site}"
        )
    if code == 404:
        return (
            f"{channel.name}找不到模型（404）：{channel.model}\n"
            "· 用 /模型 看当前可用的型号，改插件配置里的「对话模型」\n"
            f"· 换了中转站必须同时换模型名，各家叫法不一样：{site}"
        )
    if code == 429:
        return (
            f"{channel.name}被上游限流了（429），免费池高峰期很常见。\n"
            "· 换一个同池模型（/模型 里有备选）\n"
            "· 或者等十几秒再问；要稳定就切付费分组，或配一个备用渠道"
        )
    if code == 410:
        return (
            f"模型已下线（410）：{channel.model}\n"
            "· 上游把这个型号停掉了，不是你的配置问题\n"
            "· 发 /模型 换一个，或到插件配置里的「对话模型」下拉重选\n"
            f"· 站点模型表可能还没清理这条记录：{site}"
        )
    if code == 400:
        return f"{channel.name}拒绝了这次请求（400）：{snippet or '参数不合法'}"
    if code in (502, 503, 504):
        return (
            f"{channel.name}这会儿没有可用的上游（{code}）。\n"
            "· 多半是这个模型当前渠道排队或临时不可用，换一个模型最快\n"
            "· 发 /模型 换个同池的，或稍等几十秒重试\n"
            f"· 想看站点状态：{site}"
        )
    if code >= 500:
        return (
            f"{channel.name}的上游故障（{code}），不是你配置的问题。\n"
            "· 稍等重试，站点一般会自己调度恢复\n"
            f"· 一直这样就看控制台公告：{site}"
        )
    return f"{channel.name}请求失败（{code}）：{snippet or '未知原因'}"


def _chat_once(
    channel: Channel, messages: list[dict], cfg: Settings, timeout: float
) -> tuple[bool, str]:
    """打一条线路，失败返回人话原因。内部的快速重试只针对可重试状态码。"""
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {channel.key}",
        "User-Agent": "yifayun-ai-chat/1.0 (ypt-plugin)",
    }
    payload = {
        "model": channel.model,
        "messages": messages,
        "temperature": 0.7,
        "stream": False,
    }

    started = time.time()
    # 这条线路自己的重试窗口：不能超过它自己的超时预算，否则重试会把总时长推爆
    retry_budget = min(RETRY_BUDGET, max(0.0, timeout / 2))
    last_error = "未知错误"
    for attempt in range(2):  # 第二次只是"秒失败"时的补刀，慢失败不再叠时间
        try:
            status, body = _post_json(
                channel.chat_url, payload, headers, timeout, cfg.use_env_proxy
            )
        except urllib.error.HTTPError as exc:
            text_body = ""
            try:
                text_body = exc.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 - 读不出来就不读
                pass
            last_error = _explain_status(exc.code, text_body, channel, cfg)
            retryable = exc.code in (429, 500, 502, 503, 504)
            if attempt == 0 and retryable and time.time() - started < retry_budget:
                time.sleep(0.8)
                continue
            return False, last_error
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None) or exc
            last_error = (
                f"连不上{channel.name}：{reason}\n"
                f"· 确认这台机器能访问：{channel.base}\n"
                "· 自建中转查端口和证书；没改过配置的话直接用 https://ai.38yun.cn"
            )
            if attempt == 0 and time.time() - started < retry_budget:
                time.sleep(0.5)
                continue
            return False, last_error

        if status != 200:
            last_error = _explain_status(status, body, channel, cfg)
            if (
                attempt == 0
                and status in (429, 500, 502, 503, 504)
                and time.time() - started < retry_budget
            ):
                time.sleep(0.8)
                continue
            return False, last_error

        content = _extract_content(body)
        if content is None:
            return False, (
                f"{channel.name}返回的不是预期结构，模型没给出内容。"
                "换个 model，或用 /模型 看可用项。"
            )
        return True, content

    return False, last_error


def _chat(cfg: Settings, messages: list[dict], model_override: str = "") -> tuple[bool, str, str]:
    """按主渠道 → 备用渠道的顺序尝试，返回 (成功?, 内容或错误, 用上的渠道名)。

    整次调用有总预算 `TOTAL_BUDGET`：平台 25 秒会杀进程，主备两条线路串起来
    如果各跑满 18 秒就会超时 —— 所以每个渠道的 timeout 是「剩余预算」和
    「单次上限」里更小的那个，预算不够就直接放弃备用渠道、报主渠道的原因。

    `model_override` 只覆盖主渠道的模型（备用渠道通常是另一家站点，模型名不通用）。
    """
    deadline = time.time() + TOTAL_BUDGET
    errors: list[str] = []

    for index, channel in enumerate(cfg.channels):
        remaining = deadline - time.time()
        if remaining < 3.0:
            errors.append(f"（时间预算用完，{channel.name}没来得及试）")
            break
        timeout = min(HTTP_TIMEOUT, remaining)
        target = channel
        if model_override and index == 0:
            target = Channel(channel.name, channel.base, channel.key, model_override)
        ok, content = _chat_once(target, messages, cfg, timeout)
        if ok:
            return True, content, channel.name
        errors.append(content)

    if len(errors) == 1:
        return False, errors[0], cfg.channels[0].name
    # 两条都挂：主渠道的原因更可能是配置问题，放前面；备用只提一句
    return False, errors[0] + f"\n\n（{cfg.channels[1].name}也失败了：{errors[1].splitlines()[0]}）", cfg.channels[0].name


def _extract_content(body: str) -> str | None:
    """兼容几种常见返回：chat/completions、文本补全、带 reasoning 的推理模型。"""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None

    choices = data.get("choices") or []
    if typeof_choice := (choices[0] if choices else None):
        message = typeof_choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):  # 少数网关把 content 拆成分段
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        if content:
            return str(content).strip()
        if typeof_choice.get("text"):
            return str(typeof_choice["text"]).strip()

    # 有些兼容层把结果放在 choices[0].delta 或顶层 output
    output = data.get("output") or data.get("result")
    if isinstance(output, str) and output.strip():
        return output.strip()
    return None


# ---------------------------------------------------------------- 文本处理

_FENCE = re.compile(r"```[a-zA-Z0-9_+\-]*\s*\n?")
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_BULLET = re.compile(r"^\s{0,3}[-*+]\s+", re.M)


def _plainify(raw: str) -> str:
    """QQ 群聊默认不支持 Markdown，把常见标记洗掉，别让用户看见一堆 ** 和 ###。"""
    out = _FENCE.sub("", raw or "")
    out = _BOLD.sub(r"\1", out)
    out = _INLINE_CODE.sub(r"\1", out)
    out = _HEADING.sub("", out)
    out = _BULLET.sub("· ", out)
    out = out.replace("```", "")
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def _truncate(value: str, limit: int) -> str:
    if limit <= 0 or len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _hits_promo_hint(question: str) -> bool:
    low = question.lower()
    return any(word in low for word in kb.PROMO_HINTS)


def _promo_tail(sess: Session, question: str, cfg: Settings) -> str:
    """决定这一轮要不要带推广，并挑一条没用过的。

    默认 `off`：装上去就是纯聊天，尾巴只在用户自己去配置里打开
    `smart` / `always` 时才出现 —— 群机器人最容易被「每条都带广告」搞到掉粉。
    """
    if cfg.promo_mode == "always":
        due = True
    elif cfg.promo_mode == "smart":
        due = (
            sess.turns <= 1
            or sess.turns % cfg.promo_every == 0
            or _hits_promo_hint(question)
        )
    else:  # off，以及任何认不出来的值：都不带
        return ""

    if not due:
        return ""
    tail = kb.PROMO_TAILS[sess.tail_idx % len(kb.PROMO_TAILS)]
    sess.tail_idx += 1
    return tail.format(
        brand=kb.BRAND,
        home=kb.HOME,
        free=kb.FREE_TOTAL,
        base_url=cfg.base_url,
        register=cfg.site_url,
    )


# ---------------------------------------------------------------- 模型清单（实时）


#: 免费池里混着向量、审核、语音这些非对话模型，宣传清单里要把它们剔掉
NON_CHAT_HINTS = (
    "embed", "gliner", "tts", "whisper", "rerank", "moderation", "guard",
    "safety", "detector", "calibration", "diffusion", "voicedesign", "pii",
)


def _looks_chat_model(name: str) -> bool:
    low = name.lower()
    return not any(hint in low for hint in NON_CHAT_HINTS)


def _fetch_live_models(cfg: Settings) -> list[tuple[str, list[tuple[str, str]]]]:
    """拉站点的 /api/pricing 并按「免费 / 便宜付费」分组。

    返回 [(分组标题, [(模型名, 备注), ...]), ...]；拉不到就回空列表走静态清单。
    结果 10 分钟缓存 —— 这个接口有 200 多 KB，别每条消息都拉。
    """
    now = time.time()
    if _MODELS_CACHE["groups"] and now - _MODELS_CACHE["at"] < 600:
        return _MODELS_CACHE["groups"]

    url = f"{cfg.api_base}/api/pricing"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "yifayun-ai-chat/1.0"})
        with _opener(cfg.use_env_proxy).open(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 站点没有这个接口/网络不通都属于正常
        return []

    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return []

    free: list[str] = []
    cheap: list[tuple[float, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("model_name") or "").strip()
        if not name:
            continue
        ratio = row.get("model_ratio") or 0
        price = row.get("model_price") or 0
        try:
            ratio = float(ratio)
            price = float(price)
        except (TypeError, ValueError):
            ratio, price = 0.0, 0.0
        if ratio == 0 and price == 0:
            free.append(name)
        elif ratio > 0:
            cheap.append((ratio, name))

    if not free and not cheap:
        return []

    # 免费池优先展示"好用且名字短"的那几个，避免一屏全是 nvidia/*
    spotlight = [name for name, _ in kb.FREE_SPOTLIGHT if name in free]
    others = [name for name in free if name not in spotlight and _looks_chat_model(name)]
    others.sort(key=lambda n: (n.count("/"), len(n)))
    free_view = [(name, "") for name in (spotlight + others)[:10]]

    cheap.sort()
    paid_view = [(name, f"×{ratio:g}") for ratio, name in cheap if _looks_chat_model(name)][:6]

    groups: list[tuple[str, list[tuple[str, str]]]] = []
    if free_view:
        groups.append((f"免费池 {len(free)} 个（倍率 0）", free_view))
    if paid_view:
        groups.append(("便宜些的付费模型（倍率越小越省）", paid_view))
    _MODELS_CACHE.update({"at": now, "groups": groups})
    return groups


def _static_model_groups() -> list[tuple[str, list[tuple[str, str]]]]:
    """实时接口不可用时的兜底清单（写死在 site_kb，改口径只改那里）。"""
    groups: list[tuple[str, list[tuple[str, str]]]] = []
    if kb.STATIC_FREE:
        groups.append(("免费池（注册即可用，倍率 0）", [(n, "") for n in kb.STATIC_FREE]))
    if kb.STATIC_PAID:
        groups.append(("想要更强可以上这几个", [(n, "") for n in kb.STATIC_PAID]))
    return groups


def _render_models(cfg: Settings, sess: Session) -> str:
    """把模型分组渲染成带编号的清单，同时把编号记进会话供 `/用 N` 使用。"""
    live = _fetch_live_models(cfg)
    groups = live or _static_model_groups()
    source = "站点接口直读" if live else "内置清单（实时接口没拉到）"

    names: list[str] = []
    lines = [f"{kb.BRAND} 模型清单 · {source}", ""]
    for title, entries in groups:
        lines.append(f"{title}：")
        for name, note in entries:
            names.append(name)
            lines.append(f"{len(names)}. {name}" + (f"  {note}" if note else ""))
        lines.append("")

    sess.model_list = names
    if names:
        lines.append(f"发「/用 3」切换（本次对话有效）；想永久生效就改插件配置里的「对话模型」。")
    else:
        lines.append("这会儿没拉到模型清单，先把 key 填上再试。")
    lines += ["", f"价格与分组以官网为准：{kb.PRICING_PAGE}", f"注册：{cfg.site_url}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- 回复装配


def _finish_body(body: str, cfg: Settings, tail: str = "", limit: int | None = None) -> str:
    cap = limit or cfg.max_reply
    cleaned = _plainify(body)
    if tail:
        room = max(160, cap - len(tail) - 2)
        return f"{_truncate(cleaned, room)}\n\n{tail}"
    return _truncate(cleaned, cap)


def _pick_model(arg: str, cfg: Settings, sess: Session) -> dict:
    """`/用 3`（按 /模型 的编号）或 `/用 deepseek-v4-flash`（直接写模型名）。"""
    value = (arg or "").strip()
    if not value:
        return text(
            "用法：/用 3 —— 按 /模型 列出来的编号挑\n"
            "也可以直接写模型名：/用 deepseek-v4-flash\n"
            "发「/用 默认」回到配置里的模型"
        )

    if value in ("默认", "0", "default", "自动"):
        sess.model_override = ""
        return text(f"好，回到配置里的模型：{cfg.model}")

    if value.isdigit():
        index = int(value)
        if not 1 <= index <= len(sess.model_list):
            return text(
                f"编号 {index} 不在 1~{len(sess.model_list)} 之间。先发 /模型 看看现在有哪些。"
            )
        model = sess.model_list[index - 1]
    else:
        model = value.split()[0]

    sess.model_override = model
    note = ""
    if not cfg.primary.is_first_party and model == DEFAULT_MODEL:
        note = "\n提醒：这个模型名是易发云的，换过站点的记得用 /模型 里的型号。"
    return text(
        f"下一条起用 {model}\n"
        f"本次对话有效（换群或闲置回收后恢复默认 {cfg.model}）；想永久生效就改插件配置里的「对话模型」。"
        f"{note}"
    )


def _command_reply(
    action: str, cfg: Settings, sess: Session, msg, ctx, arg: str = ""
) -> dict | None:
    cap = max(COMMAND_CAP, cfg.max_reply)

    if action == "site":
        return text(_truncate(kb.site_intro(cfg.site_url), cap))

    if action == "price":
        return text(_truncate(kb.pricing_text(cfg.site_url), cap))

    if action == "access":
        return text(_truncate(kb.access_text(cfg.site_url, cfg.api_base), cap))

    if action == "register":
        return text(_truncate(kb.register_text(cfg.site_url), cap))

    if action == "models":
        return text(_truncate(_render_models(cfg, sess), cap))

    if action == "pick":
        return _pick_model(arg, cfg, sess)

    if action == "channels":
        primary = cfg.primary
        backup = cfg.backup
        model_shown = sess.model_override or primary.model
        hint = cfg.model_hint
        if sess.model_override:
            hint = f"当前用的是 /用 选的临时模型 {sess.model_override}（只在本会话有效；永久生效改配置）"
        body = kb.channels_text(
            primary={
                "base": primary.base,
                "model": model_shown,
                "key": primary.masked_key(),
                "first_party": primary.is_first_party,
            },
            backup=None
            if backup is None
            else {
                "base": backup.base,
                "model": backup.model,
                "key": backup.masked_key(),
            },
            hint=hint,
        )
        return text(_truncate(body, cap))

    if action == "help":
        return text(_truncate(kb.help_text(), cap))

    if action == "menu":
        # Markdown + 按钮需要 QQ 的群机器人富文本权限，发不出去也不影响别的命令
        kb_rows = keyboard(
            [button("模型", "/模型", button_id="1"), button("价格", "/价格", button_id="2")],
            [button("接入", "/接入", button_id="3"), button("注册", "/注册", button_id="4")],
        )
        content = (
            f"## {kb.BRAND} 助手\n"
            f"- **模型** 看免费池与选型\n"
            f"- **价格** 看分组倍率\n"
            f"- **接入** 三步换 base_url\n"
            f"- **注册** 新人 0.99 体验\n\n"
            f"直接 @ 我说话也能聊。"
        )
        return markdown(content, keyboard=kb_rows)

    if action == "reset":
        sess.history.clear()
        sess.turns = 0
        return text("上下文清干净了，我们重新开始。想聊什么？")

    return None


def _answer_with_ai(msg, ctx, cfg: Settings, question: str) -> dict | None:
    sess = _session(_session_key(msg, ctx))
    now = time.time()

    if _too_fast(sess, now):
        if now - sess.last_warn_at > 30:
            sess.last_warn_at = now
            return text("你发得太快了，我这边的免费额度扛不住这么刷。歇一分钟再来？")
        return None

    if cfg.cooldown and sess.last_ai_at and now - sess.last_ai_at < cfg.cooldown:
        ctx.log(f"冷却中（{now - sess.last_ai_at:.1f}s），这条不回", level="warn")
        return None

    if not cfg.api_key:
        ctx.log("未配置 api_key，返回引导文案", level="warn")
        return text(_truncate(kb.no_key_text(cfg.site_url, cfg.api_base), max(COMMAND_CAP, cfg.max_reply)))

    sess.last_ai_at = now
    sess.turns += 1

    # 不注入任何 system / 人设：这个插件就是「正常 AI 对话 + 中转站快捷命令」，
    # 请求体只有「最近 N 轮历史 + 当前这句」，跟直接用 OpenAI SDK 发出去的一模一样。
    messages: list[dict] = []
    if cfg.max_turns:
        messages.extend(sess.history[-cfg.max_turns * 2 :])
    messages.append({"role": "user", "content": question})

    ok, content, used = _chat(cfg, messages, sess.model_override)
    if not ok:
        ctx.log(f"AI 调用失败（{used}）：{content[:120]}", level="error")
        # 失败也带一句轻推广：正好是引导去注册/换模型的时机
        tail = _promo_tail(sess, question, cfg)
        return text(_finish_body(content, cfg, tail))

    sess.history.append({"role": "user", "content": question})
    sess.history.append({"role": "assistant", "content": content[:1200]})
    keep = cfg.max_turns * 2
    sess.history = sess.history[-keep:] if keep else []

    tail = _promo_tail(sess, question, cfg)
    ctx.log(f"回复 {len(content)} 字，渠道={used}，尾巴={'有' if tail else '无'}")
    return text(_finish_body(content, cfg, tail))


# ---------------------------------------------------------------- 主处理器


def _resolve_command(cmd: str) -> str | None:
    if not cmd:
        return None
    return COMMANDS.get(cmd) or COMMANDS.get(cmd.lower())


#: 频道消息可能带 `<@!openid>` 这种结构化 @，不清掉命令永远匹配不上
_MENTION_HEAD = re.compile(r"^\s*(?:<@!?[^>\s]+>\s*)+")
MAX_QUESTION_CHARS = 800


def _strip_mentions(raw: str) -> str:
    return _MENTION_HEAD.sub("", raw or "").strip()


def dispatch(msg, ctx) -> dict | None:
    cfg = Settings(ctx.config)
    body = _strip_mentions(msg.text)
    cmd, _, arg = body.partition(" ")
    cmd = cmd.strip()
    arg = arg.strip()
    action = _resolve_command(cmd)

    ctx.log(
        f"scene={msg.scene} type={msg.event_type} cmd={cmd or '-'} action={action or '-'} "
        f"model={cfg.model} key={'有' if cfg.api_key else '无'} 渠道={len(cfg.channels)}"
    )

    if action == "ai":
        question = arg[:MAX_QUESTION_CHARS]
        if not question:
            return text("用法：/ai 你想问的话\n比如 /ai 帮我写个 SQL 去重语句")
        return _answer_with_ai(msg, ctx, cfg, question)

    if action:
        sess = _session(_session_key(msg, ctx))
        return _command_reply(action, cfg, sess, msg, ctx, arg)

    body = body[:MAX_QUESTION_CHARS]
    if not body:
        return None  # 纯图片/表情，交给别的插件或不管

    if any(hint in body.lower() for hint in SITE_HINTS):
        return text(_truncate(kb.site_fallback(cfg.site_url), max(COMMAND_CAP, cfg.max_reply)))

    return _answer_with_ai(msg, ctx, cfg, body)


# ---------------------------------------------------------------- 注册处理器


# 注册顺序有讲究：SDK 的 `_match()` 是按注册先后遍历的，而 `on_message` 是无条件兜底，
# 所以 `on_test` 必须写在它前面，否则控制台点「发测试消息」会被兜底处理器吃掉。
@app.on_test
def on_test(msg, ctx):
    """平台控制台点「发测试消息」：只做本地自检，不发 HTTP，免得控制台干等。"""
    cfg = Settings(ctx.config)
    backup = cfg.backup
    lines = [
        f"{kb.BRAND} AI 助手 v{app.version} 自检",
        f"· 主渠道：{cfg.primary.base}（{'官方默认站' if cfg.primary.is_first_party else '自定义站点'}）",
        f"· 模型：{cfg.model}",
        f"· 密钥：{cfg.primary.masked_key() if cfg.api_key else '未配置 —— 只差这一项'}",
        f"· 备用渠道：{f'{backup.base} / {backup.model}' if backup else '未配置（可选，限流时兜底）'}",
        "· 推广："
        + (
            "off（回复里不带推广）"
            if cfg.promo_mode == "off"
            else f"{cfg.promo_mode}（每 {cfg.promo_every} 轮，落地页 {cfg.site_url}）"
        ),
        f"· 上下文：{cfg.max_turns} 轮 / 回复上限 {cfg.max_reply} 字 / 冷却 {cfg.cooldown:g}s",
        f"· 会话缓存：{len(_SESSIONS)} 个（上限 {MAX_SESSIONS}）",
    ]
    if cfg.model_hint:
        lines.append(f"· 注意：{cfg.model_hint}")
    if cfg.api_key:
        lines.append("· 配置齐全，直接 @ 我说话试试")
    else:
        lines.append(f"· 下一步：去 {cfg.site_url} 建令牌 → 填「接口密钥」→ 其余保持默认")
    return text("\n".join(lines))


@app.on_message
def on_message(msg, ctx):
    """普通消息（含命令）都从这里进，内部再按 /命令 精确分流。"""
    return dispatch(msg, ctx)


@app.on_error
def on_error(exc, msg, ctx):
    """处理器炸了也要回人话，别让用户对着空气等。"""
    ctx.log(f"处理器异常：{exc!r}", level="error")
    return text(
        "我这边刚才卡了一下，已经记进日志了。\n"
        "你可以先试试 /帮助，或者换成 /模型 /价格 这类查询命令（不走模型，稳一点）。"
    )


if __name__ == "__main__":
    app.run()
