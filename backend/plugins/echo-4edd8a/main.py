import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    cfg = req.get('config') or {}
    content = (req.get('event') or {}).get('content', '')
    reply = {'id': req.get('id'), 'reply': {'kind': 'text', 'content': cfg.get('prefix', '') + content}}
    sys.stdout.write(json.dumps(reply, ensure_ascii=False) + '\n')
    sys.stdout.flush()
