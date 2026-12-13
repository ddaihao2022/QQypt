# QQ 机器人插件开发包

写一个 QQ 机器人插件，从看到这份文档到跑起来大约 5 分钟。

## 你能得到什么

- 一套 SDK，把"子进程 + stdio JSON 协议"的样板代码全省掉
- 一份完整文档（协议、manifest 字段、回复类型、调试、坑）
- 两个可直接改的示例插件
- 平台的插件控制台：实时看日志、手动触发、重启

## 三步跑起来

### 1. 复制示例

把 `examples/demo-sdk` 复制成你自己的目录，改 `manifest.json` 里的 `id` 和 `name`。

```
my-plugin/
├── manifest.json
└── main.py
```

### 2. 写你的逻辑

```python
from ypt_plugin import Plugin, text, markdown, keyboard, button

app = Plugin(name="我的插件")

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

@app.on_keyword("天气")
def weather(msg, ctx):
    return markdown(f"### {msg.author} 想知道天气\n这里接你自己的 API")

if __name__ == "__main__":
    app.run()
```

### 3. 上传安装

把 `manifest.json` 和 `main.py`（**不要**把文件夹本身）压成 zip →
平台「插件 → 我的插件 → 上传」→ 安装到机器人 → 「插件控制台」点**发测试消息**。

看到回复就说明通了。

## SDK 在哪个包

```
sdk/python/ypt_plugin/     # 平台内开发不需要安装，平台会把这里挂进 PYTHONPATH
```

本地想装：

```bash
cd sdk/python && pip install -e .
```

## 常用能力速查

| 想要 | 写法 |
|---|---|
| 命令 | `@app.on_command("/ping")` |
| 关键词 | `@app.on_keyword("天气")` |
| 按事件类型 | `@app.on_event("C2C_MESSAGE_CREATE")` |
| 兜底 | `@app.on_message` |
| 异常兜底 | `@app.on_error`，参数 `(exc, msg, ctx)` |
| 平台控制台测试 | `@app.on_test` |
| 纯文本 | `text("...")` |
| Markdown | `markdown("## 标题")` |
| 卡片 | `card({...})` |
| 带按钮 | `markdown("...", keyboard=keyboard([button("签到", "/签到")]))` |
| 读配置 | `ctx.config.get("limit", 10, type=int)` |
| 打日志 | `ctx.log("...")` |
| 不处理这条 | `return None` |

## 三条必须知道的规则

1. **不要 `print()`** —— stdout 是协议通道，非 JSON 输出会被平台丢弃。日志一律用 `ctx.log()`。
2. **一次只能回一条** —— 插件是收到消息时回一条，不能主动推送。
3. **30 秒超时** —— 超时进程会被杀并重启，慢操作请异步或拆分。

更多见 `PLUGIN_SDK.md`。

## 上架

上传后进入待审核状态，审核通过即在插件市场上架，用户可安装。

- 免费插件：直接安装
- 付费插件：设置价格，作者按平台分成比例获得收入

## 反馈

跑不通、文档看不懂、想要某个能力：直接说，附上插件控制台里的日志。
