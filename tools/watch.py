#!/usr/bin/env python3
"""No-AI watcher: new WhatsApp messages since the last run, routed by plain rules. Prints one event line per message
that belongs to a chat session (`<session>\t<link>\t<time>\t<where>\t<who>\t<type>\t<gist>`); lines it can't decide
go to state/candidates with session "-" (the hourly sweep decides); the rest is dropped.
Pass: a chat in WATCH_CHATS ("session=chat,chat;session2=chat"), or a chat an open task names as `source: wa:<chat>`
(the session that owns the task's area, SESSION_AREAS "session=regex;..."; others: nudnik). Drop: IGNORE_CHATS,
reactions and empty messages, and the owner's own messages outside those chats. Everything else is a candidate.
Read-only: only the wa tools list_chats and get_messages, through the local proxy in mcp.json."""
import datetime as D, glob, json, os, re, time, urllib.request as R
from zoneinfo import ZoneInfo
E = os.environ; TZ = ZoneInfo(E.get("TZ_NAME") or "UTC"); ST = "state/watch.json"
cur = json.load(open(ST)) if os.path.exists(ST) else {}
now = time.time(); since = cur.get("t", now - 1800); seqs = cur.get("wa", {})   # first run: the last half hour only
split = lambda v, sep: [x.strip() for x in v.split(sep) if x.strip()]
pairs = lambda v: [p.split("=", 1) for p in split(v, ";") if "=" in p]
ignore = set(split(E.get("IGNORE_CHATS", ""), ","))
fixed = {c: s.strip() for s, cs in pairs(E.get("WATCH_CHATS", "")) for c in split(cs, ",")}
areas = [(s.strip(), re.compile(r)) for s, r in pairs(E.get("SESSION_AREAS", ""))]
owner = lambda area: next((s for s, r in areas if r.search(area)), "nudnik")
linked = {}   # chat name -> session, from open tasks' sources
for f in glob.glob("tasks/*/*/task.md"):
    t = open(f, encoding="utf-8", errors="replace").read()
    if re.search(r"^status: done", t, re.M): continue
    for c in re.findall(r"^source: wa:(.+?) \d{4}-\d{2}-\d{2}", t, re.M):
        linked.setdefault(c.strip(), owner(f.split("/")[1]))

url = json.load(open(os.path.expanduser("~/.config/nudnik/mcp.json")))["mcpServers"]["wa"]["url"]
hd = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "nudnik-watch/1"}
n = iter(range(1, 10**6))
def rpc(method, params=None):
    r = R.urlopen(R.Request(url, json.dumps({"jsonrpc": "2.0", "id": next(n), "method": method, "params": params or {}}).encode(), hd), timeout=30)
    if r.headers.get("Mcp-Session-Id"): hd["Mcp-Session-Id"] = r.headers["Mcp-Session-Id"]
    b = r.read().decode()
    return json.loads(b if b.lstrip().startswith("{") else [l[5:] for l in b.splitlines() if l.startswith("data:")][-1])
def wa(tool, **a):   # only these two read tools, never get_new_messages
    assert tool in ("list_chats", "get_messages")
    return json.loads(rpc("tools/call", {"name": tool, "arguments": a})["result"]["content"][0]["text"])
rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "nudnik-watch", "version": "1"}})

cand = open("state/candidates", "a", encoding="utf-8")
for ch in wa("list_chats", limit=100)["chats"]:   # most recently active first
    if ch["last_ts"] <= since: break
    name, cid = ch["name"], ch["chat_id"]; group = cid.endswith("@g.us")
    if name in ignore: continue
    sess = fixed.get(name) or linked.get(name)
    for m in wa("get_messages", chat_id=cid, limit=100)["messages"]:
        if m["seq"] <= seqs.get(cid, 0): continue
        seqs[cid] = m["seq"]
        t = D.datetime.fromisoformat(m["time"]).replace(tzinfo=TZ)
        if t.timestamp() <= since or m.get("revoked") or m.get("type") in ("reaction", "e2e_notification", "notification_template"): continue
        body = m.get("body") or m.get("transcript") or (f"({m['type']} {m.get('filename') or ''})" if m.get("has_media") else "")
        if not body.strip(): continue
        if m["from_me"] and not sess: continue
        line = "\t".join([sess or "-", f"wa:{name} {t:%Y-%m-%d %H:%M}", f"{t:%m-%d %H:%M}", ("WA group " if group else "WA DM ") + name,
                          "me" if m["from_me"] else (m.get("sender_name") or "?"), "own-post" if m["from_me"] else "group-msg" if group else "dm",
                          " ".join(body.split())[:300]])
        print(line) if sess else cand.write(line + "\n")
json.dump({"t": now, "wa": seqs}, open(ST, "w"))   # cursors move only after a full, successful pass
