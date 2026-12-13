"""示例：不启动平台，直接测插件的处理器。

平台内部就是这么测插件的（见 backend/tests/sdk_test.py），
你可以照这个思路给自己的插件写单测，不用每次都上传一遍。

    python test_example.py
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 找到 SDK 目录，让 `from ypt_plugin import ...` 能工作。
# 两种布局都要认：
#   打包后（plugin-sdk-starter/）：examples/demo-sdk → ../../sdk
#   平台内（backend/plugins/demo-sdk）：→ ../../sdk/python
for _cand in (HERE.parent.parent / "sdk", HERE.parent.parent / "sdk" / "python"):
    if (_cand / "ypt_plugin").is_dir():
        sys.path.insert(0, str(_cand))
        break


def load_app():
    """把同目录的 main.py 当模块加载，拿到 app 对象。"""
    spec = importlib.util.spec_from_file_location("my_plugin_main", HERE / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # 注意：main.py 里 app.run() 在 __main__ 保护内，不会执行
    return module.app


def call(app, content, event_type="GROUP_AT_MESSAGE_CREATE", config=None):
    """构造一条平台会发来的 payload，喂给插件。"""
    return app.handle(
        {
            "id": "test-1",
            "type": "message",
            "bot": {"appid": "1020000000", "name": "测试机器人", "id": 1},
            "config": config or {},
            "event": {
                "content": content,
                "scene": "group",
                "event_type": event_type,
                "author": "小明",
                "msg_id": "MSG_1",
                "group_openid": "GROUP_1",
            },
        }
    )


def main():
    app = load_app()
    passed = 0
    failed = 0

    def check(name, cond, extra=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  [PASS] {name}")
        else:
            failed += 1
            print(f"  [FAIL] {name} {extra}")

    r = call(app, "/ping")
    check("/ping 回 pong", r and r.get("content") == "pong", r)

    r = call(app, "/echo 你好")
    check("/echo 原样返回", r and "你好" in r.get("content", ""), r)

    r = call(app, "/help")
    check("/help 是 markdown", r and r.get("kind") == "markdown", r)

    r = call(app, "今天天气怎么样")
    check("关键词命中", r and "天气" in str(r), r)

    r = call(app, "完全无关的话")
    check("未命中返回 None", r is None, r)

    r = call(app, "", event_type="TEST")
    check("控制台测试有回复", r is not None, r)

    print(f"\n通过 {passed}，失败 {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
