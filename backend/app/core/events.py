"""QQ 开放平台事件与 Intents 全量登记表。

官方文档：https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/event-emit.html

这里把「Intents 位 → 事件类型 → 中文名/分类/能否回复」固化下来，全平台共用：
- 网关连线的 intents 计算；
- 回调与 WS 两条通道共用的场景判定；
- 后台让用户勾选订阅哪些事件；
- 插件与在线函数按 ``event_type`` 做路由。

**注意**：Intents 不是勾了就一定给。基础权限只有 ``GUILDS``、
``PUBLIC_GUILD_MESSAGES``、``GUILD_MEMBERS``；其余要在开放平台申请，
未获权限却订阅了，网关会直接断开连接（报 4014/intent 相关错误）。
所以后台默认只开基础位，其余由用户按自己申请的能力勾。
"""
from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------- Intents 位

INTENT_GUILDS = 1 << 0
INTENT_GUILD_MEMBERS = 1 << 1
INTENT_GUILD_MESSAGES = 1 << 9            # 私域频道全量消息
INTENT_GUILD_MESSAGE_REACTIONS = 1 << 10
INTENT_DIRECT_MESSAGE = 1 << 12
INTENT_OPEN_FORUMS = 1 << 18              # 旧版论坛（已下线，仅保留位）
INTENT_GROUP_MEMBER_EVENT = 1 << 24       # 群成员增减 / 入群申请（2026-08 新增）
INTENT_GROUP_AND_C2C = 1 << 25            # QQ 群 @、群全量消息与单聊，QQ 群机器人核心
INTENT_INTERACTION = 1 << 26              # 按钮/互动
INTENT_MESSAGE_AUDIT = 1 << 27
INTENT_FORUMS = 1 << 28                   # 私域论坛
INTENT_AUDIO_ACTION = 1 << 29
INTENT_PUBLIC_GUILD_MESSAGES = 1 << 30    # 公域频道 @ 机器人

#: 开箱可用的订阅位。
#:
#: 注意 ``GROUP_AND_C2C``（1<<25）是 **QQ 群机器人收消息的前提**：
#: 少了它，网关能连上（online），但一条群消息/单聊都不会推过来。
#: 频道那几位一起带上不影响群聊，保留是为了同一套配置能覆盖频道场景。
#:
#: ``GROUP_MEMBER_EVENT``（1<<24）需要机器人是群管理员，属受限位，
#: 不放进默认值，等用户在「事件订阅」里显式勾选。
DEFAULT_INTENTS = (
    INTENT_GROUP_AND_C2C
    | INTENT_INTERACTION
    | INTENT_GUILDS
    | INTENT_PUBLIC_GUILD_MESSAGES
    | INTENT_GUILD_MEMBERS
)

#: 界面上可勾选的能力名 → 位。key 同时用于 API 入参与存储。
INTENT_FLAGS: dict[str, int] = {
    "guilds": INTENT_GUILDS,
    "guild_members": INTENT_GUILD_MEMBERS,
    "guild_messages": INTENT_GUILD_MESSAGES,
    "guild_message_reactions": INTENT_GUILD_MESSAGE_REACTIONS,
    "direct_message": INTENT_DIRECT_MESSAGE,
    "group_member_event": INTENT_GROUP_MEMBER_EVENT,
    "group_and_c2c": INTENT_GROUP_AND_C2C,
    "interaction": INTENT_INTERACTION,
    "message_audit": INTENT_MESSAGE_AUDIT,
    "forums": INTENT_FORUMS,
    "audio_action": INTENT_AUDIO_ACTION,
    "public_guild_messages": INTENT_PUBLIC_GUILD_MESSAGES,
}

INTENT_LABELS: dict[str, str] = {
    "guilds": "频道基础事件（增删改）",
    "guild_members": "频道成员变动",
    "guild_messages": "频道全量消息（私域）",
    "guild_message_reactions": "频道表情表态",
    "direct_message": "频道私信",
    "group_member_event": "群成员增减与入群申请（需群管理员）",
    "group_and_c2c": "群消息与单聊（QQ 群机器人必需）",
    "interaction": "按钮互动事件",
    "message_audit": "消息审核结果",
    "forums": "论坛事件（私域）",
    "audio_action": "语音频道上麦/下麦",
    "public_guild_messages": "公域频道 @ 机器人",
}

#: 需要申请才能用的位，后台提示用
PRIVILEGED_INTENTS = {
    INTENT_GUILD_MESSAGES,
    INTENT_GUILD_MESSAGE_REACTIONS,
    INTENT_DIRECT_MESSAGE,
    INTENT_GROUP_MEMBER_EVENT,
    INTENT_GROUP_AND_C2C,
    INTENT_INTERACTION,
    INTENT_MESSAGE_AUDIT,
    INTENT_FORUMS,
    INTENT_AUDIO_ACTION,
}


# ---------------------------------------------------------------- 事件规格


@dataclass(frozen=True)
class EventSpec:
    type: str
    intent: int
    name: str
    category: str
    scene: str
    replyable: bool
    desc: str = ""


_M = "message"
_SYS = "system"

EVENT_SPECS: dict[str, EventSpec] = {}


def _add(spec: EventSpec) -> None:
    EVENT_SPECS[spec.type] = spec


# --- 系统事件（不是业务事件，但会出现在两条通道上）
_add(EventSpec("READY", 0, "连接就绪", _SYS, "system", False, "网关鉴权成功，返回 session_id"))
_add(EventSpec("RESUMED", 0, "会话恢复", _SYS, "system", False, "重连后补齐事件完毕"))

# --- GUILDS (1<<0)
_add(EventSpec("GUILD_CREATE", INTENT_GUILDS, "机器人加入频道", "guild", "channel", False))
_add(EventSpec("GUILD_UPDATE", INTENT_GUILDS, "频道资料变更", "guild", "channel", False))
_add(EventSpec("GUILD_DELETE", INTENT_GUILDS, "机器人退出频道", "guild", "channel", False))
_add(EventSpec("CHANNEL_CREATE", INTENT_GUILDS, "子频道创建", "channel", "channel", False))
_add(EventSpec("CHANNEL_UPDATE", INTENT_GUILDS, "子频道更新", "channel", "channel", False))
_add(EventSpec("CHANNEL_DELETE", INTENT_GUILDS, "子频道删除", "channel", "channel", False))

# --- GUILD_MEMBERS (1<<1)
_add(EventSpec("GUILD_MEMBER_ADD", INTENT_GUILD_MEMBERS, "频道成员加入", "member", "channel", False))
_add(EventSpec("GUILD_MEMBER_UPDATE", INTENT_GUILD_MEMBERS, "频道成员资料变更", "member", "channel", False))
_add(EventSpec("GUILD_MEMBER_REMOVE", INTENT_GUILD_MEMBERS, "频道成员移出", "member", "channel", False))

# --- GUILD_MESSAGES (1<<9) 私域
_add(EventSpec("MESSAGE_CREATE", INTENT_GUILD_MESSAGES, "频道消息（全量）", _M, "channel", True))
_add(EventSpec("MESSAGE_DELETE", INTENT_GUILD_MESSAGES, "频道消息撤回", _M, "channel", False))

# --- GUILD_MESSAGE_REACTIONS (1<<10)
_add(EventSpec("MESSAGE_REACTION_ADD", INTENT_GUILD_MESSAGE_REACTIONS, "添加表情表态", "reaction", "channel", False))
_add(EventSpec("MESSAGE_REACTION_REMOVE", INTENT_GUILD_MESSAGE_REACTIONS, "删除表情表态", "reaction", "channel", False))

# --- DIRECT_MESSAGE (1<<12)
_add(EventSpec("DIRECT_MESSAGE_CREATE", INTENT_DIRECT_MESSAGE, "频道私信", _M, "channel", True))
_add(EventSpec("DIRECT_MESSAGE_DELETE", INTENT_DIRECT_MESSAGE, "频道私信撤回", _M, "channel", False))

# --- GROUP_AND_C2C_EVENT (1<<25)
_add(EventSpec("GROUP_AT_MESSAGE_CREATE", INTENT_GROUP_AND_C2C, "群里 @ 机器人", _M, "group", True))
_add(EventSpec("GROUP_MESSAGE_CREATE", INTENT_GROUP_AND_C2C, "群内全量消息", _M, "group", True,
               "需要开放平台开启群全量消息能力，否则只收到 @ 消息"))
_add(EventSpec("C2C_MESSAGE_CREATE", INTENT_GROUP_AND_C2C, "用户单聊机器人", _M, "c2c", True))
_add(EventSpec("GROUP_ADD_ROBOT", INTENT_GROUP_AND_C2C, "机器人被拉进群", "group_life", "group", False))
_add(EventSpec("GROUP_DEL_ROBOT", INTENT_GROUP_AND_C2C, "机器人被移出群", "group_life", "group", False))
_add(EventSpec("GROUP_MSG_REJECT", INTENT_GROUP_AND_C2C, "群管关闭主动消息", "group_life", "group", False))
_add(EventSpec("GROUP_MSG_RECEIVE", INTENT_GROUP_AND_C2C, "群管开启主动消息", "group_life", "group", False))
_add(EventSpec("FRIEND_ADD", INTENT_GROUP_AND_C2C, "用户添加机器人", "friend", "c2c", False))
_add(EventSpec("FRIEND_DEL", INTENT_GROUP_AND_C2C, "用户删除机器人", "friend", "c2c", False))
_add(EventSpec("C2C_MSG_REJECT", INTENT_GROUP_AND_C2C, "用户关闭主动消息", "friend", "c2c", False))
_add(EventSpec("C2C_MSG_RECEIVE", INTENT_GROUP_AND_C2C, "用户开启主动消息", "friend", "c2c", False))

# --- GROUP_MEMBER_EVENT (1<<24)：2026-08 新增，仅在机器人是群管理员时下发
_add(EventSpec("GROUP_MEMBER_ADD", INTENT_GROUP_MEMBER_EVENT, "群成员加入", "group_member", "group", False))
_add(EventSpec("GROUP_MEMBER_REMOVE", INTENT_GROUP_MEMBER_EVENT, "群成员退出", "group_member", "group", False))
_add(EventSpec("GROUP_JOIN_REQUEST", INTENT_GROUP_MEMBER_EVENT, "用户申请加群", "group_member", "group", False,
               "需机器人是群管理员；可用入群审批接口直接通过/拒绝"))

# --- INTERACTION (1<<26)
_add(EventSpec(
    "INTERACTION_CREATE", INTENT_INTERACTION, "互动事件（按钮/菜单/反馈/授权）",
    "interaction", "group", False,
    "type=11 按钮、12 快捷菜单需在 3 秒内 PUT /interactions/{id} 回应；"
    "13 消息反馈、14 清空会话、15 故事集、16 切换模型、18/19 主动消息授权无需回应",
))

# --- MESSAGE_AUDIT (1<<27)
_add(EventSpec("MESSAGE_AUDIT_PASS", INTENT_MESSAGE_AUDIT, "消息审核通过", "audit", "group", False))
_add(EventSpec("MESSAGE_AUDIT_REJECT", INTENT_MESSAGE_AUDIT, "消息审核不通过", "audit", "group", False))

# --- FORUMS (1<<28) 私域
_add(EventSpec("FORUM_THREAD_CREATE", INTENT_FORUMS, "论坛主题创建", "forum", "channel", False))
_add(EventSpec("FORUM_THREAD_UPDATE", INTENT_FORUMS, "论坛主题更新", "forum", "channel", False))
_add(EventSpec("FORUM_THREAD_DELETE", INTENT_FORUMS, "论坛主题删除", "forum", "channel", False))
_add(EventSpec("FORUM_POST_CREATE", INTENT_FORUMS, "论坛帖子创建", "forum", "channel", False))
_add(EventSpec("FORUM_POST_DELETE", INTENT_FORUMS, "论坛帖子删除", "forum", "channel", False))
_add(EventSpec("FORUM_REPLY_CREATE", INTENT_FORUMS, "论坛评论创建", "forum", "channel", False))
_add(EventSpec("FORUM_REPLY_DELETE", INTENT_FORUMS, "论坛评论删除", "forum", "channel", False))
_add(EventSpec("FORUM_PUBLISH_AUDIT_RESULT", INTENT_FORUMS, "论坛发帖审核结果", "forum", "channel", False))

# --- AUDIO_ACTION (1<<29)
_add(EventSpec("AUDIO_START", INTENT_AUDIO_ACTION, "音频开始播放", "audio", "channel", False))
_add(EventSpec("AUDIO_FINISH", INTENT_AUDIO_ACTION, "音频播放结束", "audio", "channel", False))
_add(EventSpec("AUDIO_ON_MIC", INTENT_AUDIO_ACTION, "上麦", "audio", "channel", False))
_add(EventSpec("AUDIO_OFF_MIC", INTENT_AUDIO_ACTION, "下麦", "audio", "channel", False))

# --- PUBLIC_GUILD_MESSAGES (1<<30)
_add(EventSpec("AT_MESSAGE_CREATE", INTENT_PUBLIC_GUILD_MESSAGES, "频道里 @ 机器人", _M, "channel", True))
_add(EventSpec("PUBLIC_MESSAGE_DELETE", INTENT_PUBLIC_GUILD_MESSAGES, "公域频道消息删除", _M, "channel", False))


# ---------------------------------------------------------------- 工具函数


def spec_of(event_type: str) -> EventSpec | None:
    return EVENT_SPECS.get(event_type)


def scene_of(event_type: str) -> str:
    spec = EVENT_SPECS.get(event_type)
    if spec is not None:
        return spec.scene
    # 未知事件按前缀猜，避免脏数据
    if event_type.startswith("GROUP_"):
        return "group"
    if event_type.startswith("C2C_") or event_type.startswith("FRIEND_"):
        return "c2c"
    return "channel"


def is_replyable(event_type: str) -> bool:
    spec = EVENT_SPECS.get(event_type)
    return bool(spec and spec.replyable)


def intents_for_types(event_types: list[str]) -> int:
    """用户勾了哪些事件 → 需要哪些 intents 位。"""
    value = 0
    for event_type in event_types:
        spec = EVENT_SPECS.get(event_type)
        if spec and spec.intent:
            value |= spec.intent
    return value or DEFAULT_INTENTS


def types_for_intents(value: int) -> list[str]:
    return [t for t, s in EVENT_SPECS.items() if s.intent and value & s.intent]


def describe_intents(value: int) -> list[str]:
    return [name for name, bit in INTENT_FLAGS.items() if value & bit]


def resolve_intents(names: list[str] | None) -> int:
    """界面上的能力名列表 → intents 位。"""
    if not names:
        return DEFAULT_INTENTS
    value = 0
    for name in names:
        value |= INTENT_FLAGS.get(name, 0)
    return value or DEFAULT_INTENTS


def catalog() -> list[dict]:
    """给前端「事件订阅」页用的完整清单。"""
    return [
        {
            "type": s.type,
            "name": s.name,
            "category": s.category,
            "scene": s.scene,
            "replyable": s.replyable,
            "desc": s.desc,
            "intent": s.intent,
            "intent_name": next(
                (k for k, v in INTENT_FLAGS.items() if v == s.intent), ""
            ),
            "privileged": s.intent in PRIVILEGED_INTENTS,
        }
        for s in sorted(EVENT_SPECS.values(), key=lambda x: (x.category, x.type))
    ]
