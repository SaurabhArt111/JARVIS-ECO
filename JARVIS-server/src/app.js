#!/usr/bin/env node
'use strict';
/**
 * JARVIS-Server: one Node process that does everything the apps need from a server.
 *
 *   /ws                     JARVIS Link relay (end-to-end encrypted frames; src/relay.js)
 *   /health                 liveness + counters (used by Docker / the supervisor)
 *   POST /api/report        crash / error / issue reports from JARVIS Desktop and JARVIS Android
 *   POST /api/hello         device check-in (every few minutes): the admin panel's Devices page
 *   /api/loc/...            end-to-end encrypted live-location groups (src/locations.js)
 *   /admin                  super-admin panel: every report, issue, restart and server event (src/admin.js)
 *
 * Environment: PORT (8787), HOST (0.0.0.0), DATA_DIR (./data), RELAY_TOKEN, REPORT_TOKEN, ADMIN_PASSWORD, TRUST_PROXY=1, LAN_BEACON=1,
 *              MAX_FRAME_BYTES, MAX_CONN_PER_IP, MSG_PER_SEC.  Run it under src/supervisor.js (npm start) to restart it after a crash.
 */
const path = require('path');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const { createRelay, startLanBeacon, lanAddresses, VERSION } = require('./relay');
const { createStore } = require('./store');
const { createLocations } = require('./locations');
const { createDevices } = require('./devices');
const admin = require('./admin');

const MAX_BODY = 96 * 1024;

function readBody(req, limit = MAX_BODY) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > limit) { reject(Object.assign(new Error('too_large'), { status: 413 })); req.destroy(); return; }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

async function readJson(req, limit) {
  const raw = await readBody(req, limit);
  if (!raw) return {};
  try { return JSON.parse(raw); } catch (e) { throw Object.assign(new Error('bad_json'), { status: 400 }); }
}

function send(res, status, body, headers = {}) {
  const isStr = typeof body === 'string';
  res.writeHead(status, { 'Content-Type': isStr ? 'text/plain; charset=utf-8' : 'application/json', 'Cache-Control': 'no-store', ...headers });
  res.end(isStr ? body : JSON.stringify(body));
}

/** Simple fixed-window limiter: allow(key) is false once `max` hits happened in the current `windowMs`. */
function limiter(max, windowMs) {
  const hits = new Map();
  const t = setInterval(() => hits.clear(), windowMs);
  t.unref();
  return { allow(key) { const n = (hits.get(key) || 0) + 1; hits.set(key, n); return n <= max; }, close: () => clearInterval(t) };
}

function clientIp(req, trustProxy) {
  if (trustProxy) {
    const xf = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
    if (xf) return xf;
  }
  return (req.socket && req.socket.remoteAddress) || '';
}

function safeEqual(a, b) {
  const x = Buffer.from(String(a || ''));
  const y = Buffer.from(String(b || ''));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
}

/**
 * Builds the whole server. Options: everything createRelay takes, plus dataDir, reportToken, adminPassword.
 * Returns { relay, store, locations, listen, close, adminPasswordCreated }.
 */
function createServer(opts = {}) {
  const dataDir = opts.dataDir || path.join(process.cwd(), 'data');
  const store = createStore(dataDir);
  const locations = createLocations();
  const devices = createDevices(dataDir);
  const helloLimit = limiter(opts.hellosPerMin || 30, 60000);
  const reportLimit = limiter(opts.reportsPerMin || 30, 60000);
  const locLimit = limiter(opts.locPerMin || 120, 60000);
  const created = store.ensureAdmin(opts.adminPassword || '');
  const panel = admin.createAdmin({ store, locations, devices, dataDir, trustProxy: !!opts.trustProxy, version: VERSION, getRelayStats: () => relay.stats(),
    getConfig: () => ({ relayToken: !!opts.token, reportToken: !!opts.reportToken, lanBeacon: !!opts.lanBeacon, trustProxy: !!opts.trustProxy }) });
  const log = opts.log || ((...a) => console.log(new Date().toISOString(), ...a));

  function handle(req, res, url) {
    if (url === '/admin' || url.startsWith('/admin/')) { panel.handle(req, res, url); return true; }

    if (url === '/api/report') {
      if (req.method !== 'POST') { send(res, 405, { error: 'method' }); return true; }
      const ip = clientIp(req, opts.trustProxy);
      if (opts.reportToken && !safeEqual(req.headers['x-jarvis-token'], opts.reportToken)) { send(res, 401, { error: 'token' }); return true; }
      if (!reportLimit.allow(ip)) { send(res, 429, { error: 'slow_down' }); return true; }
      readJson(req).then((body) => {
        const list = Array.isArray(body.reports) ? body.reports.slice(0, 20) : [body];
        const ids = list.map((r) => store.addReport(r || {}, { ip }).id);
        for (const r of list) if (r && r.kind === 'crash' && r.install) devices.noteCrash(String(r.install));
        if (list.some((r) => r && r.kind === 'crash')) store.event('crash', `${list[0].app || 'app'} crashed: ${String(list[0].title || '').slice(0, 120)}`);
        send(res, 200, { ok: true, ids });
      }).catch((e) => send(res, e.status || 400, { error: e.message }));
      return true;
    }

    if (url === '/api/hello') {
      if (req.method !== 'POST') { send(res, 405, { error: 'method' }); return true; }
      const ip = clientIp(req, opts.trustProxy);
      if (opts.reportToken && !safeEqual(req.headers['x-jarvis-token'], opts.reportToken)) { send(res, 401, { error: 'token' }); return true; }
      if (!helloLimit.allow(ip)) { send(res, 429, { error: 'slow_down' }); return true; }
      readJson(req, 8 * 1024).then((b) => { const r = devices.hello(b || {}, ip); send(res, r.status, r.body); }).catch((e) => send(res, e.status || 400, { error: e.message }));
      return true;
    }

    if (url.startsWith('/api/loc/')) {
      const ip = clientIp(req, opts.trustProxy);
      if (opts.token && !safeEqual(req.headers['x-jarvis-token'], opts.token)) { send(res, 401, { error: 'token' }); return true; }
      if (!locLimit.allow(ip)) { send(res, 429, { error: 'slow_down' }); return true; }
      const parts = url.split('/').filter(Boolean); // api, loc, gid, [member]
      const gid = parts[2] || '';
      if (req.method === 'GET' && parts.length === 3) { const r = locations.list(gid); send(res, r.status, r.body); return true; }
      if (req.method === 'GET' && parts.length === 4 && parts[3] === 'stream') { const r = locations.stream(gid, req, res); if (r) send(res, r.status, r.body); return true; }
      if (req.method === 'DELETE' && parts.length === 4) { const r = locations.leave(gid, parts[3]); send(res, r.status, r.body); return true; }
      if (req.method === 'POST' && parts.length === 3) {
        readJson(req, 16 * 1024).then((b) => { const r = locations.update(gid, String(b.member || ''), b.blob, b.ttl); send(res, r.status, r.body); })
          .catch((e) => send(res, e.status || 400, { error: e.message }));
        return true;
      }
      send(res, 404, { error: 'not_found' });
      return true;
    }
    return false;
  }

  const relay = createRelay({ ...opts, handle, log });
  store.event('start', `JARVIS Server v${VERSION} started (pid ${process.pid}${process.env.JARVIS_RESTARTS ? `, restart #${process.env.JARVIS_RESTARTS}` : ''})`);

  return {
    relay, store, locations, devices,
    adminPasswordCreated: created,
    listen: (port, host) => relay.listen(port, host),
    close: () => { reportLimit.close(); locLimit.close(); helloLimit.close(); locations.close(); devices.close(); panel.close(); return relay.close(); },
  };
}

// ------------------------------------------------------------------------------------------------ CLI
if (require.main === module) {
  // v2.1: the LAN beacon is on by default, so JARVIS apps on the same Wi-Fi find this server by themselves (LAN_BEACON=0 turns it off).
  const lan = process.argv.includes('--lan') || process.env.LAN_BEACON !== '0';
  const port = Number(process.env.PORT || 8787);
  const host = process.env.HOST || '0.0.0.0';
  const dataDir = process.env.DATA_DIR || path.join(__dirname, '..', 'data');
  const app = createServer({
    dataDir,
    token: process.env.RELAY_TOKEN || '',
    reportToken: process.env.REPORT_TOKEN || '',
    adminPassword: process.env.ADMIN_PASSWORD || '',
    maxFrameBytes: Number(process.env.MAX_FRAME_BYTES || 1024 * 1024),
    maxConnPerIp: Number(process.env.MAX_CONN_PER_IP || 20),
    msgPerSec: Number(process.env.MSG_PER_SEC || 60),
    trustProxy: process.env.TRUST_PROXY === '1',
    lanBeacon: lan,
  });

  // Never die silently: record the crash for the admin panel, then exit non-zero so the supervisor / Docker / systemd restarts us.
  const fatal = (kind) => (err) => {
    const e = err instanceof Error ? err : new Error(String(err));
    console.error(`[${kind}]`, e.stack || e);
    try {
      app.store.addReport({ app: 'server', kind: 'crash', title: `${kind}: ${e.message}`, message: e.message, stack: e.stack, version: VERSION, device: os.hostname(), os: `${process.platform} node ${process.version}` });
      app.store.event('crash', `${kind}: ${e.message}`);
    } catch (x) { /* the disk itself may be the problem */ }
    process.exit(1);
  };
  process.on('uncaughtException', fatal('uncaughtException'));
  process.on('unhandledRejection', fatal('unhandledRejection'));

  app.listen(port, host).then((p) => {
    console.log(`JARVIS Server v${VERSION} listening on ${host}:${p}`);
    console.log(`  health: http://localhost:${p}/health     admin: http://localhost:${p}/admin`);
    if (app.adminPasswordCreated) {
      console.log(`  Admin password (shown once, stored hashed in ${path.join(dataDir, 'admin.json')}): ${app.adminPasswordCreated}`);
      try { fs.writeFileSync(path.join(dataDir, 'FIRST_ADMIN_PASSWORD.txt'), app.adminPasswordCreated + '\nDelete this file after you log in and change the password.\n', { mode: 0o600 }); } catch (e) { /* ignore */ }
    }
    console.log(process.env.RELAY_TOKEN ? '  Clients must send RELAY_TOKEN.' : '  No RELAY_TOKEN set: anyone who can reach this port can relay (frames stay end-to-end encrypted).');
    if (lan) {
      for (const a of lanAddresses()) console.log(`  LAN: ws://${a.address}:${p}/ws   (${a.name})`);
      startLanBeacon(p, console.log);
      console.log('  Announcing on UDP 47801 (dev): JARVIS apps on this Wi-Fi can pick the server up in Settings › Link.');
    }
    if (process.send) process.send({ ready: true });
  }).catch((e) => { console.error('Could not start:', e.message); process.exit(1); });

  // Heartbeat for the supervisor: if the event loop locks up, the supervisor stops hearing this and restarts the process.
  if (process.send) setInterval(() => { try { process.send({ beat: Date.now() }); } catch (e) { /* parent gone */ } }, 5000).unref();

  const stop = () => app.close().then(() => process.exit(0));
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

module.exports = { createServer, VERSION };
