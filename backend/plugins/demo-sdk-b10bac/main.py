"""SDK 示例插件 —— 一个把 ypt_plugin 各种能力都用一遍的可复制模板。

平台已经把 SDK 放进插件的 PYTHONPATH，所以这里直接 import 就行，不用安装。

打包上传时把这个目录压成 zip 即可（根目录要有 manifest.json 和 main.py）。
"""
import asyncio

from ypt_plugin import Plugin, button, card, keyboard, markdown, text

app = Plugin(name="SDK 示例插件", version="1.0.0")


# ---------------------------------------------------------------- 命令


@app.on_command("/ping")
def ping(msg, ctx):
    """最简单的存活检查。"""
    return text("pong")


@app.on_command("/help", "/帮助")
def help_command(msg, ctx):
    """Markdown + 键盘：把可用命令做成按钮，点一下就发出对应指令。"""
    greeting = ctx.config.get("greeting", "你好")
    content = (
        f"## {greeting}，我是 {ctx.bot_name or '机器人'}\n"
        f"- `/ping` 存活检查\n"
        f"- `/echo 内容` 原样返回\n"
        f"- `/card` 卡片消息示例\n"
        f"- `/config` 看当前配置\n"
        f"- `/slow` 异步处理示例"
    )
    kb = keyboard(
        [button("Ping", "/ping", button_id="1"), button("回声", "/echo 测试", button_id="2")],
        [button("卡片", "/card", button_id="3"), button("配置", "/config", button_id="4")],
    )
    return markdown(content, keyboard=kb)


@app.on_command("/echo")
def echo(msg, ctx):
    """读取参数（命令后面的部分）。"""
    payload = msg.args_after("/echo")
    if not payload:
        return text("用法：/echo 你要说的话")

    limit = ctx.config.get("max_echo", 200, type=int)
    if len(payload) > limit:
        payload = payload[:limit] + "…（已截断）"

    ctx.log(f"回声 {len(payload)} 字")  # 会出现在平台的插件控制台
    return text(payload)


@app.on_command("/config")
def show_config(msg, ctx):
    """演示配置读取与类型转换。"""
    lines = [
        f"greeting = {ctx.config.get('greeting', '你好')!r}",
        f"uppercase = {ctx.config.get('uppercase', False, type=bool)}",
        f"max_echo = {ctx.config.get('max_echo', 200, type=int)}",
        f"场景 = {msg.scene}，事件 = {msg.event_type}，发送者 = {msg.author}",
    ]
    return text("\n".join(lines))


@app.on_command("/card")
def card_demo(msg, ctx):
    """卡片消息示例（群里需要有卡片权限，普通用户测试可能被 QQ 拒绝，属正常）。"""
    return card(
        {
            "type": "template",
            "data": {
                "template_id": "demo",
                "fields": [
                    {"name": "标题", "value": "这是一张卡片"},
                    {"name": "说明", "value": "结构按 QQ 卡片文档来，这里只是占位示例"},
                ],
            },
        }
    )


@app.on_command("/slow")
async def slow(msg, ctx):
    """异步处理器：SDK 会自动 await（别 sleep 太久，平台有 30 秒超时）。"""
    await asyncio.sleep(0.2)
    return text("异步处理器执行完毕")


@app.on_command("/boom")
def boom(msg, ctx):
    """故意抛异常，看看 on_error 是怎么兜的。"""
    raise RuntimeError("这是一个演示用的异常")


# ---------------------------------------------------------------- 关键词


@app.on_keyword("天气")
def weather(msg, ctx):
    """正文里出现「天气」就触发。"""
    return text(f"{msg.author or '你'} 提到天气了 —— 这里可以接你自己的天气 API")


# ---------------------------------------------------------------- 兜底与异常


@app.on_test
def on_test(msg, ctx):
    """平台插件控制台点「发测试消息」时走这里。"""
    ctx.log("收到控制台测试请求")
    return text(
        f"SDK 示例插件工作正常\n"
        f"appid={ctx.appid or '未提供'}\n"
        f"随机 id={ctx.id[:8]}\n"
        f"配置项={len(ctx.config.to_dict())} 个"
    )


@app.on_error
def on_error(exc, msg, ctx):
    """任何处理器抛异常都会到这里，返回的内容会当作回复。"""
    ctx.log(f"捕获异常：{exc!r}", level="error")
    return text("插件出了点问题，已经记录日志了")


if __name__ == "__main__":
    app.run()
