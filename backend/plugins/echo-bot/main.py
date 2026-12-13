"""回声助手 —— 最小可用的 QQ 机器人插件示例。

协议：从 stdin 逐行读 JSON 请求，往 stdout 写一行 JSON 响应。

    读：{"id": "...", "type": "message", "bot": {...}, "config": {...},
         "event": {"content": "用户说的话", "scene": "group", ...}}
    写：{"id": "...", "reply": {"kind": "text", "content": "回复内容"}}
        或 {"id": "...", "reply": null}   # 这条不处理，交给下一个插件

要点：
- stdout 只输出协议行，调试信息走 stderr，否则会污染协议；
- 每写一行都要 flush，平台是阻塞读的；
- 别在这里 sleep 太久，平台有超时（默认 30 秒），超时会杀进程。
"""
import json
import sys


def build_reply(text: str, config: dict) -> str | None:
    content = (text or "").strip()
    lower = content.lower()

    if lower.startswith("/ping"):
        return "pong"

    prefix = config.get("prefix", "你说：")

    if lower.startswith("/echo"):
        payload = content[5:].strip()
        return f"{prefix}{payload}" if payload else f"{prefix}（空）"

    if content.startswith("/复述"):
        payload = content[3:].strip()
        return f"{prefix}{payload}" if payload else f"{prefix}（空）"

    if "复读" in content:
        return f"{prefix}{content}"

    return None  # 不归我管


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            print(f"[echo-bot] 请求不是合法 JSON：{exc}", file=sys.stderr)
            continue

        event = request.get("event") or {}
        config = request.get("config") or {}
        text = event.get("content", "")

        content = build_reply(text, config)
        if content and config.get("uppercase"):
            content = content.upper()

        response = {
            "id": request.get("id"),
            "reply": {"kind": "text", "content": content} if content else None,
        }
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
