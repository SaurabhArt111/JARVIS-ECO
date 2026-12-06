'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');
const { WebSocket } = require('ws');
const { createServer } = require('../src/server');
const net = require('../src/net');
const { totp, b32encode } = require('../src/auth');
const { cmpVersion } = require('../src/store');

const ROOM = 'a'.repeat(32);
const DEV1 = '1'.repeat(16);
const DEV2 = '2'.repeat(16);
const DEV3 = '3'.repeat(16);

async function start(opts = {}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-'));
  const app = createServer({ dataDir, quiet: true, adminPassword: 'correct horse battery', heartbeatMs: 60000, ...opts });
  const port = await app.listen([{ host: '127.0.0.1', label: 'test' }], 0);
  const base = `http://127.0.0.1:${port}`;
  return { app, port, base, dataDir, stop: () => app.close() };
}

function ws(port) {
  return new Promise((resolve, reject) => {
    const s = new WebSocket(`ws://127.0.0.1:${port}/ws`);
    const inbox = []; const waiters = [];
    s.on('message', (d) => { const m = JSON.parse(d.toString()); const w = waiters.shift(); if (w) w(m); else inbox.push(m); });
    s.next = () => new Promise((res) => { const m = inbox.shift(); if (m) res(m); else waiters.push(res); });
    s.closed = new Promise((res) => s.on('close', (code) => res(code)));
    s.on('open', () => resolve(s));
    s.on('error', reject);
  });
}

async function post(base, url, body, headers = {}) {
  const r = await fetch(base + url, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body) });
  return { status: r.status, body: await r.json().catch(() => null), headers: r.headers };
}

test('relay: two members, frames forwarded unchanged, offline notice, third refused, same dev replaces', async () => {
  const s = await start();
  try {
    const a = await ws(s.port);
    a.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, kind: 'desktop' }));
    assert.deepStrictEqual(await a.next(), { r: 'joined', peers: 0, version: s.app.version });
    const b = await ws(s.port);
    b.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV2, kind: 'android' }));
    assert.strictEqual((await b.next()).peers, 1);
    assert.deepStrictEqual(await b.next(), { r: 'peer', state: 'online', dev: DEV1 });
    assert.deepStrictEqual(await a.next(), { r: 'peer', state: 'online', dev: DEV2 });
    b.send(JSON.stringify({ t: 'sec', n: 1, c: 'AAAA' }));
    assert.deepStrictEqual(await a.next(), { t: 'sec', n: 1, c: 'AAAA' });
    const c = await ws(s.port);
    c.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV3 }));
    assert.strictEqual((await c.next()).code, 'room_full');
    assert.strictEqual(await c.closed, 4004);
    const b2 = await ws(s.port);
    b2.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV2 }));
    assert.strictEqual((await b2.next()).r, 'joined');
    assert.strictEqual(await b.closed, 4009);
    assert.deepStrictEqual(await a.next(), { r: 'peer', state: 'online', dev: DEV2 });
    assert.strictEqual(s.app.relay.stats().rooms, 1);
    assert.strictEqual(s.app.relay.overview()[0].members.length, 2);
    b2.close();
    assert.deepStrictEqual(await a.next(), { r: 'peer', state: 'offline', dev: DEV2 });
    a.close(); await a.closed;
  } finally { await s.stop(); }
});

test('relay: token from runtime settings, maintenance refuses new rooms, bad join', async () => {
  const s = await start();
  try {
    s.app.settings.set({ relayToken: 'sekret' });
    const a = await ws(s.port);
    a.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, token: 'nope' }));
    assert.strictEqual((await a.next()).code, 'token');
    assert.strictEqual(await a.closed, 4003);
    const b = await ws(s.port);
    b.send(JSON.stringify({ r: 'join', room: 'xyz', dev: DEV1, token: 'sekret' }));
    assert.strictEqual((await b.next()).code, 'bad_join');
    s.app.settings.set({ maintenance: true });
    const c = await ws(s.port);
    c.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, token: 'sekret' }));
    assert.strictEqual((await c.next()).code, 'maintenance');
  } finally { await s.stop(); }
});

test('reports: a big batch (the v2 bug: 20 reports with logs > 96 KB) is accepted, folded, gzip works, 413 is answered', async () => {
  const s = await start({ reportMaxBytes: 2 * 1024 * 1024 });
  try {
    const logs = 'x'.repeat(30000);
    const reports = Array.from({ length: 20 }, (_, i) => ({ app: 'desktop', kind: 'crash', title: `Jarvis crashed (exit code 0xc0000005) in python313.dll+0x89b14`,
      message: `Restart #${i} after ${i * 3} s`, stack: `Windows fatal exception: access violation\nFile "Audio.py", line ${100 + i}`, logs, version: '5.7.0', install: 'pc0000000001' }));
    const r = await post(s.base, '/api/report', { reports });
    assert.strictEqual(r.status, 200);
    assert.strictEqual(r.body.accepted, 20);
    const list = s.app.store.listReports({});
    assert.strictEqual(list.length, 1, 'same crash folds into one entry (addresses and numbers are ignored)');
    assert.strictEqual(list[0].count, 20);

    const gz = zlib.gzipSync(JSON.stringify({ app: 'android', kind: 'error', title: 'IllegalStateException in mic', install: 'ph-abcdef12' }));
    const g = await post(s.base, '/api/report', gz, { 'Content-Encoding': 'gzip' });
    assert.strictEqual(g.status, 200);
    assert.strictEqual(s.app.store.listReports({ app: 'android' }).length, 1);

    const huge = await post(s.base, '/api/report', { app: 'desktop', kind: 'log', logs: 'y'.repeat(3 * 1024 * 1024) });
    assert.strictEqual(huge.status, 413);
    assert.strictEqual(huge.body.error, 'too_large');
  } finally { await s.stop(); }
});

test('reports: token, regression after "fixed in", blocked device refused', async () => {
  const s = await start();
  try {
    s.app.settings.set({ reportToken: 'tok123' });
    assert.strictEqual((await post(s.base, '/api/report', { title: 'x' })).status, 401);
    const h = { 'X-Jarvis-Token': 'tok123' };
    const first = await post(s.base, '/api/report', { app: 'desktop', kind: 'crash', title: 'Boom', version: '5.7.0', install: 'pc0000000001' }, h);
    const id = first.body.ids[0];
    s.app.store.update(id, { status: 'resolved', fixedIn: '5.8.0' }, 'test');
    await post(s.base, '/api/report', { app: 'desktop', kind: 'crash', title: 'Boom', version: '5.7.0' }, h);
    assert.strictEqual(s.app.store.getReport(id).status, 'resolved', 'an old version still crashing does not reopen');
    await post(s.base, '/api/report', { app: 'desktop', kind: 'crash', title: 'Boom', version: '5.8.1' }, h);
    assert.strictEqual(s.app.store.getReport(id).status, 'open');
    assert.strictEqual(s.app.store.getReport(id).regression, true);

    await post(s.base, '/api/hello', { app: 'desktop', install: 'pc0000000002', version: '5.8.1' }, h);
    s.app.devices.patch('pc0000000002', { blocked: true });
    const b = await post(s.base, '/api/report', { app: 'desktop', kind: 'error', title: 'from blocked', install: 'pc0000000002' }, h);
    assert.strictEqual(b.body.refused, 1);
    assert.strictEqual((await post(s.base, '/api/hello', { app: 'desktop', install: 'pc0000000002' }, h)).status, 403);
  } finally { await s.stop(); }
});

test('hello: remote commands are delivered until acknowledged; announcement and update info come along', async () => {
  const s = await start();
  try {
    const hello = (extra = {}) => post(s.base, '/api/hello', { app: 'android', install: 'ph-12345678', version: '1.0.0', ...extra });
    assert.strictEqual((await hello()).status, 200);
    const c = s.app.devices.command('ph-12345678', 'message', { title: 'Hi', text: 'Test' }, 'admin');
    s.app.settings.set({ announcement: { text: 'Moving servers', level: 'warning', until: 0 }, latest: { android: { version: '1.2.0', url: 'https://x/y.apk' } }, minVersion: { android: '1.1.0' } });
    const r = await hello();
    assert.deepStrictEqual(r.body.commands, [{ id: c.command.id, type: 'message', args: { title: 'Hi', text: 'Test' } }]);
    assert.strictEqual(r.body.announcement.text, 'Moving servers');
    assert.strictEqual(r.body.latest.version, '1.2.0');
    assert.strictEqual(r.body.updateRequired.min, '1.1.0');
    const r2 = await hello({ acks: [{ id: c.command.id, ok: true, text: 'shown' }] });
    assert.deepStrictEqual(r2.body.commands, []);
    assert.strictEqual(s.app.devices.get('ph-12345678').commands[0].ok, true);
  } finally { await s.stop(); }
});

test('admin: login, CSRF header, roles, settings, viewer cannot change things', async () => {
  const s = await start();
  try {
    const bad = await post(s.base, '/admin/login', { user: 'admin', password: 'wrong' });
    assert.strictEqual(bad.status, 401);
    const ok = await post(s.base, '/admin/login', { user: 'admin', password: 'correct horse battery' });
    assert.strictEqual(ok.status, 200);
    const cookie = ok.headers.get('set-cookie').split(';')[0];
    const get = (u) => fetch(s.base + '/admin/api/' + u, { headers: { Cookie: cookie } }).then((r) => r.json());
    const call = (u, m, b, csrf = true) => fetch(s.base + '/admin/api/' + u, { method: m, headers: { Cookie: cookie, 'Content-Type': 'application/json', ...(csrf ? { 'X-Jarvis-Admin': '1' } : {}) }, body: JSON.stringify(b) });
    assert.strictEqual((await get('me')).role, 'owner');
    assert.ok((await get('overview')).relay);
    assert.strictEqual((await call('settings', 'PATCH', { maintenance: true }, false)).status, 403, 'no CSRF header');
    assert.strictEqual((await call('settings', 'PATCH', { maintenance: true })).status, 200);
    assert.strictEqual(s.app.settings.get().maintenance, true);
    assert.strictEqual((await call('settings', 'PATCH', { publicUrl: 'http://bad' })).status, 400);
    assert.strictEqual((await call('users', 'POST', { user: 'watcher', role: 'viewer', password: 'viewer password 1' })).status, 200);
    const vl = await post(s.base, '/admin/login', { user: 'watcher', password: 'viewer password 1' });
    const vc = vl.headers.get('set-cookie').split(';')[0];
    const vr = await fetch(s.base + '/admin/api/settings', { method: 'PATCH', headers: { Cookie: vc, 'Content-Type': 'application/json', 'X-Jarvis-Admin': '1' }, body: '{"maintenance":false}' });
    assert.strictEqual(vr.status, 403);
    assert.strictEqual((await fetch(s.base + '/admin/api/overview', { headers: { Cookie: vc } })).status, 200);
    assert.strictEqual((await fetch(s.base + '/admin/api/overview')).status, 401);
    const page = await fetch(s.base + '/admin');
    assert.match(page.headers.get('content-security-policy'), /frame-ancestors 'none'/);
  } finally { await s.stop(); }
});

test('admin: two-step sign-in', async () => {
  const s = await start();
  try {
    const secret = b32encode(Buffer.from('12345678901234567890'));
    const u = s.app.auth.find('admin');
    u.totp = secret;
    const r1 = await post(s.base, '/admin/login', { user: 'admin', password: 'correct horse battery' });
    assert.strictEqual(r1.body.need, 'totp');
    const r2 = await post(s.base, '/admin/login', { user: 'admin', password: 'correct horse battery', code: totp(secret) });
    assert.strictEqual(r2.status, 200);
  } finally { await s.stop(); }
});

test('TOTP matches RFC 6238 test vector', () => {
  const secret = b32encode(Buffer.from('12345678901234567890'));
  assert.strictEqual(totp(secret, 59000), '287082');
  assert.strictEqual(totp(secret, 1111111109000), '081804');
});

test('network: interface names, lan, local, addresses and helpful errors', () => {
  assert.deepStrictEqual(net.resolveBinds('all').map((b) => b.host), ['0.0.0.0']);
  assert.deepStrictEqual(net.resolveBinds('local').map((b) => b.host), ['127.0.0.1']);
  assert.deepStrictEqual(net.resolveBinds('local,all').map((b) => b.host), ['127.0.0.1', '0.0.0.0']);
  const lo = net.interfaces().find((a) => a.internal && a.family === 'IPv4');
  if (lo) assert.strictEqual(net.resolveBinds(lo.name)[0].host, lo.address);
  assert.throws(() => net.resolveBinds('no-such-adapter-xyz'), /No network adapter called/);
  assert.throws(() => net.resolveBinds('203.0.113.77'), /not an address of this machine/);
  assert.strictEqual(net.broadcastFor('192.168.1.20', '255.255.255.0'), '192.168.1.255');
});

test('versions compare numerically', () => {
  assert.strictEqual(cmpVersion('5.10.0', '5.9.9'), 1);
  assert.strictEqual(cmpVersion('5.7', '5.7.0'), 0);
  assert.strictEqual(cmpVersion('1.0.0', '1.1.0'), -1);
});

test('info, health, metrics and location groups', async () => {
  const s = await start();
  try {
    const info = await (await fetch(s.base + '/api/info')).json();
    assert.strictEqual(info.name, 'JARVIS Server');
    assert.ok((await (await fetch(s.base + '/health')).json()).ok);
    const m = await fetch(s.base + '/metrics');
    assert.strictEqual(m.status, 200);
    assert.match(await m.text(), /jarvis_relay_clients 0/);
    const gid = 'b'.repeat(32);
    const up = await post(s.base, `/api/loc/${gid}`, { member: 'c'.repeat(16), blob: 'QUJD', ttl: 120 });
    assert.strictEqual(up.status, 200);
    const l = await (await fetch(`${s.base}/api/loc/${gid}`)).json();
    assert.strictEqual(l.members.length, 1);
  } finally { await s.stop(); }
});
