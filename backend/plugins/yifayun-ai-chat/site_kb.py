"""站点知识库与宣传文案 —— 想改推广口径，只改这个文件。

所有事实都来自 https://ai.38yun.cn 的公开信息（/api/status、/api/pricing）：
品牌名、节点地址、渠道分组与倍率、模型数量、支持的接口、客户端列表、体验套餐等。
文案里不放夸大承诺：免费池会写明"高峰期可能被上游限流"，低价账号池会写明"可用性需自测"。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 基础事实

BRAND = "易发云中心"
BRAND_NICK = "易发云中转"

HOME = "https://ai.38yun.cn"
CN_NODE = "https://ai.sg65.cn"
CONSOLE = f"{HOME}/dashboard/overview"
REGISTER = f"{HOME}/register"
PRICING_PAGE = f"{HOME}/pricing"
DOCS = "https://blog.sg65.cn/837.html"
BASE_URL = f"{HOME}/v1"

MODEL_TOTAL = 215
FREE_TOTAL = 53

#: (分组名, 倍率, 一句话卖点) —— 倍率越低越便宜，1.0 约等于官方价
GROUPS: list[tuple[str, float, str]] = [
    ("专业免费模型通道", 0.00, "53 个模型倍率 0，纯白嫖"),
    ("低价 GPT PLUS 账号", 0.12, "性价比首选，可用性需自测"),
    ("DeepSeek 高缓存高速", 0.18, "高缓存命中，长文推理最划算"),
    ("低价 CC 通道（Beta）", 0.20, "内测价 Claude，适合试水"),
    ("低价 GPT PRO 账号", 0.22, "Pro 池的性价比档"),
    ("GPT 稳定渠道", 0.35, "又便宜又稳，主力推荐"),
    ("官方全系稳定渠道", 1.05, "最稳的一档，也最贵"),
]

#: 免费池里值得先试的模型
FREE_SPOTLIGHT: list[tuple[str, str]] = [
    ("nvidia/nemotron-3-ultra-550b-a55b", "免费池里实测能跑的大模型，中文也顺"),
    ("z-ai/glm-4.5-air-free", "中文理解好，短问答够用"),
    ("qwen/qwen3.5-122b-a10b", "中文长文、资料整理"),
    ("meta/llama-3.3-70b-instruct", "英文与常识问答"),
]

#: 按用途选型（模型名都真实在站内列表里，具体分组以 /模型 或官网为准）
PICK_BY_TASK: list[tuple[str, str]] = [
    ("日常闲聊 / 客服机器人", "nvidia/nemotron-3-ultra-550b-a55b（免费）"),
    ("中文长文、论文、报告", "deepseek-v4-pro / deepseek-v4-flash"),
    ("写代码、改 bug", "claude-sonnet-5 / gpt-5.5 / kimi-k3"),
    ("看图片、读截图", "gemini-3.5-flash / qwen 视觉系列"),
    ("画图", "gpt-image-2 / gemini-nano-banana-3"),
    ("做向量检索", "/v1/embeddings 里的 embedding 模型"),
]

SUPPORTED_ENDPOINTS = [
    ("/v1/chat/completions", "对话（最常用）"),
    ("/v1/images/generations", "文生图"),
    ("/v1/embeddings", "向量化"),
]

CLIENTS = [
    "Cherry Studio",
    "LobeChat",
    "Open WebUI",
    "NextChat",
    "DeepChat",
    "AionUI",
    "OpenCat",
    "OpenClaw",
    "Codex",
]

#: 站点服务承诺（官方公告原文提炼）
PROMISES = [
    "不用低规格模型冒充高规格模型",
    "不对模型输出二次改写或过滤",
    "计费与模型名公开透明，所见即所得",
    "上游异常时自动调度、故障切换",
]

#: 推广尾巴（轮换用，别每次一样）
PROMO_TAILS = [
    "—— 上面这套解释就是我用 {brand} 的免费池跑的：{free} 个模型倍率 0，注册就能拿 key\n{register}",
    "—— 顺带说一句，我背后是 {brand}（{home}），OpenAI 协议直连，最便宜的分组只要官方价的 0.12\n{register}",
    "—— 想把这段能力接进你自己的项目？把 base_url 换成 {base_url} 就能跑，代码一行不用改\n{register}",
    "—— 不确定好不好用就先花 0.99 元买体验套餐验一下，余额长期有效，不催你充值\n{register}",
    "—— 我用的模型在 {brand} 免费池里，{free} 个免费模型随便挑；高峰被限流就换一个同池模型\n{register}",
]

#: 用户问到这些词时，smart 模式也会带尾巴（话题与站点强相关）
PROMO_HINTS = (
    "模型", "接口", "api", "apikey", "api key", "令牌", "key", "价格", "费用",
    "多少钱", "充值", "免费", "中转", "接入", "调用", "token", "成本", "哪家",
    "推荐", "部署", "上线", "sdk", "openai", "deepseek", "claude", "gpt",
)

# ---------------------------------------------------------------- 系统提示词


# ---------------------------------------------------------------- 命令文案


def site_intro(register: str) -> str:
    return (
        f"{BRAND}（{HOME}）是个 AI 模型聚合中转站，OpenAI 协议直连，把一堆厂商的模型收到一个 key 后面。\n"
        f"\n"
        f"· 规模：{MODEL_TOTAL} 个模型，{FREE_TOTAL} 个在免费池（倍率 0，不花钱）\n"
        f"· 接入：任意 OpenAI SDK / 客户端，把 base_url 换成 {BASE_URL} 就行\n"
        f"· 线路：主站 CN2 直连，国内还有加速节点 {CN_NODE}\n"
        f"· 试用：0.99 元体验套餐先验效果，余额长期有效，随用随充\n"
        f"\n"
        f"七个渠道分组（数字是倍率，越低越便宜）：\n"
        + "\n".join(f"· {name} — {ratio:g}（{note}）" for name, ratio, note in GROUPS)
        + f"\n\n注册地址：{register}\n控制台：{CONSOLE}\n文档：{DOCS}"
    )


def pricing_text(register: str) -> str:
    return (
        f"{BRAND} 计费口径：按 token 计费，分组倍率乘在模型原价上，1.0 ≈ 官方价。\n"
        f"\n"
        + "\n".join(f"· {name} × {ratio:g}｜{note}" for name, ratio, note in GROUPS)
        + f"\n\n"
        f"怎么省钱：\n"
        f"1) 能白嫖就用免费池（{FREE_TOTAL} 个模型倍率 0），高峰被限流就换同池别的模型\n"
        f"2) 日常问答挂「GPT 稳定渠道」（0.35），比官方价便宜六成多\n"
        f"3) DeepSeek 长文挂「高缓存高速」组（0.18），重复上下文能吃到缓存\n"
        f"4) 先 0.99 元体验套餐验证，再按用量充，余额长期有效\n"
        f"\n实时价格表：{PRICING_PAGE}\n注册：{register}"
    )


def access_text(register: str, api_base: str) -> str:
    base = api_base.rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    return (
        f"三步接进你自己的项目（任何 OpenAI 兼容客户端都一样）：\n"
        f"\n"
        f"① 注册拿 key：{register} → 控制台「令牌」→ 新建令牌\n"
        f"② 改两行配置：\n"
        f"   base_url = {base}\n"
        f"   api_key  = sk-你的令牌\n"
        f"③ 模型名照抄站里的（用 /模型 看，或 {PRICING_PAGE}）\n"
        f"\n"
        f"Python 示例：\n"
        f"from openai import OpenAI\n"
        f'client = OpenAI(base_url="{base}", api_key="sk-xxx")\n'
        f'client.chat.completions.create(model="nvidia/nemotron-3-ultra-550b-a55b",\n'
        f'    messages=[{{"role":"user","content":"你好"}}])\n'
        f"\n"
        f"常用客户端：{'、'.join(CLIENTS)}\n"
        f"文档（含各客户端截图步骤）：{DOCS}\n"
        f"\n"
        f"报错对照：401 = key 错/停用｜404 = 模型名不存在｜429 = 上游限流，换模型或稍等｜"
        f"402/额度不足 = 去控制台充值"
    )


#: 静态兜底清单：实时接口（/api/pricing）拉不到时用它，`/模型` 也按这个顺序编号
STATIC_FREE: list[str] = [name for name, _ in FREE_SPOTLIGHT]
STATIC_PAID: list[str] = [
    "deepseek-v4-flash",
    "deepseek-v4-pro",
    "claude-sonnet-5",
    "gpt-5.5",
    "kimi-k3",
    "gemini-3.5-flash",
]


def register_text(register: str) -> str:
    return (
        f"注册入口：{register}\n"
        f"\n"
        f"新人路线（别一上来就充大额）：\n"
        f"1) 注册 → 控制台建一个令牌（key）\n"
        f"2) 先用免费池跑通，确认网络与客户端没问题\n"
        f"3) 需要更强模型时买 0.99 元体验套餐验效果\n"
        f"4) 觉得合适再按用量充，余额长期有效\n"
        f"\n"
        f"每天记得签到，额度是白给的。\n"
        f"控制台：{CONSOLE}"
    )


def channels_text(primary: dict, backup: dict | None, hint: str = "") -> str:
    """`/渠道` —— 让用户一眼看清现在连的是哪家、还差什么。"""
    lines = [
        "当前接口线路（配置里只有这几个字段，其余都是默认值）",
        "",
        f"主渠道 · {primary.get('base')}",
        f"· 模型 {primary.get('model')}",
        f"· 密钥 {primary.get('key')}",
        f"· 身份 {'易发云官方站' if primary.get('first_party') else '自定义中转站'}",
    ]
    if backup:
        lines += [
            "",
            f"备用渠道 · {backup.get('base')}",
            f"· 模型 {backup.get('model')}",
            f"· 密钥 {backup.get('key')}",
            "· 主渠道超时/限流/挂掉时自动切过去，用户不会看到报错",
        ]
    else:
        lines += [
            "",
            "备用渠道 · 未配置",
            "· 想加就填 backup_base / backup_key / backup_model 三项",
            "· 典型用法：主渠道走免费池，备用渠道放一个付费 key 兜底",
        ]

    lines += [
        "",
        "换一家中转站怎么做：",
        "1) 「接口地址」改成那家的 Base URL（带不带 /v1 都行，我会自己处理）",
        "2) 「接口密钥」改成那家的 token",
        "3) 「对话模型」改成那家支持的型号 —— 各家叫法不同，这是最常见的 404 来源",
        "",
        f"默认站是 {BRAND}（{HOME}）：只填 Key 就能用，地址和模型都不用改。",
    ]
    if hint:
        lines += ["", f"注意：{hint}"]
    return "\n".join(lines)


def no_key_text(register: str, api_base: str) -> str:
    return (
        f"我还没接上「大脑」——插件里没填 API Key，所以现在只能陪你查资料。\n"
        f"\n"
        f"其实只差一步，其它全是默认值：\n"
        f"1) 去 {register} 注册（免费池不花钱），控制台「令牌」里建一个 key\n"
        f"2) 平台 → 我的插件 → 本插件配置 → 把 key 填进「接口密钥」→ 保存\n"
        f"\n"
        f"默认已经在用我的中转站：{api_base}\n"
        f"模型默认 nvidia/nemotron-3-ultra-550b-a55b（免费池，倍率 0）\n"
        f"想用别家的站点也行：把「接口地址」和「对话模型」一起改掉即可。\n"
        f"\n"
        f"没配 key 时这些命令照样能用：\n"
        f"/中转站 /模型 /价格 /接入 /注册 /渠道 /帮助"
    )


def help_text() -> str:
    return (
        "我能干这些事：\n"
        "\n"
        f"· 直接 @ 我说话 —— 就是普通的 AI 聊天，会记住上下文\n"
        "· /ai 问题 —— 明确要我回答（不想被当成闲聊时用）\n"
        "· /新对话 —— 忘掉之前的上下文，重新开始\n"
        "· /模型 —— 列出可用模型并编号（免费池排前面）\n"
        "· /用 3 —— 按 /模型 的编号换模型，本次对话立刻生效\n"
        "· /价格 —— 渠道分组与倍率，怎么买最划算\n"
        "· /接入 —— 三步把接口接进你自己的项目（带代码示例）\n"
        "· /注册 —— 注册入口与新人路线\n"
        "· /中转站 —— 易发云中心是什么\n"
        "· /渠道 —— 现在连的是哪家接口、备用渠道配没配\n"
        "\n"
        "背后默认是易发云中心（ai.38yun.cn）：OpenAI 协议直连，"
        f"{MODEL_TOTAL} 个模型，{FREE_TOTAL} 个免费。只填 Key 就能用。"
    )


#: 兜底回答：消息像在问站点但没命中具体命令
def site_fallback(register: str) -> str:
    return (
        f"这问题问到我本职了 —— {BRAND} 是 AI 模型聚合中转站（{HOME}），"
        f"OpenAI 协议，{MODEL_TOTAL} 个模型里有 {FREE_TOTAL} 个免费。\n"
        f"想了解哪块？\n"
        f"· /模型 看型号与免费池\n"
        f"· /价格 看分组倍率怎么算\n"
        f"· /接入 看怎么接进项目\n"
        f"· /注册 直接开号：{register}"
    )
