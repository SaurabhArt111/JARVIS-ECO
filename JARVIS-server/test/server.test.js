'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { createServer } = require('../src/app');

async function boot(extra = {}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jsrv-'));
  const app = createServer({ dataDir, adminPassword: 'correct horse battery', log: () => {}, ...extra });
  const port = await app.listen(0, '127.0.0.1');
  return { app, base: `http://127.0.0.1:${port}`, dataDir };
}
const json = (base, p, o = {}) => fetch(base + p, { ...o, headers: { 'Content-Type': 'application/json', ...(o.headers || {}) } });

async function login(base, pw = 'correct horse battery') {
  const r = await fetch(base + '/admin/login', { method: 'POST', body: 'password=' + encodeURIComponent(pw), headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, redirect: 'manual' });
  return { status: r.status, cookie: (r.headers.get('set-cookie') || '').split(';')[0] };
}

test('reports are stored, folded by signature and visible to the admin only', async () => {
  const { app, base } = await boot();
  try {
    const crash = { app: 'android', kind: 'crash', title: 'NullPointerException', stack: 'at com.jarvis.A.b(A.kt:1)\nat x', version: '2.0', device: 'Pixel' };
    for (let i = 0; i < 3; i++) assert.equal((await json(base, '/api/report', { method: 'POST', body: JSON.stringify(crash) })).status, 200);
    await json(base, '/api/report', { method: 'POST', body: JSON.stringify({ reports: [{ app: 'desktop', kind: 'error', title: 'TTS failed' }] }) });

    assert.equal((await fetch(base + '/admin/api/reports')).status, 401, 'no cookie, no data');
    const bad = await login(base, 'nope');
    assert.equal(bad.status, 401);
    const { status, cookie } = await login(base);
    assert.equal(status, 303);
    const list = await (await fetch(base + '/admin/api/reports?status=open', { headers: { cookie } })).json();
    assert.equal(list.reports.length, 2);
    const a = list.reports.find((r) => r.app === 'android');
    assert.equal(a.count, 3);
    assert.equal(a.stack, undefined, 'list view leaves the stack out');

    const full = await (await fetch(base + '/admin/api/reports/' + a.id, { headers: { cookie } })).json();
    assert.match(full.stack, /A\.kt/);

    // state-changing calls need the X-Jarvis-Admin header (CSRF guard)
    assert.equal((await fetch(base + '/admin/api/reports/' + a.id, { method: 'POST', headers: { cookie }, body: '{"status":"resolved"}' })).status, 403);
    const res = await fetch(base + '/admin/api/reports/' + a.id, { method: 'POST', headers: { cookie, 'X-Jarvis-Admin': '1' }, body: '{"status":"resolved"}' });
    assert.equal((await res.json()).status, 'resolved');

    const ov = await (await fetch(base + '/admin/api/overview', { headers: { cookie } })).json();
    assert.equal(ov.reports.open, 1);
    assert.equal(ov.reports.byApp.android, 3);
    const ev = await (await fetch(base + '/admin/api/events', { headers: { cookie } })).json();
    assert.ok(ev.events.some((e) => e.type === 'crash'));
    assert.ok(ev.events.some((e) => e.type === 'start'));
  } finally { await app.close(); }
});

test('reports survive a restart', async () => {
  const { app, dataDir, base } = await boot();
  await json(base, '/api/report', { method: 'POST', body: JSON.stringify({ app: 'desktop', kind: 'crash', title: 'boom' }) });
  await app.close();
  const again = createServer({ dataDir, adminPassword: 'correct horse battery', log: () => {} });
  try { assert.equal(again.store.listReports().length, 1); } finally { await again.close(); }
});

test('report token and size limits', async () => {
  const { app, base } = await boot({ reportToken: 'tok' });
  try {
    assert.equal((await json(base, '/api/report', { method: 'POST', body: '{}' })).status, 401);
    assert.equal((await json(base, '/api/report', { method: 'POST', body: '{"title":"x"}', headers: { 'x-jarvis-token': 'tok' } })).status, 200);
    assert.equal((await json(base, '/api/report', { method: 'POST', body: '{bad', headers: { 'x-jarvis-token': 'tok' } })).status, 400);
    const big = JSON.stringify({ title: 'x', logs: 'a'.repeat(200 * 1024) });
    const r = await json(base, '/api/report', { method: 'POST', body: big, headers: { 'x-jarvis-token': 'tok' } }).catch(() => ({ status: 413 }));
    assert.equal(r.status, 413);
  } finally { await app.close(); }
});

test('location groups keep only opaque blobs and expire', async () => {
  const { app, base } = await boot();
  try {
    const gid = 'a'.repeat(32);
    assert.equal((await json(base, `/api/loc/${gid}`, { method: 'POST', body: JSON.stringify({ member: '1'.repeat(16), blob: 'QUJD', ttl: 120 }) })).status, 200);
    await json(base, `/api/loc/${gid}`, { method: 'POST', body: JSON.stringify({ member: '2'.repeat(16), blob: 'REVG', ttl: 120 }) });
    let d = await (await fetch(`${base}/api/loc/${gid}`)).json();
    assert.equal(d.members.length, 2);
    assert.equal((await json(base, `/api/loc/${gid}`, { method: 'POST', body: JSON.stringify({ member: 'x', blob: 'QUJD' }) })).status, 400);
    assert.equal((await json(base, `/api/loc/${gid}`, { method: 'POST', body: JSON.stringify({ member: '3'.repeat(16), blob: '<script>' }) })).status, 400);
    await fetch(`${base}/api/loc/${gid}/${'1'.repeat(16)}`, { method: 'DELETE' });
    d = await (await fetch(`${base}/api/loc/${gid}`)).json();
    assert.deepEqual(d.members.map((m) => m.member), ['2'.repeat(16)]);
  } finally { await app.close(); }
});

test('admin password: generated on first start, changeable', async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jsrv-'));
  const app = createServer({ dataDir, log: () => {} });
  const pw = app.adminPasswordCreated;
  assert.ok(pw.length >= 10);
  const port = await app.listen(0, '127.0.0.1');
  const base = `http://127.0.0.1:${port}`;
  try {
    const { cookie } = await login(base, pw);
    const h = { cookie, 'X-Jarvis-Admin': '1', 'Content-Type': 'application/json' };
    assert.equal((await fetch(base + '/admin/api/password', { method: 'POST', headers: h, body: JSON.stringify({ current: 'wrong', next: 'abcdefghijkl' }) })).status, 403);
    assert.equal((await fetch(base + '/admin/api/password', { method: 'POST', headers: h, body: JSON.stringify({ current: pw, next: 'abcdefghijkl' }) })).status, 200);
    assert.equal((await login(base, pw)).status, 401);
    assert.equal((await login(base, 'abcdefghijkl')).status, 303);
    assert.equal((await fetch(base + '/admin')).status, 200);
    assert.match(await (await fetch(base + '/admin')).text(), /Sign in/);
  } finally { await app.close(); }
  const again = createServer({ dataDir, log: () => {} });
  assert.equal(again.adminPasswordCreated, '', 'kept across restarts');
  await again.close();
});

test('supervisor restarts a crashed server', async () => {
  const { spawn } = require('child_process');
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jsrv-'));
  const port = 20000 + Math.floor(Math.random() * 20000);
  const p = spawn(process.execPath, [path.join(__dirname, '..', 'src', 'supervisor.js')], { env: { ...process.env, PORT: String(port), HOST: '127.0.0.1', DATA_DIR: dataDir, ADMIN_PASSWORD: 'correct horse battery' }, stdio: ['ignore', 'pipe', 'pipe'] });
  let out = '';
  p.stdout.on('data', (d) => { out += d; });
  p.stderr.on('data', (d) => { out += d; });
  const waitFor = async (re, ms = 8000) => { const t = Date.now(); while (!re.test(out)) { if (Date.now() - t > ms) throw new Error('timeout waiting for ' + re + '\n' + out); await new Promise((r) => setTimeout(r, 50)); } };
  try {
    await waitFor(/listening on/);
    const h = await (await fetch(`http://127.0.0.1:${port}/health`)).json();
    // kill the worker (not the supervisor) the hard way
    const pid = Number(/pid (\d+)/.exec(fs.readFileSync(path.join(dataDir, 'events.jsonl'), 'utf8'))[1]);
    assert.ok(h.ok && pid);
    process.kill(pid, 'SIGKILL');
    await waitFor(/restart #1/);
    out = '';
    await waitFor(/listening on/);
    assert.ok((await fetch(`http://127.0.0.1:${port}/health`)).ok);
    assert.match(fs.readFileSync(path.join(dataDir, 'events.jsonl'), 'utf8'), /restart #1/);
  } finally { p.kill('SIGTERM'); }
});
