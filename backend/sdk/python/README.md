# 插件开发 SDK

给 [QQ 机器人分发平台](../README.md) 写插件用的 Python SDK。零依赖，只用标准库。

## 为什么有这个东西

平台的插件是「子进程 + stdio 行分隔 JSON」协议。手写要自己处理读循环、序列化、异常兜底、
日志不能污染 stdout……这些跟你真正想写的业务逻辑没关系。SDK 把它们包掉了：

```python
from ypt_plugin import Plugin, text

app = Plugin()

@app.on_command("/ping")
def ping(msg, ctx):
    return text("pong")

app.run()
```

就这四行，已经是一个能跑的命令插件。

## 用法

**平台内开发**：什么都不用装。平台启动插件进程时会把 SDK 挂进 `PYTHONPATH`，
插件里直接 `from ypt_plugin import Plugin` 就能用。

**本地开发/跑测试**：

```bash
cd backend/sdk/python
pip install -e .
```

## 文档

完整文档（协议、manifest 字段、全部处理器、回复类型、调试、坑）见
**[docs/PLUGIN_SDK.md](../../../docs/PLUGIN_SDK.md)**。

示例插件见 **[backend/plugins/demo-sdk](../../plugins/demo-sdk)**，把它压成 zip 上传即可。

## 版本

1.0.0 —— 与平台协议 1.0 对应（`{"id","reply"}` 一问一答）。
