# JARVIS Relay (Node.js)

The bridge between **JARVIS Desktop** and **JARVIS Android** when they are *not* on the same network. On the same Wi-Fi
the apps talk directly (faster, works without internet) and the relay is not used at all.

* Forwards frames between the two members of a room. It does not process them.
* Frames are **end-to-end encrypted** by the apps (AES-256-GCM, keys made when you paired with the PIN). The relay sees a random
  room id, a hashed device id and ciphertext, and nothing else. Nothing is written to disk.
* Protocol: [`../docs/LINK_PROTOCOL.md`](../docs/LINK_PROTOCOL.md) §9.

## Run it on your PC or a spare machine (LAN / development)

```bash
cd JARVIS-Relay
npm install
npm run lan          # = node src/server.js --lan
```

It prints the LAN URLs, for example `ws://192.168.1.20:8787/ws`, and announces itself on UDP 47801 so JARVIS on a phone on the
same Wi-Fi can fill the address in by itself (Settings › PC link › Relay › "Found on this network").
Open `http://<that-ip>:8787/` in a browser for a status page and `/health` for JSON.

To test the relay path on one Wi-Fi, switch **"Direct connection on this network"** off on the phone (Settings › PC link). The
phone then goes through the relay even though the PC is next to it.

Windows firewall: allow Node.js on *private* networks when Windows asks (or `netsh advfirewall firewall add rule name="JARVIS Relay"
dir=in action=allow protocol=TCP localport=8787`). Phones on mobile data cannot reach a LAN relay, so deploy it for that (below).

## Deploy for use from anywhere

Any host that runs Node 18+ and gives you HTTPS/WSS works (a small VPS behind Caddy/nginx, Render, Railway, Fly.io ...).

```bash
RELAY_TOKEN=$(openssl rand -hex 16) PORT=8787 node src/server.js
```

* Put it behind TLS and use `wss://your-host/ws` in both apps. Set the same **relay token** in both apps.
* Behind a reverse proxy set `TRUST_PROXY=1` so per-IP limits use `X-Forwarded-For`.
* Docker: `docker build -t jarvis-relay . && docker run -p 8787:8787 -e RELAY_TOKEN=... jarvis-relay`

| Env | Default | |
|---|---|---|
| `PORT` / `HOST` | 8787 / 0.0.0.0 | |
| `RELAY_TOKEN` | – | clients must send it (recommended on the internet) |
| `MAX_FRAME_BYTES` | 1048576 | |
| `MAX_CONN_PER_IP` | 20 | |
| `MSG_PER_SEC` | 60 | per connection (file transfers are chunked to stay under it) |
| `TRUST_PROXY` | 0 | |

## Tests

`npm test` starts the relay on a random port and checks joining, forwarding, a full room, replacing a reconnecting device, the token,
bad joins, the per-IP limit and `/health`. The end-to-end test with the real Desktop (Python) and Android (Kotlin) link code is
`../JARVIS-Desktop/tests/test_link_e2e.py`.
