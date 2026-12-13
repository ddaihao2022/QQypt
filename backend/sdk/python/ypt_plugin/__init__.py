"""ypt_plugin —— QQ 机器人分发平台的插件 SDK。

用它可以少写一半样板代码：

    from ypt_plugin import Plugin, text, markdown

    app = Plugin()

    @app.on_command("/ping")
    def ping(msg, ctx):
        return text("pong")

    @app.on_keyword("天气")
    def weather(msg, ctx):
        return text(f"{msg.author} 想知道天气？")

    app.run()

平台已经把这个包放进了插件的 ``PYTHONPATH``，所以插件里直接 import 就能用，
不需要 pip 安装。自己本地开发时也可以 ``pip install -e sdk/python``。
"""
from .context import Config, Context, log
from .message import Message
from .plugin import Plugin
from .reply import ark, button, card, keyboard, markdown, media, text

__version__ = "1.0.0"

__all__ = [
    "Plugin",
    "Message",
    "Context",
    "Config",
    "log",
    "text",
    "markdown",
    "card",
    "ark",
    "media",
    "keyboard",
    "button",
    "__version__",
]
