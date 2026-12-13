# 插件开发文档

平台插件 = **一个目录里的 `manifest.json` + 代码**，压成 zip 上传就能用。

- 想先跑起来：看 [五分钟上手](#五分钟上手)
- 想看 SDK 全部能力：看 [SDK 参考](#sdk-参考)
- 用别的语言写：看 [协议原文](#协议原文非-python-语言照这个实现)
- 上架前自查：看 [发布检查表](#发布检查表)

---

## 五分钟上手

### 1. 目录结构

```
my-plugin/
├── manifest.json      # 必需
└── main.py            # 入口，名字由 manifest.entry 决定
```

### 2. manifest.json

```json
{
  "id": "my-plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "runtime": "process",
  "entry": "main.py",
  "description": "一句话说明这个插件干什么",
  "triggers": {
    "commands": ["/hello"],
    "keywords": ["你好"],
    "category": "tool"
  },
  "config_schema": {
    "type": "object",
    "properties": {
      "prefix": {
        "type": "string",
        "title": "回复前缀",
        "default": "你说："
      }
    }
  }
}
```

### 3. main.py

```python
from ypt_plugin import Plugin, text

app = Plugin(name="我的插件")

@app.on_command("/hello")
def hello(msg, ctx):
    prefix = ctx.config.get("prefix", "你说：")
    return text(f"{prefix}你好，{msg.author}")

if __name__ == "__main__":
    app.run()
```

### 4. 上传与安装

把 `my-plugin/` 里的**内容**压成 zip（manifest.json 和 main.py 要在 zip 根目录，不是包一层文件夹），
然后在平台「插件 → 我的插件 → 上传」→ 安装到机器人 → 在「插件控制台」点**发测试消息**验证。

---

## SDK 参考

### 处理器装饰器

| 装饰器 | 触发条件 | 优先级 |
|---|---|---|
| `@app.on_command("/ping", "/p")` | 正文以这些前缀开头（大小写不敏感） | 1 |
| `@app.on_keyword("天气", "气温")` | 正文包含任一词 | 2 |
| `@app.on_event("C2C_MESSAGE_CREATE")` | 按 QQ 事件类型 | 3 |
| `@app.on_test` | 平台控制台点「发测试消息」 | 4 |
| `@app.on_message` | 所有消息（兜底） | 5 |
| `@app.on_error` | 任何处理器抛异常时 | — |

同优先级下**先注册的胜出**。处理器签名统一是 `(msg, ctx)`，可以同步也可以 `async def`。

返回值：

| 返回 | 含义 |
|---|---|
| `text("...")` 等回复对象 | 用这条回复 |
| `"字符串"` | 等价于 `text("字符串")` |
| `None` | **这条我不处理**，交给下一个插件 / 下一层管线 |

### 回复构造器

```python
from ypt_plugin import text, markdown, card, ark, media, keyboard, button

text("纯文本")

markdown("## 标题\n正文")                       # 自动包成 {"content": "..."}
markdown({"content": "x", "custom_template_id": "1"})   # 想自己控字段就传 dict
markdown("...", keyboard=keyboard([button("签到", "/签到")]))

card({"type": "template", "data": {...}})       # 卡片消息，结构按 QQ 卡片文档
ark({...})                                      # ARK 模板（主要频道用）
media({"file_uuid": "..."}, content="看图")      # 富媒体 + 附带文字

keyboard(
    [button("签到", "/签到"), button("帮助", "/help")],
    [button("查询", "/query")],
)
```

`button(label, data)` 里 `data` 是**点了之后等于发出的那句话**（action type 2）。
跳转链接用 `button("官网", "https://...", action_type=0)`。

### Message

```python
msg.content            # 原始正文
msg.text               # 去首尾空白
msg.scene              # group / c2c / channel
msg.event_type         # GROUP_AT_MESSAGE_CREATE / C2C_MESSAGE_CREATE / ...
msg.author             # 发送者昵称
msg.msg_id             # 消息 id
msg.group_openid       # 群场景有
msg.user_openid        # 单聊场景有

msg.is_group / msg.is_c2c / msg.is_channel / msg.is_test / msg.at_bot()

msg.command()          # ("/echo", "参数部分")
msg.args_after("/echo")# "参数部分"
msg.startswith("/a", "/b")
msg.contains("天气")
```

### Config

用户在平台里填的 JSON，带默认值与类型转换：

```python
ctx.config.get("prefix", "你说：")            # 保持原类型
ctx.config.get("limit", 10, type=int)        # 转 int，转不动就给默认值
ctx.config.get("enable", False, type=bool)   # "true"/"1"/"yes" 都认
ctx.config.to_dict()                          # 全部
```

### 日志

```python
ctx.log("调试信息")            # 进平台「插件控制台」
ctx.log("出错了", level="error")
```

**日志只能走 stderr**（`ctx.log` 内部就是写 stderr）。直接 `print()` 会写进 stdout，
污染协议通道，平台会把这行当成非法响应丢掉——这是最常见的新手问题。

### Context 其它字段

```python
ctx.id          # 本次请求的 uuid
ctx.bot         # {"appid": "...", "name": "...", "id": 1}
ctx.appid       # 快捷取 appid
ctx.bot_name    # 快捷取机器人名
```

### 不用装饰器也行

```python
app = Plugin()

def handle(msg, ctx):
    if msg.startswith("/ping"):
        return text("pong")
    return None

app.handler(handle)   # 等价于 @app.on_message
app.run()
```

---

## manifest 完整字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | ✅ | 全局唯一，建议用 kebab-case |
| `name` | | 展示名，缺省用 id |
| `version` | | 语义化版本，默认 `1.0.0` |
| `runtime` | | `process`（默认）/ `http` / `container`（预留） |
| `entry` | | 入口文件，默认 `main.py`；`.js/.mjs/.cjs` 会用 node 跑 |
| `command` | | 自定义启动命令（数组），给了就忽略 `entry` |
| `endpoint` | | `runtime=http` 时平台 POST 到这个地址 |
| `description` | | 市场里展示 |
| `permissions` | | 声明用到的能力，如 `["message.read","message.send"]` |
| `triggers` | | 见下 |
| `config_schema` | | JSON Schema，平台据此渲染配置表单 |
| `timeout` | | 单次调用超时秒数，默认取平台配置（30） |

### triggers：省掉无谓的进程调用

平台会在**调用插件之前**先按 triggers 过滤一遍。命中任一条件才拉起插件：

| 字段 | 含义 |
|---|---|
| `commands: ["/a","/b"]` | 正文以任一前缀开头 |
| `keywords: ["天气"]` | 正文包含任一词 |
| `all_messages: true` | 全部消息都要 |
| `scenes: ["group"]` | 只处理指定场景 |
| `category` | 市场分类，不参与过滤 |

**什么都没配 = 视为对全部消息感兴趣**（插件自己判断）。配了 commands 但用户发的是别的话，
平台就不会调用你——这能显著减少进程 IPC。

---

## 协议原文（非 Python 语言照这个实现）

### process 模式

平台启动插件进程，**一问一答，一行一个 JSON**。

平台往 stdin 写：

```json
{
  "id": "8f3c...",
  "type": "message",
  "bot": {"appid": "1020xxxx", "name": "我的机器人", "id": 1},
  "config": {"prefix": "你说："},
  "event": {
    "type": "message",
    "scene": "group",
    "event_type": "GROUP_AT_MESSAGE_CREATE",
    "content": "/hello",
    "msg_id": "xxxx",
    "group_openid": "xxxx",
    "user_openid": null,
    "channel_id": null,
    "author": "小明"
  }
}
```

插件往 stdout 写一行（**必须 flush**）：

```json
{"id": "8f3c...", "reply": {"kind": "text", "content": "你好"}}
```

不处理就回：

```json
{"id": "8f3c...", "reply": null}
```

`reply.kind` 支持：`text` / `markdown` / `card` / `ark` / `media`，结构同上面 SDK 的各构造器。
`reply` 也可以直接是字符串（按纯文本处理）。

### http 模式

平台 POST 到 `manifest.endpoint`，body 与上面的 payload 相同，额外带请求头
`X-YPT-Plugin` / `X-YPT-Version`。响应两种都认：

```json
{"reply": {"kind": "text", "content": "你好"}}
```

或直接把 reply 结构作为响应体：

```json
{"kind": "text", "content": "你好"}
```

### 环境变量（process 模式）

| 变量 | 内容 |
|---|---|
| `YPT_PLUGIN_ID` | manifest 里的 id |
| `YPT_PLUGIN_DIR` | 插件目录绝对路径 |
| `YPT_INSTALL_ID` | 安装实例 id |
| `PYTHONPATH` | 已包含平台 SDK 目录 |

---

## 调试

**用插件的「控制台」页面**（插件 → 插件控制台）：

- 黑底终端实时显示插件 stdout/stderr 与系统事件（启动、超时、崩溃、重启）
- 「发测试消息」会走一次真实调用，你能立刻看到 `@app.on_test` 或兜底回复
- 「重启插件」会杀掉子进程重新拉起（改了代码但平台没回收时用）

排查顺序通常是：控制台有没有日志 → 有没有被 triggers 过滤掉 → 处理器返回的是不是 `None`。

---

## 坑与限制

| 限制 | 说明 |
|---|---|
| **不能主动发消息** | 插件是「一问一答」，只能在收到消息时返回一条回复。要主动推送请用平台的定时消息或出站 API |
| **一次只能回一条** | 协议是单 reply。需要多条内容就拼进一条（Markdown 支持换行） |
| **stdout 是协议通道** | 任何 `print()` 都会污染协议，一律用 `ctx.log()` / stderr |
| **30 秒超时** | 超时平台会杀进程并重新拉起。慢操作请异步化或拆分 |
| **闲置 600 秒回收** | 子进程会被回收，下次调用自动重启，插件不要依赖"进程一直活着" |
| **异常不能拖垮管线** | SDK 已兜住处理器异常；但如果你在模块导入阶段就抛异常，插件会起不来 |
| **卡片可能要权限** | 卡片消息在部分场景被 QQ 拒绝，测试时失败属正常，看错误码 |
| **无状态** | 同一进程内可以用模块级变量做缓存，但闲置回收后会丢；需要持久化请用平台提供的配置或自己的存储 |

---

## 发布检查表

- [ ] zip 根目录直接是 `manifest.json` + 入口文件（不要多包一层文件夹）
- [ ] `manifest.id` 全局唯一，改了 id 等于换了个插件
- [ ] `triggers` 配了，别让平台对每条消息都拉起进程
- [ ] `config_schema` 每个字段都有 `title` 和 `default`
- [ ] 插件里没有 `print()`，日志全走 `ctx.log()`
- [ ] 处理器对"不该我管"的消息返回 `None`，不要返回空字符串
- [ ] 在「插件控制台」用发测试消息跑过一次，确认 `on_test` 或兜底回复正常
- [ ] 写一句人话 `description`，市场里会展示

---

## 用 SDK 跑测试（不依赖平台）

SDK 的 `Plugin.handle(payload)` 是纯函数，可以脱离平台直接测：

```python
from ypt_plugin import Plugin, text

app = Plugin()

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

# 直接喂一条 payload
reply = app.handle({
    "id": "test-1",
    "bot": {"appid": "1", "name": "测试"},
    "config": {},
    "event": {"content": "/ping", "scene": "group",
              "event_type": "GROUP_AT_MESSAGE_CREATE", "author": "小明"},
})
assert reply == {"kind": "text", "content": "pong"}
```

平台的 `backend/tests/sdk_test.py` 就是这么测示例插件的，可以直接抄。
