'use strict';
/**
 * JARVIS Link relay (protocol: docs/LINK_PROTOCOL.md §9). Unchanged wire format, so JARVIS Desktop / Android of any version work with it.
 *
 *   C -> relay  {"r":"join","room":"<hex32>","dev":"<hex16>","kind":"desktop","token":"<optional>"}
 *   relay -> C  {"r":"joined","peers":<n>,"version":"3.x"}     then {"r":"peer","state":"online"|"offline","dev":"…"}
 *   afterwards every frame is forwarded unchanged to the other member of the room (max 2; the same dev reconnecting replaces the old socket)
 *
 * Frames are end-to-end encrypted by the apps, so the relay only sees a random room id, a hashed device id and ciphertext. Nothing is stored.
 * v3: the relay attaches to every listening address, follows the runtime settings (token, limits, bans, maintenance), keeps per-room
 * traffic counters for the panel and lets the admin disconnect a room. Pings every 20 s drop dead sockets (phones that lost the network).
 */
const { WebSocketServer, WebSocket } = require('ws');
const { safeEqual } = require('./http');

const HEX32 = /^[0-9a-f]{32}$/;
const HEX16 = /^[0-9a-f]{16}$/;

function createRelay(opts) {
  const o = {
    version: opts.version,
    settings: opts.settings,                     // createSettings(): token, limits, bans, maintenance
    maxFrameBytes: opts.maxFrameBytes || 1024 * 1024,
    heartbeatMs: opts.heartbeatMs || 20000,
    joinTimeoutMs: opts.joinTimeoutMs || 10000,
    clientIp: opts.clientIp,
    log: opts.log || (() => {}),
    onEvent: opts.onEvent || (() => {}),
  };
  const started = Date.now();
  const rooms = new Map();          // room -> {members: Map(dev -> ws), created, frames, bytes}
  const perIp = new Map();
  const counters = { connections: 0, forwarded: 0, bytes: 0, rejected: 0, peakClients: 0 };
  const wss = new WebSocketServer({ noServer: true, maxPayload: o.maxFrameBytes, perMessageDeflate: false });
  const s = () => o.settings.get();

  function attach(server) {
    server.on('upgrade', (req, socket, head) => {
      const url = (req.url || '').split('?')[0];
      if (url !== '/ws') { socket.end('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n'); return; }
      const ip = o.clientIp(req);
      if (o.settings.isBanned(ip)) { counters.rejected++; socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n'); return; }
      if ((perIp.get(ip) || 0) >= (s().limits.relayConnPerIp || 20)) {
        counters.rejected++;
        socket.end('HTTP/1.1 429 Too Many Requests\r\nConnection: close\r\n\r\n');
        return;
      }
      wss.handleUpgrade(req, socket, head, (ws) => {
        perIp.set(ip, (perIp.get(ip) || 0) + 1);
        ws._ip = ip;
        wss.emit('connection', ws, req);
      });
    });
  }

  const send = (ws, obj) => { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj)); };

  function leave(ws) {
    if (!ws._room) return;
    const room = rooms.get(ws._room);
    if (room && room.members.get(ws._dev) === ws) {
      room.members.delete(ws._dev);
      for (const other of room.members.values()) send(other, { r: 'peer', state: 'offline', dev: ws._dev });
      if (room.members.size === 0) rooms.delete(ws._room);
    }
    ws._room = null;
  }

  wss.on('connection', (ws) => {
    counters.connections++;
    counters.peakClients = Math.max(counters.peakClients, wss.clients.size);
    ws._alive = true; ws._room = null; ws._dev = null; ws._since = Date.now();
    const rate = () => s().limits.relayMsgPerSec || 80;
    ws._bucket = { tokens: rate(), at: Date.now() };
    ws.on('pong', () => { ws._alive = true; });
    const joinTimer = setTimeout(() => { if (!ws._room) ws.close(4008, 'join timeout'); }, o.joinTimeoutMs);

    ws.on('message', (data, isBinary) => {
      ws._alive = true;
      const now = Date.now();
      const b = ws._bucket;
      b.tokens = Math.min(rate(), b.tokens + ((now - b.at) / 1000) * rate());
      b.at = now;
      if (b.tokens < 1) { send(ws, { r: 'error', code: 'rate' }); return; }
      b.tokens -= 1;

      if (!ws._room) {
        let msg = null;
        try { msg = JSON.parse(data.toString('utf8')); } catch (e) { /* not json */ }
        if (!msg || msg.r !== 'join') { send(ws, { r: 'error', code: 'join_first' }); ws.close(4001, 'join first'); return; }
        const token = s().relayToken;
        if (token && !safeEqual(msg.token, token)) { counters.rejected++; send(ws, { r: 'error', code: 'token' }); ws.close(4003, 'bad token'); return; }
        const roomId = String(msg.room || '').toLowerCase();
        const dev = String(msg.dev || '').toLowerCase();
        if (!HEX32.test(roomId) || !HEX16.test(dev)) { send(ws, { r: 'error', code: 'bad_join' }); ws.close(4002, 'bad join'); return; }
        let room = rooms.get(roomId);
        if (!room && s().maintenance) { send(ws, { r: 'error', code: 'maintenance' }); ws.close(4013, 'maintenance'); return; }
        if (!room) { room = { members: new Map(), created: Date.now(), frames: 0, bytes: 0 }; rooms.set(roomId, room); }
        const old = room.members.get(dev);
        if (old && old !== ws) { old._room = null; old.close(4009, 'replaced'); }
        else if (!old && room.members.size >= 2) {
          counters.rejected++;
          send(ws, { r: 'error', code: 'room_full' });
          ws.close(4004, 'room full');
          return;
        }
        room.members.set(dev, ws);
        ws._room = roomId; ws._dev = dev; ws._kind = String(msg.kind || '').slice(0, 16).replace(/[^a-z0-9_-]/gi, '');
        clearTimeout(joinTimer);
        const others = [...room.members.entries()].filter(([d]) => d !== dev);
        send(ws, { r: 'joined', peers: others.length, version: o.version });
        for (const [d, other] of others) {
          send(other, { r: 'peer', state: 'online', dev });
          send(ws, { r: 'peer', state: 'online', dev: d });
        }
        return;
      }
      const room = rooms.get(ws._room);
      if (!room) return;
      for (const [d, other] of room.members) {
        if (d !== ws._dev && other.readyState === WebSocket.OPEN) {
          other.send(data, { binary: isBinary });
          counters.forwarded++; counters.bytes += data.length || 0; room.frames++; room.bytes += data.length || 0;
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
    return { rooms: rooms.size, clients: wss.clients.size, uptimeSec: Math.round((Date.now() - started) / 1000), ...counters,
      paired: [...rooms.values()].filter((r) => r.members.size === 2).length };
  }

  /** For the panel: room ids are shortened; members show only their kind (desktop / android) and how long they are connected. */
  function overview() {
    const now = Date.now();
    return [...rooms].map(([id, r]) => ({
      id: id.slice(0, 8), full: id, members: [...r.members.values()].map((w) => ({ kind: w._kind || '?', sinceSec: Math.round((now - w._since) / 1000), ip: w._ip })),
      ageSec: Math.round((now - r.created) / 1000), frames: r.frames, kb: Math.round(r.bytes / 1024),
    })).sort((a, b) => b.frames - a.frames);
  }

  function kick(roomId) {
    const r = rooms.get(roomId);
    if (!r) return false;
    for (const w of r.members.values()) w.close(4010, 'closed by admin');
    rooms.delete(roomId);
    return true;
  }

  function kickIp(ip) { let n = 0; for (const w of wss.clients) if (w._ip === ip) { w.close(4011, 'blocked'); n++; } return n; }

  function close() {
    clearInterval(beat);
    for (const ws of wss.clients) ws.terminate();
    return new Promise((resolve) => wss.close(() => resolve()));
  }

  return { attach, stats, overview, kick, kickIp, close, wss };
}

module.exports = { createRelay };
