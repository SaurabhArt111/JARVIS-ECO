# JARVIS-Server v3

One Node.js process (one dependency, `ws`) for everything JARVIS Desktop and JARVIS Android need from a server. It runs on your
home PC for the Wi-Fi, or on a hosted server (VPS, Docker, behind nginx / Caddy / Cloudflare) so the phone and PC reach each other
from anywhere.

| Path | What it does |
|---|---|
| `/ws` | **Link relay.** Forwards end-to-end encrypted frames between a paired PC and phone that are not on the same Wi-Fi. Same wire format as v2. |
| `POST /api/report` | **Crash, error and issue reports.** Single or `{"reports":[…]}` (up to 50), gzip allowed, up to 4 MB. Same problem = one entry with a counter. |
| `POST /api/hello` | **Device check-in** every 5 minutes. The answer carries remote commands, the announcement and update info. |
| `GET /api/info` | What this server is: the apps' **Test server** button. |
| `/api/loc/<gid>` | **Live location groups**, end-to-end encrypted (the server never sees names or positions). |
| `/admin` | **Super-admin panel.** |
| `/health`, `/ready`, `/metrics` | Monitoring (Docker health check, uptime monitors, Prometheus). |

## What was wrong in v2 (and is fixed)

* **Reports never arrived.** The apps send their queue in one request (20 reports with logs ≈ 700 KB); v2 accepted 96 KB and *cut the
  connection*, so the apps saw a network error and kept everything queued forever (your PC showed `pending: 34`). v3 accepts 4 MB, reads
  gzip, answers **413 with JSON** instead of dropping the socket, and the apps now send in small batches anyway.
* **Android could not talk to a LAN server at all**: its network security config only allowed HTTPS. Fixed in the app (plain HTTP is
  allowed for private addresses only; the internet still needs HTTPS).
* One crash produced many entries (thread dumps differ every time). v3 folds on the line that names the problem.

## Run it

```bash
cd JARVIS-Server
npm install
npm start                          # all interfaces, port 8787, restarted after a crash or hang
```

### Choosing the network interface

```bash
npm start -- --interface lan          # every LAN address of this PC (recommended at home)
npm start -- --interface "Wi-Fi"      # one adapter by name (prefix match, case-insensitive): "Wi-Fi", "Ethernet", "eth0", "wlan0"
npm start -- --interface 192.168.1.20 # one address
npm start -- --interface local        # 127.0.0.1 only: put nginx / Caddy / a tunnel in front
npm start -- --interface all          # 0.0.0.0 (hosted server, Docker)
npm start -- --interface "Wi-Fi,local"  # several
npm run pick                          # choose from a numbered list
npm run interfaces                    # list the adapters
```

Or put `INTERFACE=lan` (and any other setting) in a `.env` file next to `package.json` (see `.env.example`).
On Windows, `deploy\start-windows.bat` installs the packages, opens port 8787 for private networks and starts on the LAN.

On the first start the console prints the admin password (also in `data/FIRST_ADMIN_PASSWORD.txt`). Sign in at
`http://<this machine>:8787/admin` as **admin**, change it under *My account*, and delete that file.

### Connect the apps: one server URL, like an API

Both apps talk to exactly one address. They no longer look for a server on the Wi-Fi (start the server with `--beacon` if you want that back).

| Where the server runs | Start it with | Server URL in the apps |
|---|---|---|
| this PC, for development | `npm run local` (or `.env.development`: `INTERFACE=local`) | `http://localhost:8787` |
| another PC on your network | `npm run lan` | `http://192.168.1.50:8787` (that PC's address, printed at start) |
| a hosted server with a domain | `INTERFACE=local` behind Caddy / nginx | `https://jarvis.example.com` |

* **Desktop:** `JARVIS_SERVER_URL=http://localhost:8787` in `JARVIS-Desktop/.env` (or `.env.development`) for development - it wins over
  Settings - or **Settings › Phone & server › Server URL**. The PC passes the URL and tokens to the phone over the encrypted link.
* **Android:** `JARVIS_SERVER_URL=…` in `JARVIS-Android/.env` is baked into the build as the default; Settings › PC link › Server URL or the
  PC's URL win. A phone's `localhost` is the phone itself (the emulator maps it to `10.0.2.2`).
* Any spelling works in both apps: `host:8787`, `http(s)://…`, `ws(s)://…/ws`. The relay is always `<URL>/ws`, the API `<URL>/api/…`.
* Both apps have a **Test server** button that shows exactly what fails (address, token, TLS, firewall).

## Hosting it on a server

1. Point a domain at the server, e.g. `jarvis.example.com`.
2. Start JARVIS Server on `127.0.0.1` with `TRUST_PROXY=1`, in front of it **Caddy** (`deploy/Caddyfile`, gets HTTPS by itself) or
   **nginx** (`deploy/nginx.conf`, WebSocket upgrade + long timeouts + no buffering for live streams already set).
3. In the panel, *Network & hosting* › **Public address** = `wss://jarvis.example.com/ws`. The apps adopt it.
4. *Server settings* › **Access tokens** › New, for both tokens. Enter them on the PC (it hands them to the phone).
5. Optional: two-step sign-in under *My account*, extra accounts under *Accounts*.

Docker: `cd deploy && docker compose up -d` (data in the `jarvis-data` volume). systemd: `deploy/jarvis-server.service`.
Cloudflare Tunnel works too: `cloudflared tunnel --url http://127.0.0.1:8787`.

## The super-admin panel

* **Overview** — devices online, open problems (and ones that *came back*), reports today, live phone⇄PC links, memory, CPU, 14-day chart,
  most-hit versions. Live over Server-Sent Events.
* **Devices** — every install with version, OS, link state, safe mode, crashes, queued reports. Label and notes, **block** a device,
  **remote commands**: show a message, send queued reports now, upload the recent log, restart in safe mode, restart the app.
  Commands are delivered with the next check-in and acknowledged.
* **Reports** — filter / search, bulk resolve / ignore / reopen / tag / delete, **"fixed in" version** (a problem that comes back from that
  version or newer reopens as a *regression*; old versions still crashing do not), tags, comments, similar reports, affected devices,
  copy for a ticket, CSV / JSON export.
* **Relay** — rooms with their members (kind, address, connected for), traffic; disconnect a room, ban an address.
* **Live locations** — group counts and ages only.
* **Broadcast & updates** — an announcement shown in the apps, latest version + download link per app ("update available"), oldest
  supported version, a command for every device.
* **Audit log**, **Server log** (live).
* **Network & hosting** — where it listens, the addresses for apps, every adapter, the public address.
* **Server settings** — rotate / clear tokens, maintenance mode, pause reports, limits, banned addresses, retention, backup, purge.
* **Accounts** — several people with roles *owner* / *admin* / *viewer*, disable, reset password or 2-step; **My account** — password, 2-step sign-in (TOTP).

## Settings (environment / `.env`)

| Variable | Default | |
|---|---|---|
| `INTERFACE` (`--interface`) / `HOST` | `all` | Where to listen, see above. |
| `PORT` (`--port`) | `8787` | |
| `PUBLIC_URL` (`--public-url`) | – | `wss://…/ws` the apps should use. Locks the panel field. |
| `DATA_DIR` (`--data`) | `./data` | Reports, devices, settings, accounts. |
| `TRUST_PROXY` | – | `1` behind a reverse proxy. |
| `ADMIN_PASSWORD` | – | Sets the `admin` (owner) password at start. |
| `RELAY_TOKEN`, `REPORT_TOKEN` | – | Lock the tokens (otherwise managed in the panel). |
| `METRICS_TOKEN` | – | Bearer token for `/metrics`. |
| `LAN_BEACON` (`--beacon`) | off | `1`: also announce on the Wi-Fi (UDP 47801). |
| `REPORT_MAX_BYTES`, `MAX_FRAME_BYTES` | 4 MB, 1 MB | |

## API for the apps

```http
POST /api/report            X-Jarvis-Token: <report token, if set>     Content-Encoding: gzip (optional)
{"reports":[{"app":"android","kind":"crash","title":"…","message":"…","stack":"…","logs":"…","note":"…",
             "version":"1.3.0","device":"Xiaomi M2101K7BI","os":"Android 13","install":"ph-…","at":1796500000000}]}
→ 200 {"ok":true,"ids":[…],"accepted":1,"refused":0}     413 {"error":"too_large"} (send fewer at once)

POST /api/hello
{"app":"desktop","install":"…","name":"…","device":"…","os":"…","version":"5.8.0","safeMode":0,
 "link":{"paired":true,"connected":true,"route":"lan","peer":"Redmi Note 10S"},"pending":0,"acks":[{"id":"…","ok":true,"text":"shown"}]}
→ 200 {"ok":true,"commands":[{"id":"…","type":"message","args":{"title":"…","text":"…"}}],
       "announcement":{"text":"…","level":"info"},"latest":{"version":"5.9.0","url":"https://…"},"updateRequired":{"min":"5.6.0"},
       "server":"wss://…/ws","reportMaxBytes":4194304,"helloEverySec":300}
```

`kind`: `crash`, `error`, `issue` (Report a problem), `anr`, `restart`, `log`.

## Tests

`npm test` — relay (forwarding, replace, room full, token, maintenance), large and gzip report batches, 413, regressions, blocked devices,
remote commands, admin roles / CSRF / 2-step, interface resolution, metrics, location groups.
