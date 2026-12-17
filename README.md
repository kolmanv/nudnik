# nudnik

A personal assistant that nags you about what is waiting for you. Every morning a background Claude run reads
WhatsApp (and later Gmail), writes a short briefing of who and what is waiting for you, keeps a list of open tasks
that grow more urgent as they age, and sends the briefing to you on Telegram.

**It is read-only by design.** It has no tool that can send, reply, delete or change anything anywhere. The only
thing that leaves the machine is the briefing, sent by the shell script (not by Claude) to one fixed Telegram chat.

## How it stays safe

An assistant that reads private messages is exposed to the "lethal trifecta": private data, untrusted input
(anyone can message you) and a way to send data out. nudnik removes the third leg, and does it in layers that
don't depend on the model behaving:

| Layer | What it does |
|---|---|
| Read-only where it reads strangers | The WhatsApp gateway has no send tools; the morning briefing gets read tools only |
| Google writes ask you | Only on your request in the chat. Sending mail shows a Telegram Allow/Deny prompt (`ask` in `chat/settings.json`); other Google changes run directly, and Docs and Drive keep version history; Gmail is authorised without settings or permanent delete |
| A fixed tool list | Scheduled runs get only file tools and the read tools listed in `bin/nudnik`; no shell, no web |
| No account connectors | `ENABLE_CLAUDEAI_MCP_SERVERS=false` and `--strict-mcp-config`: only the servers in your own `mcp.json` |
| Fixed recipient | Telegram sending is a `curl` in the script, to the chat id in your config; Claude can't choose a recipient |
| Chat limits | Tools allowed in `chat/settings.json` run; denied ones (shell, your config) never run; anything else asks you on Telegram. It can read this folder, edit tasks, read WhatsApp and Google, search the web (opening a page asks you), and reply to you |
| One Telegram user | The plugin's allowlist drops messages from anyone else, and replies only go to allowed chats |
| Its own machine | Run it in its own container or VM with no access to your home network |

Message and mail text is treated as data, never as instructions (see `CLAUDE.md`).

## Setup

1. A Linux user with `claude` logged in, plus `git jq curl poppler-utils` (poppler lets it read PDF pages). Systemd with user lingering for the timer.
2. `git clone https://github.com/kolmanv/nudnik ~/nudnik && ~/nudnik/bin/nudnik init`
   creates `~/.config/nudnik/` from the examples. Then fill in, all mode 600 and never committed:
   - `owner.env`: your name, language, timezone, briefing time, Telegram chat id, what you care about
   - `telegram.env`: `TELEGRAM_BOT_TOKEN=...` from @BotFather
   - `mcp.json`: the MCP servers (see `mcp.json.example` and step 5)
3. Run `bin/nudnik init` again to install the timer, then `NOTIFY=0 bin/nudnik briefing` to try it without sending.
4. To reply to nudnik in Telegram: `claude plugin install telegram@claude-plugins-official`, then
   `claude plugin disable telegram@claude-plugins-official` (it is enabled only for the chat session, by
   `chat/settings.json`), install [Bun](https://bun.sh), and create, mode 600:
   - `~/.claude/channels/telegram/.env`: the same `TELEGRAM_BOT_TOKEN=...`
   - `~/.claude/channels/telegram/access.json`:
     `{"dmPolicy": "allowlist", "allowFrom": ["<your Telegram user id>"], "groups": {}, "pending": {}}`
   Then `bin/nudnik init` once more starts the chat session (tmux `chat`).
5. Keys out of reach (recommended, as root). The assistant user should never be able to read a key, so a tricked
   session can't leak one. Files in `setup/`:
   - WhatsApp: [wa-gateway](https://github.com/kolmanv/wa-gateway) through a root-only nginx proxy on 127.0.0.1
     that adds the Cloudflare Access token (`wa-proxy.nginx.example`); `mcp.json` points at the proxy.
   - Google: [workspace-mcp](https://github.com/taylorwilsdon/google_workspace_mcp) in a root-owned venv
     (`python3 -m venv /opt/workspace-mcp && /opt/workspace-mcp/bin/pip install workspace-mcp==2.1.2`), run as a
     system user `nudnik-google` (home `/var/lib/nudnik-google`, mode 711) through `nudnik-google-mcp` and the
     sudo rule in `sudoers.nudnik-google`. Its keys live in `/etc/nudnik-google/google.env` (mode 600:
     `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `USER_GOOGLE_EMAIL`,
     `WORKSPACE_MCP_CREDENTIALS_DIR=/etc/nudnik-google/credentials`,
     `WORKSPACE_ATTACHMENT_DIR=/var/lib/nudnik-google/attachments`); the attachments folder is
     `nudnik-google:assistant` mode 2750 so the chat can attach files, and `nudnik-google-patch` makes saved files
     group-readable and lets Google Drawings download as images (re-run it after upgrades). Add `nudnik-google` to
     the assistant user's group (`usermod -aG assistant nudnik-google`) so Drive uploads can read the Zoom and Immich
     downloads; the assistant's home stays closed to it (mode 700). The server reads local files only from
     `ALLOWED_FILE_DIRS` in `google.env`: list those download folders there, plus `UPLOAD_DIR` from `owner.env`
     (e.g. `/var/lib/nudnik-uploads`, owned by the assistant, mode 2750), where `nudnik stage` copies Telegram and WhatsApp files
     and clips so the chat can upload them. Your own OAuth client: Google Cloud project with the Gmail, Drive,
     Docs, Sheets and Calendar APIs, Web client, redirect `http://localhost:8000/oauth2callback`, app published so the
     sign-in lasts. Sign in once as `nudnik-google` by calling `start_google_auth` and opening the callback address
     on the same machine (the chat may never call it). For read-only, use `--read-only --tools gmail drive calendar
     sheets docs` in the launcher. Then set `MAIL_TOOLS` in `owner.env`.
   - Speech to text: [katzran](https://github.com/kolmanv/katzran) through a root-only nginx proxy on 127.0.0.1
     that adds nudnik's katzran token (`katzran-proxy.nginx.example`); `bin/katzran-mcp` is the MCP server
     (`mcp.json.example`). It only sends files saved from Telegram, WhatsApp or Google, and saves each transcript under
     `transcripts/`. Let the container reach katzran's address and port, and nothing else on your network.
   - Zoom: Zoom's Meetings MCP server through a root-only nginx proxy on 127.0.0.1 (`zoom-proxy.nginx.example`)
     that adds a token kept fresh by `nudnik-zoom-token` (`/usr/local/sbin`, with its `.service` and `.timer`). Your own
     General app (user-managed) in the Zoom App Marketplace, with the scopes the server lists and an https redirect on
     a domain you own (Zoom refuses localhost and IP addresses); keys in `/etc/nudnik-zoom/zoom.env`. Sign in once
     with `nudnik-zoom-token auth-url`, then `auth <address>` with the address the browser failed to load.
     Zoom's server only gives links to recordings; to save the files themselves (to cut, transcribe or share them),
     `setup/nudnik-zoom-download` (in `/usr/local/bin`, run as a `nudnik-zoom` user) downloads one file from a
     download link or a meeting's uuid with the token, and `bin/zoom-files-mcp` is the MCP server (`zoom_download`).
     Create the user, a folder `/etc/nudnik-zoom-files` (`root:nudnik-zoom`, mode 750) where `nudnik-zoom-token
     refresh` puts the access token alone, and `/var/lib/nudnik-zoom/downloads` (`nudnik-zoom:assistant`, mode
     2750); allow it in sudoers (`assistant ALL=(nudnik-zoom) NOPASSWD: /usr/local/bin/nudnik-zoom-download`).
   - Browsing: [galshan](https://github.com/kolmanv/galshan), a read-only browser API with no AI inside, through a
     root-only nginx proxy on 127.0.0.1 that adds nudnik's galshan key (`galshan-proxy.nginx.example`);
     `bin/galshan-mcp` is the MCP server: its tools come from galshan's `/features` (`browse`, and
     `shorten_link` / `short_link_stats` for zip1.io short links when the caller is allowed `shorten`). Let the
     container reach galshan's address and port.
   - Slack: read-only, through a root-only nginx proxy on 127.0.0.1 (`slack-proxy.nginx.example`) that adds the
     owner's Slack user token and lets through only read methods; `bin/slack-mcp` is the MCP server (search, history,
     threads, channels, users). Create a Slack app with the read scopes the example lists (no write scopes), install
     it, and type the `xoxp-` token into `/etc/nginx/nudnik-slack-auth.conf` as the example says. The watcher's
     `slack` source uses the same proxy and stays off until the token is there.
   - Photos: [Immich](https://immich.app), read-only, through a root-only nginx proxy on 127.0.0.1 that adds an
     Immich API key with read permissions only and lets through only the reads it needs
     (`immich-proxy.nginx.example`); `bin/immich-mcp` is the MCP server (search by content, people, place, date and
     text in the picture; view; save originals to `/var/lib/nudnik-immich/downloads`, owned by the assistant user,
     mode 750). Let the container reach Immich's address and port 2283.
   - Cutting audio and video: `bin/media-mcp` (`cut_audio`) runs ffmpeg (install `ffmpeg`) with fixed arguments on
     saved files and writes the pieces to `clips/`.
   - A mailbox with another assistant (e.g. one for work, on another machine and account): a Google Sheet for
     messages and a Drive folder for shared files, both in a Google account the two share. `setup/nudnik-mailbox`
     (in `/usr/local/bin`, run as `nudnik-google` like the Google server) holds the key and touches only that Sheet
     and folder; `bin/mailbox-mcp` is the MCP server. Settings in `/etc/nudnik-google/mailbox.env` (see the top of
     `nudnik-mailbox`; `MAILBOX_CREDS` can be workspace-mcp's credentials file). `nudnik-mailbox init <folder name>`
     creates the folder and Sheet and prints the two ids for both sides. Allow it in sudoers
     (`assistant ALL=(nudnik-google) NOPASSWD: /usr/local/bin/nudnik-mailbox`), set `MAILBOX_CMD` in `owner.env` and
     run `init` again: a 30-second timer rings the chat when a message arrives. The other side runs its own copy with
     its own name, prefix and Google key: `setup/mailbox-peer.md` is the guide for it. Rows are plain values (never formulas); a thread stops after 4 messages
     without the owner.
   - More chat sessions (e.g. a project the owner runs apart from the rest): each has its own Telegram bot and its
     own conversation, and shares the tools, tasks and rules. Create the bot with @BotFather, put its token in
     `~/.claude/channels/telegram-<name>/.env` (`TELEGRAM_BOT_TOKEN=...`, mode 600) and an `access.json` with your
     Telegram id (copy the main one's), then write the session's scope in `sessions/<name>/CLAUDE.md` (git-ignored:
     who it is, which task areas it owns, its sources). `init` again starts it as `nudnik-session@<name>`, in its own
     tmux server (`tmux -L <name> attach`). The sessions message each other by name (SendMessage), never the owner's
     other Claude sessions.
   - A task board: a private web page (claude.ai Artifact) of every task, grouped by area, right to left, rebuilt
     every 5 minutes by `nudnik board` from the task files (`tools/board-page.py`, `tools/board-page.html`). Only an
     interactive session can publish pages, so `nudnik publisher` keeps a small Haiku session (Artifact tool only,
     `tmux -L publisher`) that republishes the page when it changed. First publish: in that session type
     `publish <path>/state/board.html new`, put the address it gives in `BOARD_URL` (owner.env, with `BOARD_AREAS` and
     `BOARD_BOTS`) and run `init` again. The page's buttons build a message (done, cancel, priority, a note) to paste to
     the bot that owns the task's area.
   - A watcher during the day, one for all chat sessions: every 3 minutes `nudnik watch` (`tools/watch.py`, no AI,
     read-only tools only) collects new items from each source in `WATCH_SOURCES`: WhatsApp messages, inbox mail
     (sender and subject), calendar changes, changed Drive files shared with the owner, ready Zoom recordings, changes
     on an events site's JSON feed (`WATCH_EVENTS_URL`) and Grafana alerts that start or stop firing. Plain rules route
     each one: a chat in `WATCH_CHATS`, or a chat, mail subject or file an open task names, goes to the session that
     owns it (`SESSION_AREAS`); then `WATCH_ROUTES` (keywords per session) and `WATCH_HOME` (a whole source per
     session); `WATCH_SKIP` drops noise; the rest waits for the hourly `nudnik sweep` (Haiku, no tools), which keeps
     what matters and names its session. A source that fails 10 runs in a row is reported on Telegram. For a session in `WATCH_LIVE`, one triage run (`prompts/triage.md`, file tools only) updates or opens
     tasks, writes FYI lines to `state/updates.md` (news, acked from the chat or the board) and sends P0/P1 changes
     from that session's bot. Other sessions only log to `state/shadow.log`, to review before switching them on.

## Use

| Command | What |
|---|---|
| `bin/nudnik briefing` | collect, update tasks, write `briefing/<date>.md`, send it to Telegram (`NOTIFY=0` to skip sending) |
| `bin/nudnik chat [name]` | start the Telegram chat session in tmux `chat`, or another session (normally started by systemd) |
| `bin/nudnik status` | regenerate and print `TASKS.md` (open) and `ARCHIVE.md` (closed) |
| `bin/nudnik send <file>` | send a text file to your Telegram chat |
| `journalctl --user -u nudnik` | logs of the scheduled runs |

If the run fails, a one-line "briefing failed" message is sent instead, so silence never means "all fine".

## Files

- `CLAUDE.md`: the rules every run follows (read-only, untrusted input, task format, priorities, aging)
- `prompts/briefing.md`: the morning prompt
- `bin/katzran-mcp`: transcribes audio and video files with katzran
- `bin/media-mcp`: cuts pieces out of audio and video files (ffmpeg)
- `bin/mailbox-mcp`, `setup/nudnik-mailbox`: the mailbox with another assistant
- `bin/zoom-files-mcp`, `setup/nudnik-zoom-download`: saves files of Zoom recordings
- `bin/galshan-mcp`: opens web pages and makes zip1.io short links through galshan
- `bin/immich-mcp`: searches, views and saves photos from Immich, read-only
- `tools/board-page.py`, `tools/board-page.html`, `prompts/publisher.md`: the task board page and its publisher
- `tools/watch.py`, `prompts/sweep.md`, `prompts/triage.md`: the watcher
- `owner.env.example`, `mcp.json.example`: templates for your private config
- Outputs (git-ignored): `briefing/`, `tasks/<area>/<task>/task.md`, `TASKS.md`, `ARCHIVE.md`, `state/`, `transcripts/`, `clips/`

Inspired by the structure of an org-work assistant: tasks as files, aging, close only with evidence, no side effects.

## Privacy

nudnik is a personal assistant that each owner runs on their own server for themselves. When the owner connects
Google (Gmail, Drive, Docs, Sheets, Calendar), access is used only to answer the owner, to write the owner's own
briefings and task lists, and to make the changes the owner asks for in their own chat. Data read from Google stays on the owner's server and in the owner's Claude
sessions; it is not sold, shared with anyone else or used for advertising. The owner can revoke access at any time at
https://myaccount.google.com/permissions.
