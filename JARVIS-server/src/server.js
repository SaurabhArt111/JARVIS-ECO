'use strict';
/**
 * JARVIS-Server v3: everything the JARVIS apps need from a server, in one Node process with one dependency (ws).
 *
 *   /ws                      Link relay (end-to-end encrypted frames)                                  src/relay.js
 *   POST /api/report         crash / error / issue reports (single or {reports:[…]}, gzip allowed, up to REPORT_MAX_BYTES)
 *   POST /api/hello          device check-in; the answer carries remote commands, the announcement and update info
 *   GET  /api/info           what this server is (the apps' "Test server" button)
 *   /api/loc/<gid>[...]      end-to-end encrypted live-location groups                                  src/locations.js
 *   /admin                   super-admin panel                                                          src/admin.js + public/admin.html
 *   /health  /ready          liveness (Docker, uptime monitors) and readiness
 *   /metrics                 Prometheus text (METRICS_TOKEN as a bearer token, or from a private address when no token is set)
 */
const http = require('http');
const os = require('os');
const path = require('path');
const { readJson, send, sendError, clientIp, limiter, safeEqual, isPrivateIp, HttpError } = require('./http');
const { createStore } = require('./store');
const { createDevices } = require('./devices');
const { createLocations } = require('./locations');
const { createSettings } = require('./settings');
const { createAuth } = require('./auth');
const { createRelay } = require('./relay');
const { createAdmin } = require('./admin');
const net = require('./net');

const VERSION = require('../package.json').version;

function createLogger(echo = true) {
  const ring = [];
  const listeners = new Set();
  function log(level, ...parts) {
    const line = { at: Date.now(), level, text: parts.map((p) => (p instanceof Error ? p.stack || p.message : typeof p === 'string' ? p : JSON.stringify(p))).join(' ') };
    ring.push(line);
    if (ring.length > 1000) ring.shift();
    if (echo) (level === 'error' ? console.error : console.log)(new Date(line.at).toISOString(), level.toUpperCase().padEnd(5), line.text);
    for (const fn of listeners) { try { fn(line); } catch (e) { /* gone */ } }
  }
  log.tail = (n = 300) => ring.slice(-n);
  log.on = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };
  return log;
}

/**
 * opts: dataDir, trustProxy, adminPassword, reportMaxBytes, metricsToken, maxFrameBytes, heartbeatMs, quiet,
 *       env: {relayToken, reportToken, publicUrl} (environment values that lock the matching runtime setting)
 */
function createServer(opts = {}) {
  const dataDir = opts.dataDir || path.join(process.cwd(), 'data');
  const log = opts.log || createLogger(!opts.quiet);
  const settings = createSettings(dataDir, opts.env || {});
  const store = createStore(dataDir, { maxReports: opts.maxReports });
  const devices = createDevices(dataDir);
  const locations = createLocations();
  const auth = createAuth(dataDir, { envPassword: opts.adminPassword || '' });
  const ipOf = (req) => clientIp(req, !!opts.trustProxy);
  const reportMax = opts.reportMaxBytes || 4 * 1024 * 1024;
  const started = Date.now();
  const servers = [];
  let binds = [];
  let port = 0;
  let beacon = null;

  const S = () => settings.get();
  const reportLimit = limiter(() => S().limits.reportsPerMin || 60, 60000);
  const helloLimit = limiter(() => S().limits.hellosPerMin || 60, 60000);
  const locLimit = limiter(240, 60000);
  const counters = { reportsIn: 0, reportsRejected: 0, hellos: 0, requests: 0 };

  const relay = createRelay({ version: VERSION, settings, clientIp: ipOf, maxFrameBytes: opts.maxFrameBytes, heartbeatMs: opts.heartbeatMs, log });
  const admin = createAdmin({ store, devices, locations, settings, auth, relay, log, dataDir, version: VERSION, trustProxy: !!opts.trustProxy,
    info: () => ({ binds, port, urls: net.reachableUrls(binds, port, false), interfaces: net.interfaces(), started, counters, beacon: !!beacon }) });

  function reportToken(req) { return req.headers['x-jarvis-token'] || String(req.headers.authorization || '').replace(/^Bearer\s+/i, ''); }

  /** Answer for the apps: what the super-admin wants them to know. */
  function appNotice(app, version) {
    const st = S();
    const out = {};
    if (st.announcement && st.announcement.text && (!st.announcement.until || st.announcement.until > Date.now())) out.announcement = st.announcement;
    const latest = st.latest && st.latest[app];
    if (latest && latest.version) out.latest = latest;
    const min = st.minVersion && st.minVersion[app];
    if (min && version && require('./store').cmpVersion(version, min) < 0) out.updateRequired = { min, url: latest ? latest.url : '' };
    if (st.publicUrl) out.server = st.publicUrl;
    return out;
  }

  async function route(req, res) {
    counters.requests++;
    const url = (req.url || '/').split('?')[0];
    const ip = ipOf(req);
    if (url.startsWith('/admin')) return admin.handle(req, res, url);
    if (settings.isBanned(ip) && url.startsWith('/api/')) return send(res, 403, { ok: false, error: 'banned' });

    if (url === '/health') {
      const r = relay.stats();
      return send(res, 200, { ok: true, version: VERSION, uptimeSec: Math.round((Date.now() - started) / 1000), rooms: r.rooms, clients: r.clients, forwarded: r.forwarded });
    }
    if (url === '/ready') return send(res, servers.length ? 200 : 503, { ok: servers.length > 0 });

    if (url === '/api/info') {
      const st = S();
      return send(res, 200, { ok: true, name: 'JARVIS Server', version: VERSION, publicUrl: st.publicUrl || '', relayTokenRequired: !!st.relayToken,
        reportTokenRequired: !!st.reportToken, maintenance: !!st.maintenance, acceptReports: st.acceptReports !== false, reportMaxBytes: reportMax,
        serverTime: Date.now(), yourIp: ip });
    }

    if (url === '/api/report') {
      if (req.method !== 'POST') return send(res, 405, { ok: false, error: 'method' });
      const st = S();
      if (st.reportToken && !safeEqual(reportToken(req), st.reportToken)) { counters.reportsRejected++; return send(res, 401, { ok: false, error: 'token' }); }
      if (st.acceptReports === false) return send(res, 503, { ok: false, error: 'paused', retryAfterSec: 600 }, { 'Retry-After': '600' });
      if (!reportLimit.allow(ip)) return send(res, 429, { ok: false, error: 'slow_down', retryAfterSec: 60 }, { 'Retry-After': '60' });
      const body = await readJson(req, reportMax);
      const list = (Array.isArray(body.reports) ? body.reports : [body]).filter((r) => r && typeof r === 'object').slice(0, 50);
      const ids = [];
      let refused = 0;
      for (const r of list) {
        if (r.install && devices.isBlocked(r.install)) { refused++; ids.push(null); continue; }
        const { report, isNew, regression } = store.addReport(r, { ip });
        ids.push(report.id);
        counters.reportsIn++;
        if (r.kind === 'crash' && r.install) devices.noteCrash(String(r.install));
        if (isNew && report.kind === 'crash') store.event('crash', `${report.app} ${report.version}: ${report.title.slice(0, 140)}`, { report: report.id });
        if (regression) store.event('regression', `Came back: ${report.app} ${report.version} - ${report.title.slice(0, 140)}`, { report: report.id });
      }
      return send(res, 200, { ok: true, ids, accepted: ids.filter(Boolean).length, refused });
    }

    if (url === '/api/hello') {
      if (req.method !== 'POST') return send(res, 405, { ok: false, error: 'method' });
      const st = S();
      if (st.reportToken && !safeEqual(reportToken(req), st.reportToken)) return send(res, 401, { ok: false, error: 'token' });
      if (!helloLimit.allow(ip)) return send(res, 429, { ok: false, error: 'slow_down' });
      const b = await readJson(req, 32 * 1024);
      const r = devices.hello(b || {}, ip);
      counters.hellos++;
      if (r.status === 200) Object.assign(r.body, appNotice(b.app, b.version), { reportMaxBytes: reportMax, helloEverySec: 300 });
      return send(res, r.status, r.body);
    }

    if (url.startsWith('/api/loc/')) {
      if (S().relayToken && !safeEqual(req.headers['x-jarvis-token'], S().relayToken)) return send(res, 401, { ok: false, error: 'token' });
      if (!locLimit.allow(ip)) return send(res, 429, { ok: false, error: 'slow_down' });
      const parts = url.split('/').filter(Boolean);
      const gid = parts[2] || '';
      if (req.method === 'GET' && parts.length === 3) { const r = locations.list(gid); return send(res, r.status, r.body); }
      if (req.method === 'GET' && parts.length === 4 && parts[3] === 'stream') { const r = locations.stream(gid, req, res); if (r) send(res, r.status, r.body); return; }
      if (req.method === 'DELETE' && parts.length === 4) { const r = locations.leave(gid, parts[3]); return send(res, r.status, r.body); }
      if (req.method === 'POST' && parts.length === 3) {
        const b = await readJson(req, 16 * 1024);
        const r = locations.update(gid, String(b.member || ''), b.blob, b.ttl);
        return send(res, r.status, r.body);
      }
      return send(res, 404, { ok: false, error: 'not_found' });
    }

    if (url === '/metrics') {
      const tok = opts.metricsToken;
      const bearer = String(req.headers.authorization || '').replace(/^Bearer\s+/i, '');
      if (tok ? !safeEqual(bearer, tok) : !isPrivateIp(ip)) return send(res, 401, 'unauthorized');
      const r = relay.stats(); const d = devices.stats(); const c = store.counts(); const l = locations.stats(); const m = process.memoryUsage();
      const lines = [
        ['jarvis_up_seconds', Math.round((Date.now() - started) / 1000)], ['jarvis_relay_clients', r.clients], ['jarvis_relay_rooms', r.rooms],
        ['jarvis_relay_frames_total', r.forwarded], ['jarvis_relay_bytes_total', r.bytes], ['jarvis_relay_rejected_total', r.rejected],
        ['jarvis_devices_total', d.total], ['jarvis_devices_online', d.online], ['jarvis_reports_open', c.open], ['jarvis_reports_total', c.total],
        ['jarvis_reports_received_total', counters.reportsIn], ['jarvis_hellos_total', counters.hellos], ['jarvis_location_members', l.members],
        ['jarvis_http_requests_total', counters.requests], ['process_resident_memory_bytes', m.rss],
      ];
      return send(res, 200, lines.map(([k, v]) => `${k} ${v}`).join('\n') + '\n', { 'Content-Type': 'text/plain; version=0.0.4' });
    }

    if (url === '/' || url === '/index.html') return send(res, 200, landing(), { 'Content-Type': 'text/html; charset=utf-8' });
    if (url === '/favicon.ico') return send(res, 204, '');
    return send(res, 404, { ok: false, error: 'not_found' });
  }

  function landing() {
    const r = relay.stats();
    const st = S();
    const esc = (x) => String(x).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const urls = (st.publicUrl ? [{ url: st.publicUrl, name: 'public' }] : []).concat(net.reachableUrls(binds, port, false))
      .map((u) => ({ ...u, url: u.url.replace(/^ws/, 'http').replace(/\/ws$/, '') }));
    return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Server</title>
<style>body{margin:0;background:#070b14;color:#e8eefc;font:15px/1.55 "Segoe UI",system-ui,sans-serif;display:grid;place-items:center;min-height:100vh}
.c{max-width:620px;padding:32px;border:1px solid #1d2840;border-radius:20px;background:#0d1424}h1{margin:0 0 6px;font-size:22px;letter-spacing:.12em}
.m{color:#8b98b6}code{background:#111b30;border:1px solid #1d2840;padding:2px 7px;border-radius:7px}a{color:#38d5f0}li{margin:4px 0}</style>
<div class="c"><h1>J.A.R.V.I.S. SERVER</h1><div class="m">v${esc(VERSION)} · ${r.clients} connected · ${r.rooms} rooms · up ${Math.round((Date.now() - started) / 60000)} min</div>
<p>Relays end-to-end encrypted frames between a paired JARVIS Desktop and JARVIS Android, collects crash reports and hosts encrypted live-location groups.</p>
<p class="m">Server URL for the apps (JARVIS_SERVER_URL / Settings › Server URL):</p><ul>${urls.map((u) => `<li><code>${esc(u.url)}</code> <span class="m">${esc(u.name)}</span></li>`).join('') || '<li class="m">listening on this machine only</li>'}</ul>
<p><a href="/admin">Open the admin panel →</a></p></div>`;
  }

  function handler(req, res) {
    route(req, res).catch((e) => {
      if (!(e instanceof HttpError)) log('error', `route ${req.method} ${req.url}:`, e);
      if (e && e.status === 413) counters.reportsRejected++;
      sendError(res, e);
    });
  }

  async function listen(bindList, wantPort) {
    binds = bindList;
    for (const b of bindList) {
      const srv = http.createServer(handler);
      srv.keepAliveTimeout = 65000;           // longer than common proxy idle timeouts (nginx 60 s, ALB 60 s)
      srv.headersTimeout = 66000;
      srv.requestTimeout = 120000;
      relay.attach(srv);
      await new Promise((resolve, reject) => {
        srv.once('error', reject);
        srv.listen(port || wantPort, b.host, () => { srv.removeListener('error', reject); resolve(); });
      });
      port = srv.address().port;
      servers.push(srv);
    }
    return port;
  }

  function startBeacon() {
    if (beacon) return;
    const lanOnly = binds.every((b) => b.host === '127.0.0.1' || b.host === '::1');
    if (lanOnly) return;
    beacon = net.startBeacon({ getUrls: () => net.reachableUrls(binds, port, false), publicUrl: () => S().publicUrl || '', name: os.hostname(), log });
  }

  // daily housekeeping: purge old resolved reports
  const housekeeping = setInterval(() => {
    const days = Number(S().retentionDays) || 0;
    if (days > 0) { const n = store.purge(days); if (n) store.event('maintenance', `Purged ${n} resolved report(s) older than ${days} days`); }
  }, 6 * 3600000);
  housekeeping.unref();

  async function close() {
    clearInterval(housekeeping);
    if (beacon) beacon.close();
    reportLimit.close(); helloLimit.close(); locLimit.close();
    locations.close(); devices.close(); admin.close();
    await relay.close();
    await Promise.all(servers.map((s) => new Promise((r) => { s.close(() => r()); s.closeAllConnections && s.closeAllConnections(); })));
  }

  return { listen, close, startBeacon, store, devices, settings, auth, relay, locations, log, version: VERSION, get port() { return port; }, get binds() { return binds; } };
}

module.exports = { createServer, createLogger, VERSION };
