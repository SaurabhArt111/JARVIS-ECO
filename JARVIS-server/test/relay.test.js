'use strict';
const test = require('node:test');
const assert = require('node:assert');
const http = require('http');
const { WebSocket } = require('ws');
const { createRelay, broadcastFor, VERSION } = require('../src/relay');

const ROOM = 'a'.repeat(32);
const DEV1 = '1'.repeat(16);
const DEV2 = '2'.repeat(16);
const DEV3 = '3'.repeat(16);

function open(port) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
    const inbox = [];
    const waiters = [];
    ws.on('message', (d) => {
      const m = JSON.parse(d.toString());
      const w = waiters.shift();
      if (w) w(m); else inbox.push(m);
    });
    ws.next = () => new Promise((res) => { const m = inbox.shift(); if (m) res(m); else waiters.push(res); });
    ws.closed = new Promise((res) => ws.on('close', (code) => res(code)));
    ws.on('open', () => resolve(ws));
    ws.on('error', reject);
  });
}

async function withRelay(opts, fn) {
  const relay = createRelay({ log: () => {}, ...opts });
  const port = await relay.listen(0, '127.0.0.1');
  try { await fn(port, relay); } finally { await relay.close(); }
}

test('two members join a room and frames are forwarded unchanged', async () => {
  await withRelay({}, async (port, relay) => {
    const a = await open(port);
    a.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, kind: 'desktop' }));
    assert.deepStrictEqual(await a.next(), { r: 'joined', peers: 0, version: VERSION });
    const b = await open(port);
    b.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV2, kind: 'android' }));
    assert.strictEqual((await b.next()).peers, 1);
    assert.deepStrictEqual(await b.next(), { r: 'peer', state: 'online', dev: DEV1 });
    assert.deepStrictEqual(await a.next(), { r: 'peer', state: 'online', dev: DEV2 });
    const frame = { t: 'sec', n: 1, c: 'AAAA' };
    b.send(JSON.stringify(frame));
    assert.deepStrictEqual(await a.next(), frame);
    a.send(JSON.stringify({ t: 'sec', n: 1, c: 'BBBB' }));
    assert.deepStrictEqual(await b.next(), { t: 'sec', n: 1, c: 'BBBB' });
    assert.strictEqual(relay.stats().rooms, 1);
    b.close();
    assert.deepStrictEqual(await a.next(), { r: 'peer', state: 'offline', dev: DEV2 });
    a.close();
    await a.closed;
  });
});

test('a third device is refused, the same device reconnecting replaces the old socket', async () => {
  await withRelay({}, async (port) => {
    const a = await open(port); a.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1 })); await a.next();
    const b = await open(port); b.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV2 })); await b.next(); await b.next(); await a.next();
    const c = await open(port); c.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV3 }));
    assert.deepStrictEqual(await c.next(), { r: 'error', code: 'room_full' });
    assert.strictEqual(await c.closed, 4004);
    const b2 = await open(port); b2.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV2 }));
    assert.strictEqual(await b.closed, 4009);
    assert.strictEqual((await b2.next()).r, 'joined');
    b2.send(JSON.stringify({ hello: 1 }));
    let m = await a.next();
    while (m.r === 'peer') m = await a.next();
    assert.deepStrictEqual(m, { hello: 1 });
    a.close(); b2.close();
  });
});

test('token, join validation and path checks', async () => {
  await withRelay({ token: 's3cret' }, async (port) => {
    const a = await open(port);
    a.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, token: 'nope' }));
    assert.deepStrictEqual(await a.next(), { r: 'error', code: 'token' });
    assert.strictEqual(await a.closed, 4003);
    const b = await open(port);
    b.send(JSON.stringify({ r: 'join', room: 'XYZ', dev: DEV1, token: 's3cret' }));
    assert.deepStrictEqual(await b.next(), { r: 'error', code: 'bad_join' });
    const c = await open(port);
    c.send(JSON.stringify({ t: 'sec' }));
    assert.deepStrictEqual(await c.next(), { r: 'error', code: 'join_first' });
    const d = await open(port);
    d.send(JSON.stringify({ r: 'join', room: ROOM, dev: DEV1, token: 's3cret' }));
    assert.strictEqual((await d.next()).r, 'joined');
    d.close();
    await assert.rejects(new Promise((resolve, reject) => {
      const w = new WebSocket(`ws://127.0.0.1:${port}/other`); w.on('open', resolve); w.on('error', reject);
    }));
  });
});

test('health endpoint and per-IP connection limit', async () => {
  await withRelay({ maxConnPerIp: 2 }, async (port) => {
    const body = await new Promise((resolve) => http.get(`http://127.0.0.1:${port}/health`, (r) => { let s = ''; r.on('data', (c) => { s += c; }); r.on('end', () => resolve(JSON.parse(s))); }));
    assert.strictEqual(body.ok, true);
    const a = await open(port); const b = await open(port);
    await assert.rejects(open(port));
    a.close(); b.close();
  });
});

test('broadcast address helper', () => {
  assert.strictEqual(broadcastFor('192.168.1.23', '255.255.255.0'), '192.168.1.255');
  assert.strictEqual(broadcastFor('10.0.5.9', '255.255.0.0'), '10.0.255.255');
});
