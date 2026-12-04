'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');
const { createServer } = require('../src/app');

async function boot() {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jsrv21-'));
  const app = createServer({ dataDir, adminPassword: 'correct horse battery', log: () => {} });
  const port = await app.listen(0, '127.0.0.1');
  return { app, base: `http://127.0.0.1:${port}`, port };
}
const post = (base, p, b, h = {}) => fetch(base + p, { method: 'POST', body: JSON.stringify(b), headers: { 'Content-Type': 'application/json', ...h } });
async function cookie(base) {
  const r = await fetch(base + '/admin/login', { method: 'POST', body: 'password=' + encodeURIComponent('correct horse battery'), headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, redirect: 'manual' });
  return (r.headers.get('set-cookie') || '').split(';')[0];
}

test('devices check in and show up with link state and last crash', async () => {
  const { app, base } = await boot();
  try {
    assert.equal((await post(base, '/api/hello', { app: 'desktop', install: 'bad!' })).status, 400);
    assert.equal((await post(base, '/api/hello', { app: 'desktop', install: 'pc-0001aa', name: 'Saurabh-PC', version: '5.6.0', link: { paired: true, connected: true, route: 'lan', peer: 'Pixel 8' } })).status, 200);
    await post(base, '/api/hello', { app: 'android', install: 'ph-0002bb', name: 'Pixel 8', version: '1.1.0' });
    await post(base, '/api/report', { app: 'android', kind: 'crash', title: 'boom', install: 'ph-0002bb' });
    const c = await cookie(base);
    const d = await (await fetch(base + '/admin/api/devices', { headers: { cookie: c } })).json();
    assert.equal(d.devices.length, 2);
    const pc = d.devices.find((x) => x.install === 'pc-0001aa');
    assert.ok(pc.online && pc.link.connected && pc.link.route === 'lan');
    assert.ok(d.devices.find((x) => x.install === 'ph-0002bb').lastCrash > 0);
    const ov = await (await fetch(base + '/admin/api/overview', { headers: { cookie: c } })).json();
    assert.equal(ov.devices.online, 2);
    assert.equal(ov.daily.length, 14);
    assert.equal(ov.daily[13].total, 1);
    const byDev = await (await fetch(base + '/admin/api/reports?install=ph-0002bb', { headers: { cookie: c } })).json();
    assert.equal(byDev.reports.length, 1);
  } finally { await app.close(); }
});

test('bulk resolve / delete and export', async () => {
  const { app, base } = await boot();
  try {
    for (const t of ['a', 'b', 'c']) await post(base, '/api/report', { app: 'desktop', kind: 'error', title: t });
    const c = await cookie(base);
    const h = { cookie: c, 'X-Jarvis-Admin': '1' };
    const list = (await (await fetch(base + '/admin/api/reports', { headers: h })).json()).reports;
    const ids = list.map((r) => r.id);
    assert.equal((await (await post(base, '/admin/api/reports/bulk', { ids: ids.slice(0, 2), action: 'resolve' }, h)).json()).n, 2);
    assert.equal((await post(base, '/admin/api/reports/bulk', { ids, action: 'delete' }, { cookie: c })).status, 403, 'CSRF guard');
    const csv = await (await fetch(base + '/admin/api/export?format=csv', { headers: h })).text();
    assert.equal(csv.split('\n').length, 4);
    assert.equal((await (await post(base, '/admin/api/reports/bulk', { ids, action: 'delete' }, h)).json()).n, 3);
    assert.equal((await (await fetch(base + '/admin/api/export', { headers: h })).json()).length, 0);
  } finally { await app.close(); }
});

test('location groups push changes over Server-Sent Events', async () => {
  const { app, base, port } = await boot();
  const gid = 'ab'.repeat(16);
  try {
    const events = [];
    const req = http.get({ host: '127.0.0.1', port, path: `/api/loc/${gid}/stream` }, (res) => {
      assert.equal(res.headers['content-type'], 'text/event-stream');
      res.setEncoding('utf8');
      let buf = '';
      res.on('data', (d) => { buf += d; let i; while ((i = buf.indexOf('\n\n')) >= 0) { const chunk = buf.slice(0, i); buf = buf.slice(i + 2); const m = /data: (.*)/.exec(chunk); if (m) events.push(JSON.parse(m[1])); } });
    });
    for (let i = 0; i < 50 && events.length < 1; i++) await new Promise((r) => setTimeout(r, 20));
    assert.equal(events[0].members.length, 0);
    await post(base, `/api/loc/${gid}`, { member: '0123456789abcdef', blob: 'QUJD', ttl: 120 });
    for (let i = 0; i < 50 && events.length < 2; i++) await new Promise((r) => setTimeout(r, 20));
    assert.equal(events[1].members[0].blob, 'QUJD');
    await fetch(base + `/api/loc/${gid}/0123456789abcdef`, { method: 'DELETE' });
    for (let i = 0; i < 50 && events.length < 3; i++) await new Promise((r) => setTimeout(r, 20));
    assert.equal(events[2].members.length, 0);
    const list = await (await fetch(base + `/api/loc/${gid}`)).json();
    assert.deepEqual(list.members, []);
    req.destroy();
    const c = await cookie(base);
    const lo = await (await fetch(base + '/admin/api/locations', { headers: { cookie: c } })).json();
    assert.ok(lo.groups.every((g) => !('blob' in g)) && lo.groups[0].id.endsWith('…'));
  } finally { await app.close(); }
});
