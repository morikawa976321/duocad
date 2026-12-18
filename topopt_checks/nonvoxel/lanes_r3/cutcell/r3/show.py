import sys, json
keys = sys.argv[1].split(",")
for l in sys.stdin:
    l = l.strip()
    if not l.startswith("{"):
        continue
    d = json.loads(l)
    print({k: d.get(k) for k in keys})
