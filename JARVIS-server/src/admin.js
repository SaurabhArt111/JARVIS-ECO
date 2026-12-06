'use strict';
/**
 * Super-admin panel: /admin serves public/admin.html (a single page), /admin/api/* is its JSON API, /admin/api/stream pushes live updates
 * (Server-Sent Events: overview every 5 s, new reports, events and server log lines as they happen).
 *
 * Security: accounts and roles in src/auth.js; every state-changing call needs the X-Jarvis-Admin header (a cross-site form cannot send
 * it) and the right role; sign-ins are rate limited per IP and audited in the event log; the page sends a strict CSP.
 */
const fs = require('fs');
const path = require('path');
const os = require('os');
const { readJson, send, clientIp } = require('./http');
const { COMMANDS } = require('./devices');

const PAGE = path.join(__dirname, 'public', 'admin.html');
const CSP = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";

function dirSize(dir) {
  let n = 0;
  try { for (const f of fs.readdirSync(dir)) { try { n += fs.statSync(path.join(dir, f)).size; } catch (e) { /* gone */ } } } catch (e) { /* none */ }
  return n;
}

function createAdmin({ store, devices, locations, settings, auth, relay, log, dataDir, version, trustProxy, info }) {
  const attempts = new Map();
  const t = setInterval(() => attempts.clear(), 10 * 60000);
  t.unref();
  const streams = new Set();
  let page = null;
  const loadPage = () => { if (!page || process.env.JARVIS_DEV) page = fs.readFileSync(PAGE, 'utf8'); return page; };

  function overview() {
    const mem = process.memoryUsage();
    const i = info();
    return {
      version, pid: process.pid, node: process.version, host: os.hostname(), platform: `${process.platform} ${os.release()}`,
      uptimeSec: Math.round(process.uptime()), restarts: Number(process.env.JARVIS_RESTARTS || 0),
      rssMb: Math.round(mem.rss / 1048576), heapMb: Math.round(mem.heapUsed / 1048576), sysFreeMb: Math.round(os.freemem() / 1048576),
      sysTotalMb: Math.round(os.totalmem() / 1048576), load: os.loadavg(), cpus: os.cpus().length,
      relay: relay.stats(), reports: store.counts(), daily: store.daily(14), devices: devices.stats(), locations: locations.stats(),
      recent: store.listReports({ status: 'open', limit: 8 }).map(({ stack, logs, message, note, comments, ...r }) => r),
      counters: i.counters, urls: i.urls, maintenance: !!settings.get().maintenance, acceptReports: settings.get().acceptReports !== false,
      publicUrl: settings.get().publicUrl, dataKb: Math.round(dirSize(dataDir) / 1024),
    };
  }

  // live push
  const pushAll = (event, data, minRole = 'viewer') => {
    const msg = `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
    for (const s of streams) if (auth.can(s.session, minRole)) { try { s.res.write(msg); } catch (e) { streams.delete(s); } }
  };
  const offStore = store.on((type, data) => pushAll(type, data));
  const offLog = log.on ? log.on((line) => pushAll('log', line, 'admin')) : () => {};
  const tick = setInterval(() => { if (streams.size) pushAll('overview', overview()); for (const s of streams) { try { s.res.write(': ping\n\n'); } catch (e) { streams.delete(s); } } }, 5000);
  tick.unref();

  const secureReq = (req) => !!(req.socket && req.socket.encrypted) || (trustProxy && String(req.headers['x-forwarded-proto'] || '').startsWith('https'));
  const html = (res, body) => send(res, 200, body, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': CSP });

  async function handle(req, res, url) {
    const ip = clientIp(req, trustProxy);
    const q = new URL(req.url, 'http://x').searchParams;

    if (url === '/admin/login' && req.method === 'POST') {
      const n = (attempts.get(ip) || 0) + 1;
      attempts.set(ip, n);
      if (n > 10) return send(res, 429, { ok: false, error: 'Too many attempts. Wait ten minutes.' });
      const b = await readJson(req, 4096);
      const u = auth.checkPassword(b.user || 'admin', b.password);
      if (!u || u.disabled) { store.event('admin', `Failed sign-in for "${String(b.user || 'admin').slice(0, 32)}" from ${ip}`); return send(res, 401, { ok: false, error: 'Wrong name or password.' }); }
      if (u.totp && !b.code) return send(res, 401, { ok: false, need: 'totp', error: 'Enter the 6-digit code from your authenticator app.' });
      if (!auth.totpCheck(u, b.code)) { store.event('admin', `Wrong 2-step code for ${u.user} from ${ip}`); return send(res, 401, { ok: false, need: 'totp', error: 'That code is not right.' }); }
      attempts.delete(ip);
      auth.touchLogin(u.user);
      store.event('admin', `${u.user} signed in from ${ip}`);
      return send(res, 200, { ok: true }, { 'Set-Cookie': auth.cookieFor(u, secureReq(req)) });
    }
    if (url === '/admin/logout') return send(res, 303, '', { Location: '/admin', 'Set-Cookie': 'jadm=; Path=/admin; Max-Age=0; HttpOnly; SameSite=Strict' });

    if (url === '/admin' || url === '/admin/') return html(res, loadPage());
    if (!url.startsWith('/admin/api/')) return send(res, 404, { ok: false, error: 'not_found' });

    const me = auth.session(req);
    if (!me) return send(res, 401, { ok: false, error: 'login' });
    if (req.method !== 'GET' && req.headers['x-jarvis-admin'] !== '1') return send(res, 403, { ok: false, error: 'csrf' });
    const need = (role) => { if (!auth.can(me, role)) { send(res, 403, { ok: false, error: `Needs the ${role} role.` }); return false; } return true; };
    const body = () => readJson(req, 256 * 1024);
    const audit = (text) => store.event('admin', `${me.user}: ${text}`);
    const p = url.slice('/admin/api/'.length).split('/').filter(Boolean);
    const M = req.method;

    // ---------------------------------------------------------------------------------------------- session
    if (p[0] === 'me' && p.length === 1) return send(res, 200, { ...me, commands: COMMANDS });
    if (p[0] === 'me' && p[1] === 'password' && M === 'POST') {
      const b = await body();
      if (!auth.checkPassword(me.user, b.current)) return send(res, 403, { ok: false, error: 'The current password is wrong.' });
      const r = auth.patch(me.user, { password: b.next });
      if (r.error) return send(res, 400, { ok: false, error: r.error });
      try { fs.unlinkSync(path.join(dataDir, 'FIRST_ADMIN_PASSWORD.txt')); } catch (e) { /* not there */ }
      audit('changed their password');
      return send(res, 200, { ok: true }, { 'Set-Cookie': auth.cookieFor(auth.find(me.user), secureReq(req)) });
    }
    if (p[0] === 'me' && p[1] === 'totp' && M === 'POST') {
      if (p[2] === 'start') return send(res, 200, auth.totpStart(me.user));
      if (p[2] === 'confirm') { const r = auth.totpConfirm(me.user, (await body()).code); if (r.ok) audit('turned on 2-step sign-in'); return send(res, r.ok ? 200 : 400, r.ok ? r : { ok: false, error: r.error }); }
      if (p[2] === 'off') { auth.patch(me.user, { resetTotp: true }); audit('turned off 2-step sign-in'); return send(res, 200, { ok: true }); }
    }

    // ---------------------------------------------------------------------------------------------- live + overview
    if (p[0] === 'stream') {
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', Connection: 'keep-alive', 'X-Accel-Buffering': 'no' });
      res.write(`retry: 3000\nevent: overview\ndata: ${JSON.stringify(overview())}\n\n`);
      const s = { res, session: me };
      streams.add(s);
      req.on('close', () => streams.delete(s));
      return;
    }
    if (p[0] === 'overview') return send(res, 200, overview());

    // ---------------------------------------------------------------------------------------------- devices
    if (p[0] === 'devices') {
      if (p.length === 1 && M === 'GET') return send(res, 200, { devices: devices.list(), stats: devices.stats() });
      if (p[1] === 'broadcast' && M === 'POST') {
        if (!need('admin')) return;
        const b = await body();
        const n = devices.commandAll(b.app || '', b.type, b.args || {}, me.user);
        audit(`sent "${b.type}" to ${n} ${b.app || 'all'} device(s)`);
        return send(res, 200, { ok: true, n });
      }
      const id = p[1];
      if (!devices.validInstall(id)) return send(res, 404, { ok: false, error: 'not_found' });
      if (p.length === 2 && M === 'GET') {
        const d = devices.get(id);
        if (!d) return send(res, 404, { ok: false, error: 'not_found' });
        const reps = store.listReports({ install: id, limit: 50 }).map(({ stack, logs, message, note, comments, ...r }) => r);
        return send(res, 200, { device: d, reports: reps });
      }
      if (!need('admin')) return;
      if (p.length === 2 && M === 'PATCH') {
        const b = await body();
        const d = devices.patch(id, b);
        if (typeof b.blocked === 'boolean') audit(`${b.blocked ? 'blocked' : 'unblocked'} device ${id}`);
        return send(res, d ? 200 : 404, d ? { ok: true } : { ok: false, error: 'not_found' });
      }
      if (p.length === 2 && M === 'DELETE') { audit(`forgot device ${id}`); return send(res, 200, { ok: devices.remove(id) }); }
      if (p[2] === 'command' && M === 'POST') {
        const b = await body();
        const r = devices.command(id, b.type, b.args || {}, me.user);
        if (r.ok) audit(`sent "${b.type}" to device ${id}`);
        return send(res, r.ok ? 200 : 400, r.ok ? r : { ok: false, error: r.error });
      }
    }

    // ---------------------------------------------------------------------------------------------- reports
    if (p[0] === 'reports') {
      if (p.length === 1 && M === 'GET') {
        const list = store.listReports({ app: q.get('app') || '', kind: q.get('kind') || '', status: q.get('status') || '', q: q.get('q') || '',
          install: q.get('install') || '', tag: q.get('tag') || '', limit: Math.min(2000, Number(q.get('limit')) || 500) });
        return send(res, 200, { reports: list.map(({ stack, logs, message, note, comments, ...r }) => ({ ...r, hasStack: !!stack, hasLogs: !!logs, comments: (comments || []).length })) });
      }
      if (p[1] === 'bulk' && M === 'POST') {
        if (!need('admin')) return;
        const b = await body();
        const ids = Array.isArray(b.ids) ? b.ids.filter((x) => /^[0-9a-f]{16}$/.test(x)).slice(0, 2000) : [];
        let n = 0;
        if (b.action === 'delete') n = store.deleteMany(ids);
        else if (b.action === 'resolve') n = store.updateMany(ids, { status: 'resolved', fixedIn: b.fixedIn || undefined }, me.user);
        else if (b.action === 'ignore') n = store.updateMany(ids, { status: 'ignored' }, me.user);
        else if (b.action === 'reopen') n = store.updateMany(ids, { status: 'open' }, me.user);
        else if (b.action === 'tag' && b.tag) n = ids.reduce((k, id) => { const r = store.getReport(id); return k + (r && store.update(id, { tags: [...(r.tags || []), b.tag] }, me.user) ? 1 : 0); }, 0);
        audit(`${b.action} on ${n} report(s)`);
        return send(res, 200, { ok: true, n });
      }
      if (p[1] === 'export') {
        const all = store.allReports();
        if (q.get('format') === 'csv') {
          const cols = ['id', 'app', 'kind', 'status', 'count', 'title', 'version', 'fixedIn', 'device', 'os', 'firstAt', 'lastAt'];
          const cell = (v) => '"' + String(v ?? '').replace(/"/g, '""').replace(/\r?\n/g, ' ') + '"';
          const csv = [cols.join(',')].concat(all.map((r) => cols.map((c) => cell(c.endsWith('At') ? new Date(r[c]).toISOString() : r[c])).join(','))).join('\n');
          return send(res, 200, csv, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="jarvis-reports.csv"' });
        }
        return send(res, 200, JSON.stringify(all, null, 1), { 'Content-Type': 'application/json', 'Content-Disposition': 'attachment; filename="jarvis-reports.json"' });
      }
      const id = p[1];
      if (!/^[0-9a-f]{16}$/.test(id || '')) return send(res, 404, { ok: false, error: 'not_found' });
      if (M === 'GET') {
        const r = store.getReport(id);
        if (!r) return send(res, 404, { ok: false, error: 'not_found' });
        const similar = store.listReports({ app: r.app, limit: 400 }).filter((x) => x.id !== r.id && x.title.split(':')[0] === r.title.split(':')[0]).slice(0, 5)
          .map((x) => ({ id: x.id, title: x.title, count: x.count, status: x.status }));
        const devs = (r.installs || []).map((i) => devices.get(i)).filter(Boolean).map((d) => ({ install: d.install, name: d.label || d.name, online: d.online, version: d.version }));
        return send(res, 200, { ...r, similar, deviceList: devs });
      }
      if (!need('admin')) return;
      if (M === 'PATCH' || M === 'POST') {
        const b = await body();
        const r = store.update(id, b, me.user);
        if (b.status) audit(`marked report ${id} ${b.status}${b.fixedIn ? ` (fixed in ${b.fixedIn})` : ''}`);
        return send(res, r ? 200 : 404, r || { ok: false, error: 'not_found' });
      }
      if (M === 'DELETE') { audit(`deleted report ${id}`); return send(res, 200, { ok: store.deleteMany([id]) > 0 }); }
    }

    // ---------------------------------------------------------------------------------------------- relay, locations, events, logs
    if (p[0] === 'relay') {
      if (p.length === 1) return send(res, 200, { stats: relay.stats(), rooms: relay.overview().map(({ full, ...r }) => ({ ...r, key: full })) });
      if (!need('admin')) return;
      if (p[1] === 'kick' && M === 'POST') { const b = await body(); const ok = relay.kick(String(b.room || '')); audit(`disconnected relay room ${String(b.room || '').slice(0, 8)}`); return send(res, 200, { ok }); }
      if (p[1] === 'ban' && M === 'POST') {
        const b = await body();
        const ipToBan = String(b.ip || '').trim();
        if (!ipToBan) return send(res, 400, { ok: false, error: 'ip' });
        settings.set({ bannedIps: [...settings.get().bannedIps, ipToBan] });
        const n = relay.kickIp(ipToBan);
        audit(`banned ${ipToBan} (${n} connection(s) closed)`);
        return send(res, 200, { ok: true, closed: n });
      }
    }
    if (p[0] === 'locations') return send(res, 200, { stats: locations.stats(), groups: locations.overview() });
    if (p[0] === 'events') return send(res, 200, { events: store.listEvents(1000, q.get('type') || '') });
    if (p[0] === 'logs') { if (!need('admin')) return; return send(res, 200, { lines: log.tail ? log.tail(Number(q.get('n')) || 400) : [] }); }

    // ---------------------------------------------------------------------------------------------- settings + system
    if (p[0] === 'settings') {
      if (!need('admin')) return;
      if (M === 'GET') {
        const v = settings.view();
        if (!auth.can(me, 'owner')) { v.relayToken = v.relayToken ? '••••••' : ''; v.reportToken = v.reportToken ? '••••••' : ''; }
        return send(res, 200, v);
      }
      if (p[1] === 'rotate' && M === 'POST') {
        if (!need('owner')) return;
        const b = await body();
        const which = b.which === 'relay' ? 'relayToken' : 'reportToken';
        const val = b.clear ? '' : settings.newToken();
        settings.set({ [which]: val });
        audit(`${b.clear ? 'cleared' : 'rotated'} the ${which}`);
        return send(res, 200, { ok: true, value: val });
      }
      if (M === 'PATCH' || M === 'POST') {
        const b = await body();
        const adminKeys = ['announcement', 'latest', 'minVersion'];
        const keys = Object.keys(b);
        if (keys.some((k) => !adminKeys.includes(k)) && !need('owner')) return;
        const allowed = ['announcement', 'latest', 'minVersion', 'publicUrl', 'maintenance', 'acceptReports', 'bannedIps', 'limits', 'retentionDays', 'relayToken', 'reportToken'];
        const patch = {};
        for (const k of keys) if (allowed.includes(k)) patch[k] = b[k];
        if (patch.publicUrl && !/^wss?:\/\/[^\s]+\/ws$/.test(patch.publicUrl)) return send(res, 400, { ok: false, error: 'The public address looks like wss://jarvis.example.com/ws' });
        settings.set(patch);
        audit(`changed settings: ${Object.keys(patch).join(', ')}`);
        return send(res, 200, { ok: true, settings: settings.view() });
      }
    }
    if (p[0] === 'system') {
      if (p.length === 1) { if (!need('admin')) return; const i = info(); return send(res, 200, { ...i, dataDir, dataKb: Math.round(dirSize(dataDir) / 1024), node: process.version, version }); }
      if (!need('owner')) return;
      if (p[1] === 'backup') {
        const bundle = { kind: 'jarvis-server-backup', version, at: Date.now(), settings: settings.get(), reports: store.allReports(), devices: devices.list(), events: store.listEvents(2000) };
        audit('downloaded a backup');
        return send(res, 200, JSON.stringify(bundle), { 'Content-Type': 'application/json', 'Content-Disposition': `attachment; filename="jarvis-server-backup-${new Date().toISOString().slice(0, 10)}.json"` });
      }
      if (p[1] === 'purge' && M === 'POST') { const b = await body(); const n = store.purge(Math.max(1, Number(b.days) || 30)); audit(`purged ${n} report(s)`); return send(res, 200, { ok: true, n }); }
      if (p[1] === 'compact' && M === 'POST') { store.compact(); audit('compacted the report file'); return send(res, 200, { ok: true }); }
    }

    // ---------------------------------------------------------------------------------------------- accounts
    if (p[0] === 'users') {
      if (!need('owner')) return;
      if (p.length === 1 && M === 'GET') return send(res, 200, { users: auth.list() });
      if (p.length === 1 && M === 'POST') { const b = await body(); const r = auth.add(b.user, b.role, b.password); if (r.ok) audit(`added ${b.role} "${b.user}"`); return send(res, r.ok ? 200 : 400, r.ok ? r : { ok: false, error: r.error }); }
      if (p.length === 2 && M === 'PATCH') { const b = await body(); const r = auth.patch(p[1], b); if (r.ok) audit(`changed account "${p[1]}"`); return send(res, r.ok ? 200 : 400, r.ok ? r : { ok: false, error: r.error }); }
      if (p.length === 2 && M === 'DELETE') { if (p[1] === me.user) return send(res, 400, { ok: false, error: 'You cannot remove yourself.' }); const r = auth.remove(p[1]); if (r.ok) audit(`removed account "${p[1]}"`); return send(res, r.ok ? 200 : 400, r.ok ? r : { ok: false, error: r.error }); }
    }

    return send(res, 404, { ok: false, error: 'not_found' });
  }

  return {
    handle,
    close: () => { clearInterval(t); clearInterval(tick); offStore(); offLog(); for (const s of streams) { try { s.res.end(); } catch (e) { /* gone */ } } streams.clear(); },
  };
}

module.exports = { createAdmin };
