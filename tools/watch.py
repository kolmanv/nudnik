#!/usr/bin/env python3
"""No-AI watcher for every chat session: new items from each source in WATCH_SOURCES since the last run, routed by plain
rules. Prints one event line per item that belongs to a session (`<session>\t<link>\t<time>\t<where>\t<who>\t<type>\t
<gist>`); items it can't place go to state/candidates with session "-" (the hourly sweep decides); the rest is dropped.
Sources (WATCH_SOURCES, default "wa"), each read-only and on its own cursor, so one failing source never stops the rest:
- wa: new WhatsApp messages. Pass: a chat in WATCH_CHATS ("session=chat,chat;..."), or a chat an open task names as
  `source: wa:<chat>`. Drop: IGNORE_CHATS, reactions, empty messages, the owner's own messages outside those chats.
- mail: new Gmail inbox mail (not from the owner; promotions, social and forums never fetched). Only sender, subject
  and link are taken: the session reads the mail itself. Pass: an open task's `source: mail:` subject or thread.
- calendar: events in the next WATCH_CAL_DAYS (30) days that were added, changed or cancelled.
- drive: Drive files shared with the owner and changed, once per file a day. Pass: a file an open task links to.
- zoom: cloud recordings that became ready.
- events: the events site's feed (WATCH_EVENTS_URL, plain JSON): special events, conferences and holidays in the next
  180 days that were added, changed or removed, and lesson times that changed in the next 3 days.
- grafana: alert rules that started or stopped firing.
- slack: DMs, mentions and threads the owner is in, channels in WATCH_SLACK ("session=#channel,#channel;..."), and
  every Slack thread or channel an open task links to (the owner's own posts there too), through the read-only proxy
  at SLACK_URL (default http://127.0.0.1:8776). Pass: WATCH_SLACK channels and task links.
Routing past those rules: WATCH_ROUTES ("session=regex;...", matched against where, who and gist; not for wa, where
group chatter would match too often), then WATCH_HOME ("source=session;...", the session that owns a whole source);
anything still unplaced is a candidate. WATCH_SKIP (a regex on the same text) drops an item outright, for
notices nobody needs ("... has joined your meeting"). The first run of a snapshot source (calendar, events, grafana) only takes the
snapshot. A source that fails 10 runs in a row is named in state/watch-alert, which `nudnik watch` sends to the owner."""
import datetime as D, glob, json, os, re, subprocess, sys, time, urllib.parse, urllib.request as R
from zoneinfo import ZoneInfo
E = os.environ; TZ = ZoneInfo(E.get("TZ_NAME") or "UTC"); ST = "state/watch.json"
cur = json.load(open(ST)) if os.path.exists(ST) else {}
if "t" in cur: cur = {"wa": {"t": cur["t"], "seq": cur.get("wa", {})}}   # the WhatsApp-only cursor of before
now = time.time(); today = D.datetime.now(TZ).date()
split = lambda v, sep: [x.strip() for x in v.split(sep) if x.strip()]
pairs = lambda v: [p.split("=", 1) for p in split(v, ";") if "=" in p]
srcs = split(E.get("WATCH_SOURCES") or "wa", " ")
areas = [(s.strip(), re.compile(r)) for s, r in pairs(E.get("SESSION_AREAS", ""))]
routes = [(s.strip(), re.compile(r, re.I)) for s, r in pairs(E.get("WATCH_ROUTES", ""))]
home = {k.strip(): s.strip() for k, s in pairs(E.get("WATCH_HOME", ""))}
skip = re.compile(E.get("WATCH_SKIP") or r"(?!)", re.I)
owner = lambda area: next((s for s, r in areas if r.search(area)), "nudnik")
tasks = {}   # open task file -> (session, text)
for f in glob.glob("tasks/*/*/task.md"):
    t = open(f, encoding="utf-8", errors="replace").read()
    if not re.search(r"^status: done", t, re.M): tasks[f] = (owner(f.split("/")[1]), t)
linked = lambda rx: {m.strip(): s for s, t in tasks.values() for m in re.findall(rx, t, re.M)}   # first match per key wins

servers = json.load(open(os.path.expanduser("~/.config/nudnik/mcp.json")))["mcpServers"]
READ = {"wa": ("list_chats", "get_messages"), "google": ("search_gmail_messages", "get_events", "search_drive_files"),
        "zoom": ("recordings_list",), "grafana": ("alerting_rules_read",)}
class MCP:   # a read-only client for one server in mcp.json (HTTP or stdio); only the tools in READ
    def __init__(self, name):
        self.name, self.v, self.n = name, servers[name], 0
        self.hd = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "nudnik-watch/1"}
        if not self.v.get("url"):
            self.p = subprocess.Popen([self.v["command"], *self.v.get("args", [])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True, env={**E, **self.v.get("env", {})})
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "nudnik-watch", "version": "1"}})
        self.rpc("notifications/initialized")
    def rpc(self, method, params=None):
        o = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
        if not method.startswith("notifications/"): self.n += 1; o["id"] = self.n
        if self.v.get("url"):
            r = R.urlopen(R.Request(self.v["url"], json.dumps(o).encode(), self.hd), timeout=60)
            if r.headers.get("Mcp-Session-Id"): self.hd["Mcp-Session-Id"] = r.headers["Mcp-Session-Id"]
            b = r.read().decode()
            if "id" not in o: return
            return json.loads(b if b.lstrip().startswith("{") else [l[5:] for l in b.splitlines() if l.startswith("data:")][-1])
        self.p.stdin.write(json.dumps(o) + "\n"); self.p.stdin.flush()
        while "id" in o:
            l = self.p.stdout.readline()
            if not l: raise RuntimeError(f"{self.name} server exited")
            try: d = json.loads(l)
            except ValueError: continue
            if d.get("id") == o["id"]: return d
    def __call__(self, tool, **a):   # the tool's text
        assert tool in READ[self.name]
        r = self.rpc("tools/call", {"name": tool, "arguments": a})
        if "error" in r or r["result"].get("isError"): raise RuntimeError(f"{self.name}.{tool}: {str(r.get('error') or r['result'])[:200]}")
        return "\n".join(x.get("text", "") for x in r["result"]["content"])
    def close(self):
        if not self.v.get("url"): self.p.kill()
clients = {}
def mcp(name):
    if name not in clients: clients[name] = MCP(name)
    return clients[name]

cand = open("state/candidates", "a", encoding="utf-8"); out = []
def ev(src, sess, link, t, where, who, typ, gist):   # sess: a session, or None for the routes / home / candidate
    gist = " ".join(str(gist).split())[:300]
    if src != "wa" and skip.search(f"{where} {who} {gist}"): return
    if not sess and src != "wa":
        sess = next((s for s, r in routes if r.search(f"{where} {who} {gist}")), None) or home.get(src)
    line = "\t".join([sess or "-", link, f"{t:%m-%d %H:%M}", where, who or "?", typ, gist])
    out.append(line) if sess else cand.write(line + "\n")
local = lambda iso: D.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)
nowt = D.datetime.now(TZ)

def wa(c):
    ignore = set(split(E.get("IGNORE_CHATS", ""), ","))
    fixed = {ch: s.strip() for s, cs in pairs(E.get("WATCH_CHATS", "")) for ch in split(cs, ",")}
    chats = linked(r"^source: wa:(.+?) \d{4}-\d{2}-\d{2}")
    since = c.get("t", now - 1800); seqs = c.setdefault("seq", {})
    w = mcp("wa")
    for ch in json.loads(w("list_chats", limit=100))["chats"]:   # most recently active first
        if ch["last_ts"] <= since: break
        name, cid = ch["name"], ch["chat_id"]; group = cid.endswith("@g.us")
        if name in ignore: continue
        sess = fixed.get(name) or chats.get(name)
        for m in json.loads(w("get_messages", chat_id=cid, limit=100))["messages"]:
            if m["seq"] <= seqs.get(cid, 0): continue
            seqs[cid] = m["seq"]
            t = D.datetime.fromisoformat(m["time"]).replace(tzinfo=TZ)
            if t.timestamp() <= since or m.get("revoked") or m.get("type") in ("reaction", "e2e_notification", "notification_template"): continue
            body = m.get("body") or m.get("transcript") or (f"({m['type']} {m.get('filename') or ''})" if m.get("has_media") else "")
            if not body.strip() or (m["from_me"] and not sess): continue
            ev("wa", sess, f"wa:{name} {t:%Y-%m-%d %H:%M}", t, ("WA group " if group else "WA DM ") + name,
               "me" if m["from_me"] else m.get("sender_name"), "own-post" if m["from_me"] else "group-msg" if group else "dm", body)
    c["t"] = now

norm = lambda s: re.sub(r"^((re|fwd?|הועבר|תשובה)\s*:\s*)+", "", s.strip(), flags=re.I).lower()
def mail(c):
    since = c.get("t", now - 1800); seen = c.setdefault("seen", [])
    subj = {norm(k): s for k, s in linked(r'^source: mail:[^"\n]*"([^"\n]+)"').items()}
    text = mcp("google")("search_gmail_messages", page_size=50, include_headers=True,
                         query=f"in:inbox after:{int(since) - 300} -from:me -category:promotions -category:social -category:forums")
    for b in re.split(r"\n\s*\d+\. (?=Message ID:)", text)[1:]:
        h = dict(re.findall(r"^\s*(Message ID|Subject|From|Date|Thread ID|Web Link): (.*)$", b, re.M))
        if not h.get("Message ID") or h["Message ID"] in seen: continue
        seen.append(h["Message ID"])
        try: t = D.datetime.strptime(re.sub(r"\s*\(.*\)$", "", h.get("Date", "")), "%a, %d %b %Y %H:%M:%S %z").astimezone(TZ)
        except ValueError: t = nowt
        sess = subj.get(norm(h.get("Subject", ""))) or next((s for s, tx in tasks.values() if h.get("Thread ID", "-") in tx), None)
        ev("mail", sess, h.get("Web Link") or f"mail:{h['Message ID']}", t, "email", re.sub(r"\s*<[^>]*>", "", h.get("From", "")),
           "mail", h.get("Subject", "(no subject)"))
    del seen[:-500]; c["t"] = now

def calendar(c):
    days = int(E.get("WATCH_CAL_DAYS") or 30); snap = {}
    text = mcp("google")("get_events", detailed=True, max_results=250, time_min=nowt.isoformat(),
                         time_max=(nowt + D.timedelta(days=days)).isoformat())
    for b in re.split(r"\n(?=- \")", "\n" + text)[1:]:
        m = re.match(r'- "(.*)" \(Starts: (\S+)', b); i = re.search(r"^\s*ID: (\S+)", b, re.M)
        if not (m and i): continue
        who = re.search(r"^\s*Organizer: (.*)$", b, re.M); loc = re.search(r"^\s*Location: (.*)$", b, re.M)
        snap[i.group(1)] = [m.group(1), m.group(2), (who.group(1) if who else "").strip(), (loc.group(1) if loc else "").strip()]
    old = c.get("snap")
    if old is not None:
        for k, v in snap.items():
            if old.get(k) == v: continue
            what = "new" if k not in old else "moved" if old[k][1] != v[1] else "changed"
            ev("calendar", None, f"cal:{k} {v[1]}", nowt, "calendar", v[2], "meeting", f"{what}: {v[0]} at {v[1][:16]}")
        for k, v in old.items():
            if k not in snap and v[1][:10] >= f"{today}":
                ev("calendar", None, f"cal:{k} cancelled", nowt, "calendar", v[2], "meeting", f"cancelled or moved out: {v[0]} at {v[1][:16]}")
    c["snap"] = snap

def drive(c):
    since = c.get("t", now - 1800); seen = c.setdefault("seen", {})
    ids = linked(r"docs\.google\.com/\w+/d/([\w-]{20,})") | linked(r"drive\.google\.com/\S*?(?:id=|/d/)([\w-]{20,})")
    iso = D.datetime.fromtimestamp(since - 300, D.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    text = mcp("google")("search_drive_files", page_size=50, detailed=True, order_by="modifiedTime desc",
                         query=f"modifiedTime > '{iso}' and sharedWithMe and trashed = false")
    for m in re.finditer(r'- Name: "(.*?)" \(ID: ([\w-]+), Type: ([^,]*).*?Modified: (\S+?)[,)]', text):
        name, fid, typ, mod = m.groups()
        if seen.get(fid) == f"{today}": continue
        seen[fid] = f"{today}"
        ev("drive", ids.get(fid), f"https://drive.google.com/open?id={fid}&t={mod[:16]}", local(mod), "Drive", "", "doc-change",
           f"{name} ({typ.split('.')[-1].split('/')[-1]})")
    for k in [k for k, d in seen.items() if d < f"{today - D.timedelta(days=7)}"]: del seen[k]
    c["t"] = now

def zoom(c):
    seen = c.setdefault("seen", [])
    r = json.loads(mcp("zoom")("recordings_list", page_size=30, **{"from": f"{today - D.timedelta(days=2)}", "to": f"{today}"}), strict=False)
    for m in r.get("meetings", []):
        if m["uuid"] in seen or any(f.get("status") != "completed" for f in m.get("recording_files", [])): continue
        seen.append(m["uuid"])
        if "init" not in c: continue   # the first run only notes what is there
        ev("zoom", None, f"zoom:{m['uuid']}", local(m["start_time"]), "Zoom", "", "recording",
           f"recording ready: {m.get('topic', '')}, {m.get('duration', '?')} min, {m.get('recording_count', 0)} files")
    c["init"] = 1; del seen[:-200]

def events(c):
    url = E.get("WATCH_EVENTS_URL") or ""
    if not url: raise RuntimeError("WATCH_EVENTS_URL is not set")
    hd = {"User-Agent": "nudnik-watch/1", "Accept": "application/json"}
    if c.get("etag") and c.get("snap") is not None: hd["If-None-Match"] = c["etag"]
    try: r = R.urlopen(R.Request(url, headers=hd), timeout=60)
    except R.HTTPError as e:
        if e.code == 304: return
        raise
    title = lambda t: (t.get("he") or t.get("en") or next(iter(t.values()), "")) if isinstance(t, dict) else str(t)
    snap, end, soon = {}, f"{today + D.timedelta(days=180)}", f"{today + D.timedelta(days=3)}"
    for e in json.load(r):
        d = str(e.get("date", ""))
        if e.get("private") or not f"{today}" <= d <= end: continue
        if e.get("type") != "regular": snap[str(e.get("id"))] = [d, e.get("endDate") or "", e.get("startTime") or "", e.get("endTime") or "", title(e.get("title")), e.get("type") or ""]
        elif d <= soon: snap[f"{d} {title(e.get('title'))}"[:120]] = [d, "", e.get("startTime") or "", e.get("endTime") or "", title(e.get("title")), "lesson"]
    old = c.get("snap")
    if old is not None:
        for k, v in snap.items():
            if old.get(k) == v or (v[5] == "lesson" and k not in old): continue   # a lesson day coming into the window is not news
            what = "new" if k not in old else "changed"
            ev("events", None, f"event:{k} {v[0]} {v[2]}", nowt, "events site", "", "event",
               f"{what} {v[5]}: {v[4]}, {v[0]}{'..' + v[1] if v[1] else ''} {v[2]}-{v[3]}".strip())
        for k, v in old.items():
            if k not in snap and v[0] >= f"{today}":
                ev("events", None, f"event:{k} removed", nowt, "events site", "", "event", f"removed {v[5]}: {v[4]}, {v[0]} {v[2]}")
    c["snap"], c["etag"] = snap, r.headers.get("ETag")

def grafana(c):
    rules = json.loads(mcp("grafana")("alerting_rules_read", operation="list", rule_limit=500), strict=False)
    snap = {r["uid"]: [r.get("title", ""), r.get("state", "")] for r in rules}
    old = c.get("snap")
    if old is not None:
        for k, (title, st) in snap.items():
            was = (old.get(k) or ["", "normal"])[1]
            if (st == "firing") != (was == "firing"):
                ev("grafana", None, f"grafana:{k} {st} {nowt:%Y-%m-%d %H:%M}", nowt, "Grafana", "", "alert",
                   f"{'firing' if st == 'firing' else 'resolved'}: {title}")
    c["snap"] = snap

def slack(c):
    base = (E.get("SLACK_URL") or "http://127.0.0.1:8776").rstrip("/")
    def api(m, **p):
        r = json.load(R.urlopen(f"{base}/api/{m}?" + urllib.parse.urlencode(p), timeout=60))
        if not r.get("ok"): raise RuntimeError(f"slack {m}: {r.get('error')}")
        return r
    try: me = c.get("me") or api("auth.test")["user_id"]
    except RuntimeError as e:
        if "not_authed" in str(e): return   # no token in the proxy yet: Slack is simply off
        raise
    c["me"] = me
    since = c.get("t", now - 1800); seen = c.setdefault("seen", []); names = {}
    def who(u):
        if u and u not in names:
            try: names[u] = api("users.info", user=u)["user"].get("real_name") or u
            except Exception: names[u] = u
        return "me" if u == me else names.get(u, "?")
    fixed = {ch.lstrip("#"): s.strip() for s, cs in pairs(E.get("WATCH_SLACK", "")) for ch in split(cs, ",")}
    def add(sess, ch, chname, m, typ, link):
        key = f"{ch}:{m['ts']}"   # one message once, whichever query or link found it
        if float(m["ts"]) <= since or key in seen: return
        seen.append(key); t = D.datetime.fromtimestamp(float(m["ts"]), TZ)
        files = " ".join(f"[{f.get('name', 'file')}]" for f in m.get("files", []))
        text = re.sub(r"<@(U\w+)>", lambda x: "@" + who(x.group(1)), m.get("text") or "") + (" " + files if files else "")
        ev("slack", sess, link, t, chname, m.get("username") or who(m.get("user")), typ, text)
    day = D.date.fromtimestamp(since - 86400)
    for q, typ in [("to:me", "dm"), (f"<@{me}>", "mention"), ("is:thread with:me -from:me", "thread-msg")] + \
                  [(f"in:#{ch} -from:me", "channel-msg") for ch in fixed]:
        for m in api("search.messages", query=f"{q} after:{day}", sort="timestamp", count=100)["messages"]["matches"]:
            ch = m.get("channel", {}); dm = ch.get("is_im") or ch.get("is_mpim")
            add(fixed.get(ch.get("name", "")), ch.get("id"), "Slack DM" if dm else f"Slack #{ch.get('name', '?')}", m,
                typ if typ != "dm" or dm else "mention", m.get("permalink") or f"slack:{ch.get('id')} {m['ts']}")
    for f, (sess, t) in tasks.items():   # threads and channels open tasks link to
        for ch, p, th in set(re.findall(r"slack\.com/archives/(\w+)(?:/p(\d{16}))?(?:\?thread_ts=([\d.]+))?", t)):
            root = th or (p and f"{p[:10]}.{p[10:]}")
            r = api("conversations.replies", channel=ch, ts=root, oldest=f"{since:.6f}") if root else \
                api("conversations.history", channel=ch, oldest=f"{since:.6f}")
            for m in r.get("messages", []):
                if m.get("bot_id"): continue
                add(sess, ch, "Slack task thread", m, "own-post" if m.get("user") == me else "thread-msg",
                    f"https://slack.com/archives/{ch}/p{m['ts'].replace('.', '')}")
    del seen[:-1000]; c["t"] = now

EVERY = {"wa": 0, "mail": 0, "calendar": 0, "drive": 900, "zoom": 900, "events": 1800, "grafana": 0, "slack": 0}   # min seconds between runs
alerts = []
for s in srcs:
    fn = globals().get(s) if s in EVERY else None
    if not fn: alerts.append(f"unknown watch source '{s}'"); continue
    c = cur.setdefault(s, {})
    if now - c.get("ran", 0) < EVERY[s]: continue
    try:
        fn(c); c["ran"] = now; c.pop("fails", None)
    except Exception as e:
        c["fails"] = c.get("fails", 0) + 1
        print(f"watch: {s} failed ({c['fails']}): {str(e)[:300]}", file=sys.stderr)
        if c["fails"] == 10: alerts.append(f"the watcher could not read {s} for 10 runs in a row: {str(e)[:150]}")
for cl in clients.values(): cl.close()
if out: print("\n".join(out))
json.dump(cur, open(ST, "w"), ensure_ascii=False)   # each source's cursor moves only after its own successful pass
if alerts: open("state/watch-alert", "a").write("\n".join(f"nudnik: {a}" for a in alerts) + "\n")
