"""回复构造器：把「回什么」写成一行。

平台认的 reply 结构（插件返回值的 ``reply`` 字段）：

    {"kind": "text",     "content": "..."}
    {"kind": "markdown", "markdown": {"content": "..."}, "keyboard": {...}}
    {"kind": "card",     "card": {...}}
    {"kind": "ark",      "ark": {...}}
    {"kind": "media",    "media": {...}, "content": "附带文字"}

返回 ``None`` 表示「这条我不处理」，平台会交给下一个插件 / 下一层管线。
"""
from __future__ import annotations

from typing import Any


def text(content: str) -> dict:
    """纯文本。"""
    return {"kind": "text", "content": "" if content is None else str(content)}


def markdown(content: str | dict, keyboard: dict | None = None) -> dict:
    """Markdown。

    ``content`` 可以直接给 Markdown 字符串，也可以给完整结构
    （想自己控 ``custom_template_id`` 这类字段时）。
    """
    payload: dict[str, Any] = {
        "kind": "markdown",
        "markdown": content if isinstance(content, dict) else {"content": str(content)},
    }
    if keyboard is not None:
        payload["keyboard"] = keyboard
    return payload


def card(card_dict: dict) -> dict:
    """卡片消息（msg_type=8）。结构见 QQ 开放平台的卡片文档。"""
    return {"kind": "card", "card": card_dict}


def ark(ark_dict: dict) -> dict:
    """ARK 模板消息（主要用于频道场景）。"""
    return {"kind": "ark", "ark": ark_dict}


def media(file_info: dict, content: str = "") -> dict:
    """富媒体（图片/语音/视频/文件）。

    ``file_info`` 是平台或 QQ 给的媒体结构，例如
    ``{"file_uuid": "...", "file_info": "..."}``。
    """
    return {"kind": "media", "media": file_info, "content": content}


# ---------------------------------------------------------------- 键盘与按钮


def button(
    label: str,
    data: str = "",
    *,
    button_id: str = "1",
    visited_label: str | None = None,
    style: int = 1,
    action_type: int = 2,
    permission_type: int = 2,
    unsupported_tip: str = "当前版本暂不支持",
    enter: bool = True,
) -> dict:
    """构造一个按钮。

    ``action_type``：0 跳转 URL、1 回传数据、2 指令（点了等于发了 ``data``）。
    最常用的是 2 —— 用户点按钮就等于在群里发了 ``data`` 这段文字。
    """
    return {
        "id": button_id,
        "render_data": {
            "label": label,
            "visited_label": visited_label or label,
            "style": style,
        },
        "action": {
            "type": action_type,
            "permission": {"type": permission_type},
            "data": data,
            "unsupported_tip": unsupported_tip,
            "enter": enter,
        },
    }


def keyboard(*rows: Any, wrap: bool = True) -> dict:
    """把若干行按钮组装成键盘。

        keyboard([button("签到", "/签到"), button("帮助", "/help")])

    也可以一次给多行：``keyboard([b1], [b2, b3])``。

    ``wrap=True`` 会包成 QQ 要的 ``{"content": {"rows": [...]}}``；
    如果你的 QQ 版本要扁平结构，传 ``wrap=False``。
    """
    built: list[dict] = []
    for row in rows:
        if isinstance(row, dict):
            built.append({"buttons": [row]})
        elif isinstance(row, (list, tuple)):
            built.append({"buttons": list(row)})
        else:
            raise TypeError(f"keyboard 的每一行必须是 button dict 或它们的列表，收到 {type(row)!r}")
    return {"content": {"rows": built}} if wrap else {"rows": built}
