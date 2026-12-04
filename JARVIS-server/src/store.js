'use strict';
/**
 * JARVIS-Server storage: crash / error / issue reports (data/reports.jsonl, one JSON object per line, rewritten compactly when it grows),
 * server events (a ring buffer + data/events.jsonl) and the admin account (data/admin.json, scrypt hash). No database needed.
 *
 * Reports with the same signature (app + kind + title + first stack line) are folded into one entry with a count, so a crash that
 * happens 500 times is one line in the admin panel, not 500.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const MAX_REPORTS = 5000;
const MAX_EVENTS = 500;

function clip(v, n) {
  if (v === undefined || v === null) return '';
  const s = typeof v === 'string' ? v : JSON.stringify(v);
  return s.length > n ? s.slice(0, n) + '…' : s;
}

function createStore(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const reportsFile = path.join(dir, 'reports.jsonl');
  const eventsFile = path.join(dir, 'events.jsonl');
  const adminFile = path.join(dir, 'admin.json');
  /** id -> report */
  const reports = new Map();
  const events = [];

  // ---------------------------------------------------------------------------------------------- load
  try {
    for (const line of fs.readFileSync(reportsFile, 'utf8').split('\n')) {
      if (!line.trim()) continue;
      try { const r = JSON.parse(line); if (r && r.id) reports.set(r.id, r); } catch (e) { /* skip a torn line */ }
    }
  } catch (e) { /* first start */ }
  try {
    const lines = fs.readFileSync(eventsFile, 'utf8').split('\n').filter(Boolean).slice(-MAX_EVENTS);
    for (const l of lines) { try { events.push(JSON.parse(l)); } catch (e) { /* skip */ } }
  } catch (e) { /* first start */ }

  let dirty = 0;
  function persist(r) {
    fs.appendFileSync(reportsFile, JSON.stringify(r) + '\n');
    dirty++;
    if (dirty > 200) compact();
  }
  function compact() {
    dirty = 0;
    const all = [...reports.values()].sort((a, b) => a.lastAt - b.lastAt).slice(-MAX_REPORTS);
    reports.clear();
    for (const r of all) reports.set(r.id, r);
    const tmp = reportsFile + '.tmp';
    fs.writeFileSync(tmp, all.map((r) => JSON.stringify(r)).join('\n') + (all.length ? '\n' : ''));
    fs.renameSync(tmp, reportsFile);
  }

  // ---------------------------------------------------------------------------------------------- reports
  function signature(r) {
    const firstStack = String(r.stack || '').split('\n').map((s) => s.trim()).find((s) => s) || '';
    return crypto.createHash('sha256').update([r.app, r.kind, r.title, firstStack].join('|')).digest('hex').slice(0, 20);
  }

  /** Adds (or folds into an existing open) report. Returns the stored report. */
  function addReport(input, meta = {}) {
    const now = Date.now();
    const r = {
      app: clip(input.app, 20).toLowerCase() || 'unknown',
      kind: ['crash', 'error', 'issue', 'log', 'restart'].includes(input.kind) ? input.kind : 'error',
      title: clip(input.title || input.message, 200) || 'Untitled',
      message: clip(input.message, 4000),
      stack: clip(input.stack, 16000),
      version: clip(input.version, 40),
      device: clip(input.device, 200),
      os: clip(input.os, 120),
      note: clip(input.note, 2000),
      logs: clip(input.logs, 20000),
      install: clip(input.install, 40),
    };
    const dayKey = new Date(now).toISOString().slice(0, 10);
    const sig = signature(r);
    const existing = [...reports.values()].find((x) => x.sig === sig && x.status === 'open');
    if (existing) {
      existing.count += 1;
      existing.lastAt = now;
      existing.days = existing.days || {};
      existing.days[dayKey] = (existing.days[dayKey] || 0) + 1;
      if (r.install && !(existing.installs || []).includes(r.install)) existing.installs = [...(existing.installs || []), r.install].slice(-50);
      if (r.note) existing.note = r.note;
      if (r.logs) existing.logs = r.logs;
      if (r.version) existing.version = r.version;
      persist(existing);
      return existing;
    }
    const rec = { id: crypto.randomBytes(8).toString('hex'), sig, status: 'open', count: 1, firstAt: now, lastAt: now, ip: meta.ip || '', ...r,
      days: { [dayKey]: 1 }, installs: r.install ? [r.install] : [] };
    reports.set(rec.id, rec);
    persist(rec);
    return rec;
  }

  function listReports({ app, kind, status, q, install, limit = 200 } = {}) {
    let all = [...reports.values()];
    if (install) all = all.filter((r) => r.install === install || (r.installs || []).includes(install));
    if (app) all = all.filter((r) => r.app === app);
    if (kind) all = all.filter((r) => r.kind === kind);
    if (status) all = all.filter((r) => r.status === status);
    if (q) { const s = q.toLowerCase(); all = all.filter((r) => (r.title + ' ' + r.message + ' ' + r.stack + ' ' + r.device).toLowerCase().includes(s)); }
    return all.sort((a, b) => b.lastAt - a.lastAt).slice(0, limit);
  }

  function getReport(id) { return reports.get(id) || null; }

  function setStatus(id, status) {
    const r = reports.get(id);
    if (!r) return null;
    r.status = status === 'resolved' ? 'resolved' : 'open';
    persist(r);
    return r;
  }

  function deleteReport(id) {
    const ok = reports.delete(id);
    if (ok) compact();
    return ok;
  }

  /** Report hits per day for the last `n` days (oldest first), split by app: [{day, total, byApp}]. */
  function daily(n = 14) {
    const out = [];
    for (let i = n - 1; i >= 0; i--) out.push({ day: new Date(Date.now() - i * 86400000).toISOString().slice(0, 10), total: 0, byApp: {} });
    const idx = new Map(out.map((d, i) => [d.day, i]));
    for (const r of reports.values()) {
      for (const [day, c] of Object.entries(r.days || { [new Date(r.lastAt).toISOString().slice(0, 10)]: r.count })) {
        const i = idx.get(day);
        if (i === undefined) continue;
        out[i].total += c;
        out[i].byApp[r.app] = (out[i].byApp[r.app] || 0) + c;
      }
    }
    return out;
  }

  function setStatusMany(ids, status) { let n = 0; for (const id of ids || []) if (setStatus(id, status)) n++; return n; }

  function deleteMany(ids) {
    let n = 0;
    for (const id of ids || []) if (reports.delete(id)) n++;
    if (n) compact();
    return n;
  }

  function allReports() { return [...reports.values()].sort((a, b) => b.lastAt - a.lastAt); }

  function counts() {
    const out = { total: reports.size, open: 0, byApp: {}, byKind: {}, last24h: 0 };
    const day = Date.now() - 86400000;
    for (const r of reports.values()) {
      if (r.status === 'open') out.open++;
      out.byApp[r.app] = (out.byApp[r.app] || 0) + r.count;
      out.byKind[r.kind] = (out.byKind[r.kind] || 0) + r.count;
      if (r.lastAt > day) out.last24h++;
    }
    return out;
  }

  // ---------------------------------------------------------------------------------------------- events
  function event(type, text, extra = {}) {
    const e = { at: Date.now(), type, text: clip(text, 500), ...extra };
    events.push(e);
    while (events.length > MAX_EVENTS) events.shift();
    try { fs.appendFileSync(eventsFile, JSON.stringify(e) + '\n'); } catch (err) { /* disk full: keep going */ }
    return e;
  }
  function listEvents(limit = 200) { return events.slice(-limit).reverse(); }

  // ---------------------------------------------------------------------------------------------- admin account
  function hashPassword(pw, salt = crypto.randomBytes(16).toString('hex')) {
    return { salt, hash: crypto.scryptSync(String(pw), salt, 32).toString('hex') };
  }
  function loadAdmin() { try { return JSON.parse(fs.readFileSync(adminFile, 'utf8')); } catch (e) { return null; } }
  function saveAdmin(a) { fs.writeFileSync(adminFile, JSON.stringify(a, null, 1), { mode: 0o600 }); }

  /** Makes sure an admin password exists. Returns the generated password when one had to be created (printed once), else ''. */
  function ensureAdmin(envPassword) {
    if (envPassword) { saveAdmin({ user: 'admin', ...hashPassword(envPassword), fromEnv: true }); return ''; }
    const a = loadAdmin();
    if (a && a.hash) return '';
    const pw = crypto.randomBytes(9).toString('base64url');
    saveAdmin({ user: 'admin', ...hashPassword(pw) });
    return pw;
  }
  function checkPassword(pw) {
    const a = loadAdmin();
    if (!a || !a.hash) return false;
    const h = crypto.scryptSync(String(pw || ''), a.salt, 32);
    return crypto.timingSafeEqual(h, Buffer.from(a.hash, 'hex'));
  }
  function setPassword(pw) { saveAdmin({ user: 'admin', ...hashPassword(pw) }); }

  return { addReport, listReports, getReport, setStatus, deleteReport, setStatusMany, deleteMany, allReports, daily, counts, event, listEvents, ensureAdmin,
    checkPassword, setPassword, compact, dir };
}

module.exports = { createStore, clip };
