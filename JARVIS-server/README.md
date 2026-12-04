# JARVIS-Server (Node.js)

One server for everything the JARVIS apps need from the outside world. It replaces the old `JARVIS-Relay` (renamed, same protocol;
the empty `JARVIS-server` folder is gone).

| Path | What it does |
|---|---|
| `/ws` | **Link relay.** Forwards end-to-end encrypted frames between a paired JARVIS Desktop and JARVIS Android when they are *not* on the same Wi-Fi. It never sees keys, commands, audio ("Walls with Ear") or files, only a random room id and ciphertext. |
| `POST /api/report` | **Crash, error and issue reports** from JARVIS Desktop, JARVIS Android and the server itself. Identical crashes are folded into one entry with a counter. |
| `/api/loc/<group>` | **Live location groups** (2–20 people, like WhatsApp live location). End-to-end encrypted with a key derived from the group's invite code. The server holds only opaque blobs, in memory, until they expire. |
| `POST /api/hello` | **Device check-in** (v2.1): every JARVIS Desktop / Android says hello every 5 minutes with its version, safe mode, link state and queued reports, which feeds the Devices page. |
| `/admin` | **Super-admin panel**: overview (health, relay rooms and clients, open issues, restarts, memory), every report with stack trace / logs / device and a resolve button, server events (starts, crashes, restarts, sign-ins), password change. |
| `/health` | Liveness and counters for Docker, the supervisor and uptime monitors. |

## Run it

```bash
cd JARVIS-Server
npm install
npm start          # supervised: restarts itself after a crash or a hang
npm run lan        # same; since v2.1 the Wi-Fi announcement (UDP 47801) is on by default anyway (LAN_BEACON=0 turns it off)
```

On the first start the console prints an **admin password** (also written to `data/FIRST_ADMIN_PASSWORD.txt`). Sign in at
`http://<this machine>:8787/admin`, change it under Settings, and delete that file. Or set `ADMIN_PASSWORD`.

In the apps: **Settings › Link › Server** = `ws://<this machine>:8787/ws` (or `wss://your.domain/ws` behind HTTPS).
Crash reports then go to the same server automatically (users can switch that off in Settings › Privacy).

Windows firewall: allow Node.js on *private* networks when Windows asks, or
`netsh advfirewall firewall add rule name="JARVIS Server" dir=in action=allow protocol=TCP localport=8787 profile=private`.

## Settings (environment)

| Variable | Default | |
|---|---|---|
| `PORT` / `HOST` | `8787` / `0.0.0.0` | |
| `DATA_DIR` | `./data` | Reports, events, admin password hash, session key. |
| `ADMIN_PASSWORD` | – | Overrides the stored admin password. |
| `RELAY_TOKEN` | – | Clients must send this to use the relay and location groups. |
| `REPORT_TOKEN` | – | Clients must send this (`X-Jarvis-Token`) to file reports. |
| `TRUST_PROXY` | – | `1` behind nginx / Caddy / Cloudflare, so rate limits use the real client IP. |
| `LAN_BEACON` | on | `0` turns off the Wi-Fi announcement that lets the apps find this server by themselves. |
| `MAX_FRAME_BYTES`, `MAX_CONN_PER_IP`, `MSG_PER_SEC` | 1 MB, 20, 60 | Relay limits. |

## Crash safety and auto-restart

* `src/app.js` catches `uncaughtException` / `unhandledRejection`, files the crash as a report (visible in the admin panel) and exits with an error.
* `src/supervisor.js` (what `npm start` runs) restarts it with back-off (1 s → 60 s), and also kills and restarts it when its heartbeat stops
  (event loop stuck). Restart counts show in the admin panel.
* Docker: `docker build -t jarvis-server . && docker run -d --restart unless-stopped -p 8787:8787 -v jarvis-data:/data -e ADMIN_PASSWORD=... jarvis-server`
  (includes a `HEALTHCHECK`).
* pm2: `pm2 start src/app.js --name jarvis-server && pm2 save`.
* systemd:

```ini
[Service]
WorkingDirectory=/opt/JARVIS-Server
ExecStart=/usr/bin/node src/app.js
Restart=always
RestartSec=2
Environment=ADMIN_PASSWORD=change-me
```

## Report API

```http
POST /api/report
Content-Type: application/json
X-Jarvis-Token: <REPORT_TOKEN, if set>

{"app":"android","kind":"crash","title":"NullPointerException in LinkService","message":"…","stack":"…",
 "version":"2.1.0","device":"Xiaomi 13 (Android 15)","os":"Android 15","logs":"last 200 log lines","note":"what the user wrote"}
```

`kind` is `crash`, `error`, `issue` (sent by the user from Settings › Report a problem), `restart` or `log`. Up to 20 reports can be sent at
once as `{"reports":[…]}` (the apps queue them while offline). 30 requests per minute per IP, 96 KB per request.

## Tests

`npm test`: relay forwarding, limits, reports, admin login / CSRF guard / password change, location groups, and the supervisor bringing a
killed server back.

## What's new in 2.1

* **Admin panel rebuilt**: sidebar layout; Overview with a 14-day reports chart (per app), latest open issues, devices online, relay, live locations, memory and load;
  **Devices** (online dot, app, version, OS, link state and route, safe mode, last crash, queued reports, "Reports" filter, forget); **Reports** with multi-select
  bulk resolve / reopen / delete, CSV and JSON export, a side drawer with stack, logs, user note and "copy for a bug ticket"; **Relay**; **Live locations**
  (sizes and ages only, never positions); **Events** with a type filter; **Settings**.
* **Live location groups** push every change over Server-Sent Events (`GET /api/loc/<gid>/stream`), stay alive for 10 minutes between updates, and the admin
  panel sees counts. The old polling API is unchanged.
* **The apps find the server by themselves** on the same Wi-Fi (beacon on by default), and JARVIS Desktop passes the address to the paired phone over the
  encrypted link, so crash reports start arriving without anyone typing a URL on the phone.
