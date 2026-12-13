"""QQ 开放平台错误码解释。

官方明确：**不要用 ``message`` 判断错误类型**（文案随时会变），
要看响应体里的 ``err_code``（新版）或 ``code``（旧版）。
更要注意：很多业务错误 HTTP 仍返回 200，只看状态码会漏判。

这里把高频错误翻译成人话，方便后台直接把原因显示给用户。
"""
from __future__ import annotations

#: 命中这些码说明 access_token 不可用，需要强制刷新
TOKEN_ERROR_CODES = {11241, 11242, 11243, 11244, 11251, 11261, 11275, 100007, 100016}

#: 命中这些码说明是配置/权限问题，重试没用
PERMANENT_CODES = {11253, 11254, 11264, 11265, 610007, 304018}

ERROR_HINTS: dict[int, str] = {
    # token / 凭据
    100001: "请求过于频繁，降低频率后重试",
    100007: "AppID 无效，或机器人被封禁/已删除",
    100016: "AppID 或 AppSecret 不正确，请核对开放平台后台",
    10004: "AppID 对应的机器人不存在",
    11241: "请求缺少 access_token",
    11243: "access_token 校验未通过，请检查凭证",
    11251: "AppID 无法识别",
    11252: "应用权限校验失败，稍后重试一次",
    11253: "该机器人未获得调用此接口的权限，需要先在开放平台申请",
    11254: "该接口已被平台封禁",
    11262: "此接口不支持机器人 Token 调用",
    11265: "机器人已被封禁",
    # 发送消息
    304018: "机器人当前没有连上网关，WebSocket 未在线时无法调用发送接口",
    304019: "@全体成员 次数超限（每个群每天 1 次）",
    304025: "消息被安全策略拦截",
    304026: "回复的 msg_id 不正确",
    304027: "回复的 msg_id 已过期（单聊/群聊 60 分钟，频道 5 分钟）",
    304028: "非 @ 当前用户的消息不允许回复",
    304036: "没有 Markdown 模板的权限",
    304037: "没有发送按钮组件的权限",
    50006: "消息内容为空",
    50045: "不能回复机器人自己产生的消息",
    50046: "该消息不是 @ 机器人的消息",
    50048: "msg_id 不能为空",
    1100100: "消息被限频，稍后再发",
    1100101: "内容涉及敏感词，请修改后重试",
    1100104: "该群已失效或不存在",
    1100301: "调用方不是群成员",
    1100304: "@次数鉴权失败",
    1100330: "被动回复次数已达上限（可递增 msg_seq 或等 60 分钟后）",
    40034005: "回复消息的 msg_id 已过期",
    # 撤回
    306001: "撤回参数错误",
    306002: "消息 ID 错误",
    306004: "没有撤回该消息的权限（只能撤回自己发的，且需在 2 分钟内）",
    306005: "撤回失败，可重试",
    # 富媒体
    304010: "图片转存失败",
    304017: "图片上传失败",
    304020: "文件大小超限",
    304021: "文件下载失败",
    # 群/单聊发送（2026-11 文档「发送群聊消息」错误码表）
    22006: "消息类型与内容不匹配，检查 msg_type 与内容字段",
    304004: "无权限使用该 ARK 模板，请先申请",
    304061: "消息内容无效",
    304064: "订阅消息未授权，需先引导用户授权",
    304080: "文件信息无效，检查 file_info 格式",
    304103: "消息 ID 已过期，不能回复",
    305007: "键盘（按钮）样式参数错误",
    340069: "消息类型无效，检查 msg_type 取值",
    40034004: "富媒体转存失败，重试即可",
    40034006: "消息内容违规",
    40034008: "Markdown 参数有空值",
    40034009: "Markdown 参数里有换行符",
    40034010: "模板参数不能包含 Markdown 语法",
    40034011: "Markdown 内容无效",
    40034024: "msg_id 无效或越权",
    40034025: "event_id 无效",
    40034026: "event_id 已过期，请在收到事件后尽快回复",
    40034027: "该事件不支持回复消息（仅 INTERACTION_CREATE / GROUP_ADD_ROBOT / GROUP_MSG_RECEIVE 可回复）",
    40034029: "内联键盘行数或列数超限",
    40034100: "主动消息超出频控（企业/个人认证 60 条/分，未认证 30 条/分）",
    40034101: "机器人不是该群成员",
    40034105: "主动消息无权限，用户或群管可能关闭了接收",
    40034124: "Markdown 消息参数错误",
    40034127: "无 Markdown 模板权限",
    40034128: "被动回复超时或次数超限",
    40054002: "机器人被禁言",
    40054003: "机器人不是群成员",
    40054005: "消息被去重，同一 msg_id 的 msg_seq 不能重复",
    40054007: "消息长度超限",
    40054010: "内容里不允许发送 URL",
    40054016: "机器人已下线",
    50055001: "消息发送异常，稍后重试",
    50055006: "ARK 消息发送异常，稍后重试",
    # 权限
    11281: "检查机器人管理员身份失败，可重试一次",
    11282: "机器人未被授予该操作的管理员权限，需要群主/管理员授权",
    610007: "机器人不在该频道内",
    1100307: "非白名单应用子频道",
}


def explain(code: int | str | None, fallback: str = "") -> str:
    """把错误码翻译成可读原因；没有收录就返回官方 message。"""
    if code is None:
        return fallback or "未知错误"
    try:
        value = int(code)
    except (TypeError, ValueError):
        return fallback or str(code)
    return ERROR_HINTS.get(value, fallback or f"未收录的错误码 {value}")


def is_token_error(code: int | str | None) -> bool:
    try:
        return int(code) in TOKEN_ERROR_CODES
    except (TypeError, ValueError):
        return False


def is_permanent(code: int | str | None) -> bool:
    try:
        return int(code) in PERMANENT_CODES
    except (TypeError, ValueError):
        return False


def extract_code(payload: dict) -> int | None:
    """兼容新版 ``err_code`` 与旧版 ``code``。"""
    for key in ("err_code", "code"):
        value = payload.get(key)
        if value is None:
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number != 0:
            return number
        return None
    return None
