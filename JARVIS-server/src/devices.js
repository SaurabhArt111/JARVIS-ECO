'use strict';
/**
 * Devices: every JARVIS Desktop / Android install says hello every few minutes (POST /api/hello), so the admin panel can show which devices
 * exist, which are online, their version, OS, safe mode, whether their phone/PC link is up and when they last crashed.
 *
 *   POST /api/hello  {app, install, name, device, os, version, safeMode, link: {paired, connected, route}, pending}
 *
 * Nothing personal beyond what the app already puts in crash reports (device model / PC name). Stored in data/devices.json.
 */
const fs = require('fs');
const path = require('path');

const MAX_DEVICES = 500;
const ONLINE_MS = 6 * 60 * 1000;

function clip(v, n) { return v === undefined || v === null ? '' : String(v).slice(0, n); }

function createDevices(dir) {
  const file = path.join(dir, 'devices.json');
  /** install -> device */
  const devices = new Map();
  try {
    for (const d of JSON.parse(fs.readFileSync(file, 'utf8'))) if (d && d.install) devices.set(d.install, d);
  } catch (e) { /* first start */ }
  let timer = null;
  function save() {
    if (timer) return;
    timer = setTimeout(() => {
      timer = null;
      try {
        const tmp = file + '.tmp';
        fs.writeFileSync(tmp, JSON.stringify([...devices.values()]));
        fs.renameSync(tmp, file);
      } catch (e) { /* disk full: keep going */ }
    }, 1500);
    timer.unref();
  }

  function hello(input, ip) {
    const install = clip(input.install, 40);
    if (!/^[A-Za-z0-9_-]{6,40}$/.test(install)) return { status: 400, body: { error: 'bad_install' } };
    const now = Date.now();
    const prev = devices.get(install);
    const link = input.link && typeof input.link === 'object' ? input.link : {};
    const d = {
      install,
      app: ['desktop', 'android', 'server'].includes(input.app) ? input.app : 'unknown',
      name: clip(input.name, 80), device: clip(input.device, 160), os: clip(input.os, 120), version: clip(input.version, 40),
      safeMode: Number(input.safeMode) || 0,
      link: { paired: !!link.paired, connected: !!link.connected, route: clip(link.route, 12), peer: clip(link.peer, 80) },
      pending: Number(input.pending) || 0,
      ip: clip(ip, 64), firstSeen: prev ? prev.firstSeen : now, lastSeen: now, hellos: (prev ? prev.hellos : 0) + 1,
      lastCrash: prev ? prev.lastCrash || 0 : 0,
    };
    devices.set(install, d);
    if (devices.size > MAX_DEVICES) {
      const oldest = [...devices.values()].sort((a, b) => a.lastSeen - b.lastSeen)[0];
      devices.delete(oldest.install);
    }
    save();
    return { status: 200, body: { ok: true, serverTime: now } };
  }

  function noteCrash(install) {
    const d = devices.get(install);
    if (d) { d.lastCrash = Date.now(); save(); }
  }

  function list() {
    const now = Date.now();
    return [...devices.values()].map((d) => ({ ...d, online: now - d.lastSeen < ONLINE_MS })).sort((a, b) => b.lastSeen - a.lastSeen);
  }

  function remove(install) { const ok = devices.delete(install); if (ok) save(); return ok; }

  function stats() {
    const l = list();
    return { total: l.length, online: l.filter((d) => d.online).length, byApp: l.reduce((m, d) => { m[d.app] = (m[d.app] || 0) + 1; return m; }, {}) };
  }

  return { hello, noteCrash, list, remove, stats, close: () => { if (timer) clearTimeout(timer); } };
}

module.exports = { createDevices, ONLINE_MS };
