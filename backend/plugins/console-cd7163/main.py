import json, sys

# 启动时往 stderr 打一行，控制台应该能看到
print("[console-test] 插件已启动", file=sys.stderr)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    event = req.get("event") or {}
    content = event.get("content", "")
    print(f"[console-test] 收到 {content}", file=sys.stderr)
    reply = {"kind": "text", "content": "echo: " + content}
    sys.stdout.write(json.dumps({"id": req.get("id"), "reply": reply}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
