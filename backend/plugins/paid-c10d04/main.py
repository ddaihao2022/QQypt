import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    sys.stdout.write(json.dumps({'id': req.get('id'), 'reply': None}) + '\n')
    sys.stdout.flush()
