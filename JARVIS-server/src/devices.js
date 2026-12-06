'use strict';
/**
 * Devices: every JARVIS Desktop / Android install says hello every few minutes (POST /api/hello). The panel shows which devices exist,
 * which are online, version, OS, safe mode, link state, last crash and queued reports, and the super-admin can:
 *   - label a device and keep notes on it,
 *   - BLOCK it (its reports, hellos and relay joins are refused),
 *   - queue REMOTE COMMANDS that it picks up with its next hello (and acknowledges in the one after):
 *       message {title, text}      show a notification
 *       upload_logs {}             send a fresh "issue" report with the recent log
 *       sync_now {}                upload queued reports and say hello again right away
 *       safe_mode {level 0..2}     restart in safe mode (desktop)
 *       restart {}                 restart the app (desktop; Android restarts its services)
 *
 *   POST /api/hello  {app, install, name, device, os, version, safeMode, link:{paired, connected, route, peer}, pending, acks:[{id, ok, text}]}
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const MAX_DEVICES = 2000;
const ONLINE_MS = 6 * 60 * 1000;
const COMMANDS = ['message', 'upload_logs', 'sync_now', 'safe_mode', 'restart'];

const clip = (v, n) => (v === undefined || v === null ? '' : String(v).slice(0, n));

function createDevices(dir) {
  const file = path.join(dir, 'devices.json');
  const devices = new Map();
  try { for (const d of JSON.parse(fs.readFileSync(file, 'utf8'))) if (d && d.install) devices.set(d.install, d); } catch (e) { /* first start */ }
  let timer = null;
  function save() {
    if (timer) return;
    timer = setTimeout(() => {
      timer = null;
      try { const tmp = file + '.tmp'; fs.writeFileSync(tmp, JSON.stringify([...devices.values()])); fs.renameSync(tmp, file); } catch (e) { /* disk full */ }
    }, 1500);
    timer.unref();
  }

  const validInstall = (s) => /^[A-Za-z0-9_-]{6,48}$/.test(String(s || ''));

  function hello(input, ip) {
    const install = clip(input.install, 48);
    if (!validInstall(install)) return { status: 400, body: { ok: false, error: 'bad_install' } };
    const prev = devices.get(install);
    if (prev && prev.blocked) return { status: 403, body: { ok: false, error: 'blocked' } };
    const now = Date.now();
    const link = input.link && typeof input.link === 'object' ? input.link : {};
    const d = {
      ...(prev || {}),
      install,
      app: ['desktop', 'android'].includes(input.app) ? input.app : 'unknown',
      name: clip(input.name, 80), device: clip(input.device, 160), os: clip(input.os, 120), version: clip(input.version, 40),
      safeMode: Number(input.safeMode) || 0,
      link: { paired: !!link.paired, connected: !!link.connected, route: clip(link.route, 12), peer: clip(link.peer, 80) },
      pending: Number(input.pending) || 0,
      ip: clip(ip, 64), firstSeen: prev ? prev.firstSeen : now, lastSeen: now, hellos: (prev ? prev.hellos : 0) + 1,
      lastCrash: prev ? prev.lastCrash || 0 : 0, crashes: prev ? prev.crashes || 0 : 0,
      label: prev ? prev.label || '' : '', notes: prev ? prev.notes || '' : '', commands: prev ? prev.commands || [] : [],
      uptime: Number(input.uptime) || 0, mem: Number(input.mem) || 0,
    };
    // acknowledgements of earlier commands
    for (const a of Array.isArray(input.acks) ? input.acks.slice(0, 20) : []) {
      const c = d.commands.find((x) => x.id === a.id);
      if (c && !c.doneAt) { c.doneAt = now; c.ok = !!a.ok; c.result = clip(a.text, 300); }
    }
    // hand out what is waiting (each command is delivered until acknowledged, at most 5 times)
    const out = [];
    for (const c of d.commands) {
      if (c.doneAt || (c.tries || 0) >= 5) continue;
      c.tries = (c.tries || 0) + 1; c.deliveredAt = now;
      out.push({ id: c.id, type: c.type, args: c.args || {} });
    }
    d.commands = d.commands.slice(-30);
    devices.set(install, d);
    if (devices.size > MAX_DEVICES) {
      const oldest = [...devices.values()].sort((a, b) => a.lastSeen - b.lastSeen)[0];
      devices.delete(oldest.install);
    }
    save();
    return { status: 200, body: { ok: true, serverTime: now, commands: out } };
  }

  function isBlocked(install) { const d = devices.get(String(install || '')); return !!(d && d.blocked); }

  function noteCrash(install) {
    const d = devices.get(install);
    if (d) { d.lastCrash = Date.now(); d.crashes = (d.crashes || 0) + 1; save(); }
  }

  function list() {
    const now = Date.now();
    return [...devices.values()].map((d) => ({ ...d, online: now - d.lastSeen < ONLINE_MS, waiting: (d.commands || []).filter((c) => !c.doneAt).length }))
      .sort((a, b) => b.lastSeen - a.lastSeen);
  }

  function get(install) { const d = devices.get(install); return d ? { ...d, online: Date.now() - d.lastSeen < ONLINE_MS } : null; }

  function patch(install, p) {
    const d = devices.get(install);
    if (!d) return null;
    if (typeof p.label === 'string') d.label = clip(p.label, 60);
    if (typeof p.notes === 'string') d.notes = clip(p.notes, 2000);
    if (typeof p.blocked === 'boolean') d.blocked = p.blocked;
    save();
    return d;
  }

  function command(install, type, args, by) {
    const d = devices.get(install);
    if (!d) return { error: 'not_found' };
    if (!COMMANDS.includes(type)) return { error: 'bad_command' };
    const safeArgs = {};
    if (type === 'message') { safeArgs.title = clip(args && args.title, 80) || 'JARVIS'; safeArgs.text = clip(args && args.text, 500); }
    if (type === 'safe_mode') safeArgs.level = Math.max(0, Math.min(2, Number(args && args.level) || 0));
    const c = { id: crypto.randomBytes(6).toString('hex'), type, args: safeArgs, createdAt: Date.now(), by: clip(by, 40), tries: 0 };
    d.commands = [...(d.commands || []), c].slice(-30);
    save();
    return { ok: true, command: c };
  }

  /** Queue a command for every device of one app (or all) - used by the broadcast tools. Returns how many. */
  function commandAll(app, type, args, by) {
    let n = 0;
    for (const d of devices.values()) if ((!app || d.app === app) && !d.blocked && command(d.install, type, args, by).ok) n++;
    return n;
  }

  function remove(install) { const ok = devices.delete(install); if (ok) save(); return ok; }

  function stats() {
    const l = list();
    const byVersion = {};
    for (const d of l) { const k = `${d.app} ${d.version || '?'}`; byVersion[k] = (byVersion[k] || 0) + 1; }
    return {
      total: l.length, online: l.filter((d) => d.online).length, blocked: l.filter((d) => d.blocked).length,
      safeMode: l.filter((d) => d.online && d.safeMode).length, linked: l.filter((d) => d.online && d.link && d.link.connected).length,
      byApp: l.reduce((m, d) => { m[d.app] = (m[d.app] || 0) + 1; return m; }, {}), byVersion,
    };
  }

  return { hello, isBlocked, noteCrash, list, get, patch, command, commandAll, remove, stats, validInstall,
    close: () => { if (timer) { clearTimeout(timer); timer = null; } } };
}

module.exports = { createDevices, ONLINE_MS, COMMANDS };
