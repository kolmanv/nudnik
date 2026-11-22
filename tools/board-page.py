#!/usr/bin/env python3
"""tasks/*/*/task.md -> state/board.html, the owner's private task board (Hebrew, right to left).
Groups come from BOARD_AREAS ("Group=regex;Group2=regex", matched against the area; unmatched -> אחר) and the
Telegram bot to open per task from BOARD_BOTS ("regex=bot_username;..."; first match). Prints 'changed' when the page
differs from the last one, else 'same'."""
import datetime, glob, hashlib, html, json, os, re, sys
N = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(N, "state", "board.html")
HEAD = re.compile(r"^(title|pri|since|status|source|done-when|due|closed):\s*(.*)$")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")

def md(s):   # plain text with [label](url) links and `code`, escaped
    out, i = [], 0
    for m in LINK.finditer(s):
        out += [html.escape(s[i:m.start()]),
                f'<a href="{html.escape(m.group(2))}" target="_blank" rel="noopener">{html.escape(m.group(1))}</a>']
        i = m.end()
    out.append(html.escape(s[i:]))
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", "".join(out))

def task(f):
    tid = os.path.relpath(os.path.dirname(f), os.path.join(N, "tasks"))
    h, src, notes, ups, part = {}, [], [], [], "head"
    for l in open(f, encoding="utf-8", errors="replace").read().splitlines():
        if part == "head":
            m = HEAD.match(l)
            if m:
                (src.append(m.group(2)) if m.group(1) == "source" else h.setdefault(m.group(1), m.group(2).strip()))
                continue
            part = "notes"
        if l.startswith("## Updates"):
            part = "ups"
        elif part == "ups" and l.startswith("- "):
            ups.append(l[2:])
        elif part == "notes" and l.strip() and not l.startswith("#"):
            notes.append(l.strip())
    pri = h.get("pri", "P3")[:2]
    return dict(id=tid, area=tid.split("/")[0], pri=pri if pri in ("P0", "P1", "P2", "P3") else "P3",
                title=md(h.get("title", tid)), st=h.get("status", "new").split()[0] if h.get("status") else "new",
                since=h.get("since", "")[:10], due=h.get("due", "")[:10], done=md(h.get("done-when", "")),
                closed=h.get("closed", ""), src=[md(s) for s in src[:4]], notes=md(" ".join(notes)[:500]),
                last=ups[-1][:11] if ups else "", ups=[md(u) for u in ups[-4:]])

def pairs(v): return [p.split("=", 1) for p in v.split(";") if "=" in p]
tasks = [task(f) for f in sorted(glob.glob(os.path.join(N, "tasks", "*", "*", "task.md")))]
live = [t for t in tasks if t["st"] != "done"]
arch = sorted(({**t, "closed": t["closed"][:10], "reason": md(t["closed"][11:][:160])} for t in tasks if t["st"] == "done"),
              key=lambda t: t["closed"] or "0", reverse=True)[:300]
nf = os.path.join(N, "state", "updates.md")   # news: FYI lines from the watcher, "- #<id> <text> [<session>]"
news = [dict(id=m.group(1), text=md(m.group(2)), s=m.group(3) or "")
        for m in (re.match(r"^- #(\d+) (.*?)(?: \[([\w-]+)\])?\s*$", l) for l in (open(nf, encoding="utf-8").read().splitlines() if os.path.exists(nf) else [])) if m]
j = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<\\/")
page = open(os.path.join(N, "tools", "board-page.html"), encoding="utf-8").read()
for k, v in {"__DATA__": j(live), "__ARCH__": j(arch), "__NEWS__": j(news), "__AREAS__": j(pairs(os.environ.get("BOARD_AREAS", ""))),
             "__BOTS__": j(pairs(os.environ.get("BOARD_BOTS", ""))),
             "__TITLE__": html.escape(os.environ.get("BOARD_TITLE") or "לוח משימות")}.items():
    page = page.replace(k, v)
h = hashlib.sha256(page.encode()).hexdigest()   # task files change often without changing the page: compare content
if os.path.exists(OUT) and os.path.exists(OUT + ".sha") and open(OUT + ".sha").read() == h:
    print("same"); sys.exit()
now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
os.makedirs(os.path.dirname(OUT), exist_ok=True)
open(OUT, "w", encoding="utf-8").write(page.replace("__UPDATED__", now)); open(OUT + ".sha", "w").write(h)
print("changed")
