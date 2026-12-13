# 对外发布材料

给社区开发者发的东西分两类：**一个包** + **一段话**。都在这里。

---

## 一、发什么（文件）

```
plugin-sdk-starter-v1.0.0.zip        ← 直接发给开发者
```

解压后：

```
QUICKSTART.md          一页纸，3 步跑起来（开发者最常看的就是这个）
PLUGIN_SDK.md          完整文档：协议、manifest、回复类型、调试、坑
sdk/python/            SDK 源码 + pyproject.toml（可 pip install -e）
examples/demo-sdk/     能力全演示的示例插件（命令/关键词/卡片/异步/异常兜底）
examples/echo-bot/     最小示例，30 行
tests/sdk_test.py      怎么写插件的测试
```

打包命令（内容有改动后重跑）：

```powershell
cd <项目根>
pwsh -File tools/build_sdk_starter.ps1
```

---

## 二、短文案（QQ 群 / 微信群公告，直接粘贴）

> **插件开发包已开放 🎉**
>
> 平台支持自己写插件了。自带 Python SDK，不用装任何东西：
>
> ```
> @app.on_command("/ping")
> def ping(msg, ctx): return text("pong")
> ```
>
> 就这四行，是个能用的命令插件。
>
> 支持：命令、关键词、Markdown、卡片、按钮键盘、读配置、异常兜底。
> 平台有实时日志控制台，`ctx.log()` 直接能看到插件在干什么。
>
> 开发包（含文档 + 两个示例）：<下载地址>
> 写好后在「插件 → 我的插件 → 上传」，审核过了就上架，付费插件按 70% 分成给作者。
>
> 卡住了把控制台日志贴出来，我们看。

---

## 三、长文案（论坛 / 公众号 / 博客）

标题建议：**《给你的 QQ 机器人写插件：4 行代码，5 分钟上线》**

正文：

我们平台开放插件系统了。说的是**真的能写业务逻辑**的那种，不是套模板填空。

### 先说痛点

QQ 官方机器人的接入本身不算难，但你一旦想加"自己的一点逻辑"——查个天气、接自己的数据库、
做个小游戏——就得处理这些东西：

- 起个进程、读 stdin、解析 JSON、写 stdout、别忘了 flush
- 判断这条消息到底该不该我管
- 拼回复结构（纯文本一套、Markdown 一套、卡片又一套结构）
- 处理器抛异常了，别把整个机器人搞挂
- 想看日志，但一 `print()` 协议就废了

这些跟你想写的东西一点关系都没有。

### 现在长这样

```python
from ypt_plugin import Plugin, text, markdown, keyboard, button

app = Plugin(name="我的插件")

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

@app.on_keyword("天气")
def weather(msg, ctx):
    return markdown(
        f"### {msg.author} 想知道天气\n这里接你自己的 API",
        keyboard=keyboard([button("刷新", "天气")]),
    )

@app.on_error
def on_error(exc, msg, ctx):
    ctx.log(f"炸了：{exc!r}", level="error")
    return text("出了点问题，已记录")

app.run()
```

上面这些已经覆盖了：命令 / 关键词 / Markdown / 按钮键盘 / 异常兜底 / 日志。

### 能力清单

| | |
|---|---|
| 处理器 | `on_command`、`on_keyword`、`on_event`、`on_test`、`on_message`、`on_error`，同步或 `async def` |
| 回复 | 纯文本、Markdown、卡片、ARK、富媒体，配 `keyboard` + `button` 构造器 |
| 配置 | 你在平台填 JSON，插件里 `ctx.config.get("limit", 10, type=int)`，自动转类型 |
| 日志 | `ctx.log("...")` 直接进平台的插件控制台，实时看 |
| 消息对象 | `msg.command()` → `("/echo", "参数")`、`msg.args_after()`、`msg.is_group`、`msg.author` |
| 调试 | 控制台可以发测试消息、重启进程、清空日志、看 stderr |

### 三条规则先知道

1. **别 `print()`**。stdout 是协议通道，日志一律 `ctx.log()`。
2. **一次只能回一条**。插件是"收到消息回一条"，不能主动推送。要主动推用平台的定时消息。
3. **30 秒超时**。超时进程会被杀并重启，慢操作请异步化。

### 怎么上线

1. 下载开发包，改 `examples/demo-sdk`
2. 把 `manifest.json` 和入口文件压成 zip（不要多包一层文件夹）
3. 平台「插件 → 我的插件 → 上传」
4. 审核通过后进入插件市场
5. 免费插件用户直接装；付费插件你可以设价格，**作者拿 70%**

### 用别的语言行吗

行。协议很简单：stdin 一行 JSON 进来，stdout 一行 JSON 出去。

```json
{"id": "8f3c...", "reply": {"kind": "text", "content": "你好"}}
```

返回 `"reply": null` 表示"这条我不处理"。manifest 的 `entry` 支持 `.js`，平台会用 node 起。

### 出来聊聊

写的过程中卡住、发现 SDK 少了什么、想要某个能力——直接把插件控制台的日志贴出来。

---

## 四、给开发者的五步（附在包里的 QUICKSTART 里也有）

| 步骤 | 动作 | 注意 |
|---|---|---|
| 1 | 复制 `examples/demo-sdk` 改 id | `manifest.id` 全局唯一，别和别人的撞 |
| 2 | 改 `main.py` | 逻辑写在处理器里，返回 `text()` 之类 |
| 3 | 压 zip | manifest.json 和入口文件要在**根目录** |
| 4 | 上传 + 安装到机器人 | 上传后状态是「待审核」 |
| 5 | 控制台发测试消息 | 看到回复就通了 |

---

## 五、审核标准（对内也用这份）

上架前我们看这几条，开发者最好也知道：

| 项 | 要求 |
|---|---|
| manifest 完整 | 有 `id`、`name`、`version`、`description` |
| triggers 有配 | 别什么都不配，导致平台对每条消息都拉起进程 |
| 不 `print()` | 检查代码里没有裸 `print()` 写协议 |
| 超时可控 | 处理器里没有长时间阻塞（>30s）的同步操作 |
| 不越权 | 不索取与功能无关的用户身份/凭据 |
| 说明清楚 | `description` 能让人看懂这个插件干什么 |
| 无恶意行为 | 不静默外传消息内容、不刷屏、不自我推广滥发 |

---

## 六、FAQ（开发者一定会问）

**Q：能调外部 HTTP API 吗？**
能，插件就是普通子进程，没有网络限制。注意总耗时别超 30 秒。

**Q：能存数据吗？**
进程内的模块级变量可以当缓存，但闲置 600 秒会被回收，重启后丢失。要持久化请接你自己的存储。

**Q：能主动给群里发消息吗？**
不能。协议是一问一答。要主动推送用平台的「定时消息」或出站 API。

**Q：支持 Node / Go / Java 吗？**
manifest 支持 `.js`（平台用 node 起），协议本身与语言无关。SDK 目前只有 Python。

**Q：一次能回多条吗？**
不能。需要多条内容就拼进一条 Markdown。

**Q：插件崩了会影响机器人吗？**
不会。平台把插件跑在独立子进程里，崩溃/超时会被杀掉并自动重启，分发管线继续。

**Q：怎么调试？**
插件控制台：实时 stdout/stderr、发测试消息（走 `@app.on_test`）、重启、清空日志。

**Q：付费插件怎么结算？**
设价格 → 用户购买 → 订单确认后按平台分成比例（默认 70%）自动入账到你的钱包，有流水可查。

---

## 七、一句话版本（用在推文 / 卡片位）

> 给你的 QQ 机器人写插件：`from ypt_plugin import Plugin`，四行代码一个命令插件，自带实时日志控制台。
