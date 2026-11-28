#!/usr/bin/env node
'use strict';
/**
 * JARVIS Link relay (protocol: ../docs/LINK_PROTOCOL.md §9).
 *
 * JARVIS Desktop and JARVIS Android talk directly on the same Wi-Fi. When they can't (phone on mobile data, different
 * networks), both connect here and join a "room". The relay forwards every frame unchanged to the other member of the room.
 * Frames are end-to-end encrypted by the apps (AES-256-GCM with keys made at pairing), so the relay only ever sees a random
 * room id, a hashed device id and ciphertext. Nothing is stored; empty rooms are forgotten.
 *
 *   node src/server.js            listen on 0.0.0.0:8787 (PORT / HOST env)
 *   node src/server.js --lan      also print the LAN URLs and announce the relay on UDP 47801 for dev phones on the same Wi-Fi
 *
 * Env: PORT, HOST, RELAY_TOKEN (clients must send it), MAX_FRAME_BYTES (1 MiB), MAX_CONN_PER_IP (20), MSG_PER_SEC (60),
 *      LAN_BEACON (on with --lan), TRUST_PROXY=1 (use X-Forwarded-For behind a reverse proxy for per-IP limits).
 */
const http = require('http');
const os = require('os');
const dgram = require('dgram');
const crypto = require('crypto');
const { WebSocketServer, WebSocket } = require('ws');

const VERSION = '1.0.0';
const HEX32 = /^[0-9a-f]{32}$/;
const HEX16 = /^[0-9a-f]{16}$/;

function lanAddresses() {
  const out = [];
  for (const [name, list] of Object.entries(os.networkInterfaces())) {
    for (const a of list || []) {
      if (a.family === 'IPv4' && !a.internal) out.push({ name, address: a.address, netmask: a.netmask });
    }
  }
  return out;
}

function broadcastFor(address, netmask) {
  const ip = address.split('.').map(Number);
  const mask = netmask.split('.').map(Number);
  return ip.map((b, i) => (b & mask[i]) | (~mask[i] & 255)).join('.');
}

function timingSafeEqualStr(a, b) {
  const x = Buffer.from(String(a || ''));
  const y = Buffer.from(String(b || ''));
  if (x.length !== y.length) return false;
  return crypto.timingSafeEqual(x, y);
}

/**
 * Builds a relay. Returns { server, wss, listen(port, host) -> Promise<port>, close() -> Promise, stats() }.
 * Options: token, maxFrameBytes, maxConnPerIp, msgPerSec, heartbeatMs, trustProxy, log(fn)
 */
function createRelay(opts = {}) {
  const o = {
    token: opts.token || '',
    maxFrameBytes: opts.maxFrameBytes || 1024 * 1024,
    maxConnPerIp: opts.maxConnPerIp || 20,
    msgPerSec: opts.msgPerSec || 60,
    heartbeatMs: opts.heartbeatMs || 20000,
    joinTimeoutMs: opts.joinTimeoutMs || 10000,
    trustProxy: !!opts.trustProxy,
    log: opts.log || ((...a) => console.log(new Date().toISOString(), ...a)),
  };
  const started = Date.now();
  /** room id -> Map(dev -> ws) */
  const rooms = new Map();
  const perIp = new Map();
  const counters = { connections: 0, forwarded: 0, rejected: 0 };

  const server = http.createServer((req, res) => {
    const url = (req.url || '/').split('?')[0];
    if (url === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify({ ok: true, version: VERSION, ...stats() }));
      return;
    }
    if (url === '/' || url === '/index.html') {
      const s = stats();
      const lan = lanAddresses().map((a) => `<li><code>ws://${a.address}:${server.address().port}/ws</code> (${a.name})</li>`).join('');
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JARVIS Relay</title><style>body{font:15px/1.5 system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#1d2433}
code{background:#eef1f6;padding:2px 6px;border-radius:6px}h1{font-size:22px}.k{color:#5b6475}</style>
<h1>JARVIS Relay <span class="k">v${VERSION}</span></h1>
<p>Forwards end-to-end encrypted frames between a paired JARVIS Desktop and JARVIS Android. It cannot read them.</p>
<p><b>${s.rooms}</b> rooms · <b>${s.clients}</b> clients · up ${Math.round(s.uptimeSec / 60)} min · ${o.token ? 'token required' : 'no token'}</p>
<p class="k">Addresses on this machine (use one of them as the relay URL in JARVIS while testing on the same Wi-Fi):</p><ul>${lan}</ul>`);
      return;
    }
    res.writeHead(404, { 'Content-Type': 'text/plain' });
    res.end('not found');
  });

  const wss = new WebSocketServer({ noServer: true, maxPayload: o.maxFrameBytes, perMessageDeflate: false });

  function clientIp(req) {
    if (o.trustProxy) {
      const f = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
      if (f) return f;
    }
    return req.socket.remoteAddress || '?';
  }

  server.on('upgrade', (req, socket, head) => {
    const url = (req.url || '').split('?')[0];
    if (url !== '/ws') {
      socket.write('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n');
      socket.destroy();
      return;
    }
    const ip = clientIp(req);
    const n = perIp.get(ip) || 0;
    if (n >= o.maxConnPerIp) {
      counters.rejected++;
      socket.write('HTTP/1.1 429 Too Many Requests\r\nConnection: close\r\n\r\n');
      socket.destroy();
      return;
    }
    wss.handleUpgrade(req, socket, head, (ws) => {
      perIp.set(ip, (perIp.get(ip) || 0) + 1);
      ws._ip = ip;
      wss.emit('connection', ws, req);
    });
  });

  function send(ws, obj) {
    if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
  }

  function members(room) { return rooms.get(room) || new Map(); }

  function leave(ws) {
    if (!ws._room) return;
    const m = rooms.get(ws._room);
    if (m && m.get(ws._dev) === ws) {
      m.delete(ws._dev);
      for (const other of m.values()) send(other, { r: 'peer', state: 'offline', dev: ws._dev });
      if (m.size === 0) rooms.delete(ws._room);
    }
    ws._room = null;
  }

  wss.on('connection', (ws) => {
    counters.connections++;
    ws._alive = true;
    ws._room = null;
    ws._dev = null;
    ws._bucket = { tokens: o.msgPerSec, at: Date.now() };
    ws.on('pong', () => { ws._alive = true; });
    const joinTimer = setTimeout(() => { if (!ws._room) ws.close(4008, 'join timeout'); }, o.joinTimeoutMs);

    ws.on('message', (data, isBinary) => {
      ws._alive = true;
      // token bucket per connection
      const now = Date.now();
      const b = ws._bucket;
      b.tokens = Math.min(o.msgPerSec, b.tokens + ((now - b.at) / 1000) * o.msgPerSec);
      b.at = now;
      if (b.tokens < 1) { send(ws, { r: 'error', code: 'rate' }); return; }
      b.tokens -= 1;

      if (!ws._room) {
        let msg;
        try { msg = JSON.parse(isBinary ? data.toString('utf8') : data.toString()); } catch (e) { msg = null; }
        if (!msg || msg.r !== 'join') { send(ws, { r: 'error', code: 'join_first' }); ws.close(4001, 'join first'); return; }
        if (o.token && !timingSafeEqualStr(msg.token, o.token)) { counters.rejected++; send(ws, { r: 'error', code: 'token' }); ws.close(4003, 'bad token'); return; }
        const room = String(msg.room || '').toLowerCase();
        const dev = String(msg.dev || '').toLowerCase();
        if (!HEX32.test(room) || !HEX16.test(dev)) { send(ws, { r: 'error', code: 'bad_join' }); ws.close(4002, 'bad join'); return; }
        let m = rooms.get(room);
        if (!m) { m = new Map(); rooms.set(room, m); }
        const old = m.get(dev);
        if (old && old !== ws) {            // the same device reconnected: the new socket wins
          old._room = null;
          old.close(4009, 'replaced');
        } else if (!old && m.size >= 2) {
          counters.rejected++;
          send(ws, { r: 'error', code: 'room_full' });
          ws.close(4004, 'room full');
          return;
        }
        m.set(dev, ws);
        ws._room = room;
        ws._dev = dev;
        ws._kind = String(msg.kind || '').slice(0, 16);
        clearTimeout(joinTimer);
        const others = [...m.entries()].filter(([d]) => d !== dev);
        send(ws, { r: 'joined', peers: others.length, version: VERSION });
        for (const [d, other] of others) {
          send(other, { r: 'peer', state: 'online', dev });
          send(ws, { r: 'peer', state: 'online', dev: d });
        }
        return;
      }
      // forward unchanged to the other member(s)
      const m = members(ws._room);
      for (const [d, other] of m) {
        if (d !== ws._dev && other.readyState === WebSocket.OPEN) {
          other.send(data, { binary: isBinary });
          counters.forwarded++;
        }
      }
    });

    ws.on('close', () => {
      clearTimeout(joinTimer);
      leave(ws);
      const n = (perIp.get(ws._ip) || 1) - 1;
      if (n <= 0) perIp.delete(ws._ip); else perIp.set(ws._ip, n);
    });
    ws.on('error', () => {});
  });

  const beat = setInterval(() => {
    for (const ws of wss.clients) {
      if (!ws._alive) { ws.terminate(); continue; }
      ws._alive = false;
      try { ws.ping(); } catch (e) { /* closed */ }
    }
  }, o.heartbeatMs);
  beat.unref();

  function stats() {
    return { rooms: rooms.size, clients: wss.clients.size, uptimeSec: Math.round((Date.now() - started) / 1000), ...counters };
  }

  function listen(port = 8787, host = '0.0.0.0') {
    return new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, host, () => resolve(server.address().port));
    });
  }

  function close() {
    clearInterval(beat);
    for (const ws of wss.clients) ws.terminate();
    return new Promise((resolve) => wss.close(() => server.close(() => resolve())));
  }

  return { server, wss, listen, close, stats };
}

/** Announces the relay URL on UDP 47801 so a JARVIS app on the same Wi-Fi can fill it in by itself (dev only). */
function startLanBeacon(port, log) {
  const sock = dgram.createSocket({ type: 'udp4', reuseAddr: true });
  sock.on('error', (e) => log('LAN beacon error:', e.message));
  sock.bind(() => {
    sock.setBroadcast(true);
    const tick = () => {
      for (const a of lanAddresses()) {
        const msg = Buffer.from(JSON.stringify({ jl: 1, t: 'relay', url: `ws://${a.address}:${port}/ws`, name: os.hostname() }));
        for (const dst of new Set([broadcastFor(a.address, a.netmask), '255.255.255.255'])) {
          sock.send(msg, 47801, dst, () => {});
        }
      }
    };
    tick();
    setInterval(tick, 5000).unref();
  });
  return sock;
}

if (require.main === module) {
  const lan = process.argv.includes('--lan') || process.env.LAN_BEACON === '1';
  const port = Number(process.env.PORT || 8787);
  const host = process.env.HOST || '0.0.0.0';
  const relay = createRelay({
    token: process.env.RELAY_TOKEN || '',
    maxFrameBytes: Number(process.env.MAX_FRAME_BYTES || 1024 * 1024),
    maxConnPerIp: Number(process.env.MAX_CONN_PER_IP || 20),
    msgPerSec: Number(process.env.MSG_PER_SEC || 60),
    trustProxy: process.env.TRUST_PROXY === '1',
  });
  relay.listen(port, host).then((p) => {
    console.log(`JARVIS Relay v${VERSION} listening on ${host}:${p}  (health: http://localhost:${p}/health)`);
    console.log(process.env.RELAY_TOKEN ? 'Clients must send RELAY_TOKEN.' : 'No RELAY_TOKEN set: anyone who can reach this port can use it (frames stay encrypted).');
    if (lan) {
      for (const a of lanAddresses()) console.log(`  LAN: ws://${a.address}:${p}/ws   (${a.name})`);
      startLanBeacon(p, console.log);
      console.log('  Announcing the relay on UDP 47801 (dev): JARVIS apps on this Wi-Fi can pick it up in Settings › Link.');
    }
  }).catch((e) => { console.error('Could not start:', e.message); process.exit(1); });
  const stop = () => relay.close().then(() => process.exit(0));
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

module.exports = { createRelay, startLanBeacon, lanAddresses, broadcastFor, VERSION };
