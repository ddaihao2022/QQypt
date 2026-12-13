"""插件上下文：机器人信息、插件配置、日志。

日志写到 stderr —— 平台会把插件 stderr 收进「插件控制台」，
所以 ``ctx.log("...")`` 是调试插件的唯一正确姿势（stdout 是协议通道，不能碰）。
"""
from __future__ import annotations

import sys
from typing import Any


def log(message: object, level: str = "info") -> None:
    """往平台的插件控制台输出一行日志。"""
    text = str(message)
    print(f"[{level}] {text}", file=sys.stderr, flush=True)


class Config:
    """插件配置（用户在平台里填的 JSON），带默认值与类型转换。

        ctx.config.get("prefix", "你说：")          # str
        ctx.config.get("uppercase", False)          # 保持原类型
        ctx.config.get("limit", 10, type=int)       # 转成 int
        ctx.config.get("enable", True, type=bool)   # "true"/"1" 都认
    """

    def __init__(self, data: dict | None = None):
        self._data: dict = data if isinstance(data, dict) else {}

    def get(self, key: str, default: Any = None, type: type | None = None) -> Any:
        if key not in self._data or self._data[key] is None:
            return default
        value = self._data[key]
        if type is None:
            return value
        try:
            if type is bool:
                if isinstance(value, str):
                    return value.strip().lower() in ("1", "true", "yes", "y", "on")
                return bool(value)
            return type(value)
        except (TypeError, ValueError):
            return default

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def __repr__(self) -> str:
        return f"Config({self._data!r})"

    def to_dict(self) -> dict:
        return dict(self._data)


class Context:
    """一次调用的上下文。"""

    def __init__(
        self,
        request_id: str = "",
        bot: dict | None = None,
        config: dict | None = None,
    ):
        self.id = request_id
        #: {"appid": "...", "name": "...", "id": 1}
        self.bot: dict = bot if isinstance(bot, dict) else {}
        self.config = Config(config)

    @property
    def appid(self) -> str:
        return str(self.bot.get("appid") or "")

    @property
    def bot_name(self) -> str:
        return str(self.bot.get("name") or "")

    def log(self, message: object, level: str = "info") -> None:
        log(message, level)
