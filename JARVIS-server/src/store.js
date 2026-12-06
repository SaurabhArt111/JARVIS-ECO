'use strict';
/**
 * Reports and events, kept as JSON lines in DATA_DIR (no database needed; fine for tens of thousands of reports).
 *
 *  reports.jsonl   crash / error / issue / restart / log reports from JARVIS Desktop, JARVIS Android and this server. Identical reports
 *                  (app + kind + title + first stack line) fold into one entry with a counter, per-day histogram, the devices and
 *                  versions that hit it. A report marked "fixed in X" that comes back from version X or newer is REOPENED as a regression.
 *  events.jsonl    server starts, crashes, sign-ins, admin actions (the audit log).
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const KINDS = ['crash', 'error', 'issue', 'log', 'restart', 'anr'];
const MAX_EVENTS = 2000;

function clip(v, n) {
  if (v === undefined || v === null) return '';
  const s = typeof v === 'string' ? v : JSON.stringify(v);
  return s.length > n ? s.slice(0, n) + '…' : s;
}

/** "5.10.2" > "5.9" (numbers compared part by part; text suffixes ignored). */
function cmpVersion(a, b) {
  const pa = String(a || '').split(/[.\-+ ]/).map((x) => parseInt(x, 10) || 0);
  const pb = String(b || '').split(/[.\-+ ]/).map((x) => parseInt(x, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d > 0 ? 1 : -1;
  }
  return 0;
}

function createStore(dir, opts = {}) {
  fs.mkdirSync(dir, { recursive: true });
  const maxReports = opts.maxReports || 10000;
  const reportsFile = path.join(dir, 'reports.jsonl');
  const eventsFile = path.join(dir, 'events.jsonl');
  const reports = new Map();
  const bySig = new Map();
  const events = [];
  const listeners = new Set();

  try {
    for (const line of fs.readFileSync(reportsFile, 'utf8').split('\n')) {
      if (!line.trim()) continue;
      try { const r = JSON.parse(line); if (r && r.id) { if (r.deleted) reports.delete(r.id); else reports.set(r.id, r); } } catch (e) { /* torn line */ }
    }
  } catch (e) { /* first start */ }
  for (const r of reports.values()) bySig.set(r.sig, r.id);
  try {
    for (const l of fs.readFileSync(eventsFile, 'utf8').split('\n').filter(Boolean).slice(-MAX_EVENTS)) { try { events.push(JSON.parse(l)); } catch (e) { /* skip */ } }
  } catch (e) { /* first start */ }

  let appended = 0;
  function persist(r) {
    try { fs.appendFileSync(reportsFile, JSON.stringify(r) + '\n'); } catch (e) { /* disk full: keep serving from memory */ }
    if (++appended > 500) compact();
  }
  function compact() {
    appended = 0;
    let all = [...reports.values()].sort((a, b) => a.lastAt - b.lastAt);
    if (all.length > maxReports) {
      // drop the oldest RESOLVED first, then the oldest of anything
      const drop = new Set(all.filter((r) => r.status === 'resolved').slice(0, all.length - maxReports).map((r) => r.id));
      all = all.filter((r) => !drop.has(r.id));
      if (all.length > maxReports) all = all.slice(-maxReports);
      reports.clear(); bySig.clear();
      for (const r of all) { reports.set(r.id, r); bySig.set(r.sig, r.id); }
    }
    const tmp = reportsFile + '.tmp';
    try {
      fs.writeFileSync(tmp, all.map((r) => JSON.stringify(r)).join('\n') + (all.length ? '\n' : ''));
      fs.renameSync(tmp, reportsFile);
    } catch (e) { /* disk full */ }
  }

  function emit(type, data) { for (const fn of listeners) { try { fn(type, data); } catch (e) { /* listener gone */ } } }

  function signature(r) {
    const lines = String(r.stack || '').split('\n').map((s) => s.trim()).filter((s) => s && !/^(=====|Traceback|JARVIS crash record|time:|thread:)/.test(s));
    // the line that NAMES the problem (exception / fatal signal) is what makes two reports "the same"; thread dumps around it are noise
    const firstStack = lines.find((s) => /(Error|Exception|fatal|SIG[A-Z]{3,}|signal \d|Abort|caused by)/i.test(s)) || lines[0] || '';
    // numbers (addresses, line counts, durations) are noise for "is it the same problem"
    const norm = (s) => String(s || '').replace(/0x[0-9a-f]+/gi, '0x').replace(/\d+/g, '#');
    return crypto.createHash('sha256').update([r.app, r.kind, norm(r.title), norm(firstStack)].join('|')).digest('hex').slice(0, 20);
  }

  /** Adds or folds a report. Returns {report, isNew, regression}. */
  function addReport(input, meta = {}) {
    const now = Date.now();
    const r = {
      app: clip(input.app, 20).toLowerCase().replace(/[^a-z0-9_-]/g, '') || 'unknown',
      kind: KINDS.includes(input.kind) ? input.kind : 'error',
      title: clip(input.title || input.message, 240) || 'Untitled',
      message: clip(input.message, 8000),
      stack: clip(input.stack, 64000),
      version: clip(input.version, 40),
      device: clip(input.device, 200),
      os: clip(input.os, 160),
      note: clip(input.note, 4000),
      logs: clip(input.logs, 64000),
      install: clip(input.install, 48),
      safeMode: Number(input.safe_mode ?? input.safeMode) || 0,
      occurredAt: Number(input.at) || now,
    };
    const dayKey = new Date(now).toISOString().slice(0, 10);
    const sig = signature(r);
    const existing = reports.get(bySig.get(sig));
    if (existing) {
      let regression = false;
      if (existing.status === 'resolved') {
        if (existing.fixedIn && r.version && cmpVersion(r.version, existing.fixedIn) >= 0) { existing.status = 'open'; existing.regression = true; regression = true; }
        else if (!existing.fixedIn) { existing.status = 'open'; regression = true; existing.regression = true; }
        else { // an old version still crashing after the fix: count it, keep it resolved
          existing.oldVersionHits = (existing.oldVersionHits || 0) + 1;
        }
      }
      existing.count += 1;
      existing.lastAt = now;
      existing.days = existing.days || {};
      existing.days[dayKey] = (existing.days[dayKey] || 0) + 1;
      const keys = Object.keys(existing.days).sort();
      for (const k of keys.slice(0, Math.max(0, keys.length - 60))) delete existing.days[k];
      if (r.install && !(existing.installs || []).includes(r.install)) existing.installs = [...(existing.installs || []), r.install].slice(-100);
      if (r.version) { existing.versions = existing.versions || {}; existing.versions[r.version] = (existing.versions[r.version] || 0) + 1; existing.version = r.version; }
      if (r.note) existing.note = r.note;
      if (r.logs) existing.logs = r.logs;
      if (r.stack && r.stack.length > (existing.stack || '').length) existing.stack = r.stack;
      if (r.device) existing.device = r.device;
      if (r.os) existing.os = r.os;
      persist(existing);
      emit('report', { id: existing.id, isNew: false, regression });
      return { report: existing, isNew: false, regression };
    }
    const rec = {
      id: crypto.randomBytes(8).toString('hex'), sig, status: 'open', count: 1, firstAt: now, lastAt: now, ip: meta.ip || '', ...r,
      days: { [dayKey]: 1 }, installs: r.install ? [r.install] : [], versions: r.version ? { [r.version]: 1 } : {}, tags: [], comments: [], fixedIn: '',
    };
    reports.set(rec.id, rec);
    bySig.set(sig, rec.id);
    persist(rec);
    emit('report', { id: rec.id, isNew: true });
    return { report: rec, isNew: true, regression: false };
  }

  function listReports({ app, kind, status, q, install, tag, since, limit = 500 } = {}) {
    let all = [...reports.values()];
    if (install) all = all.filter((r) => r.install === install || (r.installs || []).includes(install));
    if (app) all = all.filter((r) => r.app === app);
    if (kind) all = all.filter((r) => r.kind === kind);
    if (status === 'regression') all = all.filter((r) => r.regression && r.status === 'open');
    else if (status) all = all.filter((r) => r.status === status);
    if (tag) all = all.filter((r) => (r.tags || []).includes(tag));
    if (since) all = all.filter((r) => r.lastAt >= since);
    if (q) {
      const s = q.toLowerCase();
      all = all.filter((r) => `${r.title} ${r.message} ${r.stack} ${r.device} ${r.version} ${(r.tags || []).join(' ')} ${r.id}`.toLowerCase().includes(s));
    }
    return all.sort((a, b) => b.lastAt - a.lastAt).slice(0, limit);
  }

  const getReport = (id) => reports.get(id) || null;

  function update(id, patch, who = '') {
    const r = reports.get(id);
    if (!r) return null;
    if (patch.status) {
      r.status = patch.status === 'resolved' ? 'resolved' : patch.status === 'ignored' ? 'ignored' : 'open';
      if (r.status !== 'open') r.regression = false;
      r.resolvedAt = r.status === 'open' ? 0 : Date.now();
      r.resolvedBy = r.status === 'open' ? '' : who;
    }
    if (typeof patch.fixedIn === 'string') r.fixedIn = clip(patch.fixedIn.trim(), 40);
    if (Array.isArray(patch.tags)) r.tags = [...new Set(patch.tags.map((t) => clip(String(t).trim().toLowerCase(), 24)).filter(Boolean))].slice(0, 12);
    if (typeof patch.assignee === 'string') r.assignee = clip(patch.assignee, 40);
    if (typeof patch.comment === 'string' && patch.comment.trim()) {
      r.comments = [...(r.comments || []), { at: Date.now(), by: who, text: clip(patch.comment.trim(), 2000) }].slice(-100);
    }
    persist(r);
    emit('report', { id, isNew: false });
    return r;
  }

  function updateMany(ids, patch, who) { let n = 0; for (const id of ids || []) if (update(id, patch, who)) n++; return n; }

  function deleteMany(ids) {
    let n = 0;
    for (const id of ids || []) { const r = reports.get(id); if (r) { reports.delete(id); bySig.delete(r.sig); n++; } }
    if (n) compact();
    return n;
  }

  /** Delete resolved/ignored reports not seen for `days` days. */
  function purge(days) {
    const before = Date.now() - days * 86400000;
    return deleteMany([...reports.values()].filter((r) => r.status !== 'open' && r.lastAt < before).map((r) => r.id));
  }

  function daily(n = 14) {
    const out = [];
    for (let i = n - 1; i >= 0; i--) out.push({ day: new Date(Date.now() - i * 86400000).toISOString().slice(0, 10), total: 0, byApp: {}, crashes: 0 });
    const idx = new Map(out.map((d, i) => [d.day, i]));
    for (const r of reports.values()) {
      for (const [day, c] of Object.entries(r.days || {})) {
        const i = idx.get(day);
        if (i === undefined) continue;
        out[i].total += c;
        out[i].byApp[r.app] = (out[i].byApp[r.app] || 0) + c;
        if (r.kind === 'crash') out[i].crashes += c;
      }
    }
    return out;
  }

  function counts() {
    const out = { total: reports.size, open: 0, regressions: 0, byApp: {}, byKind: {}, last24h: 0, hits24h: 0, topVersions: {} };
    const day = Date.now() - 86400000;
    const today = new Date().toISOString().slice(0, 10);
    for (const r of reports.values()) {
      if (r.status === 'open') out.open++;
      if (r.status === 'open' && r.regression) out.regressions++;
      out.byApp[r.app] = (out.byApp[r.app] || 0) + r.count;
      out.byKind[r.kind] = (out.byKind[r.kind] || 0) + r.count;
      if (r.lastAt > day) { out.last24h++; out.hits24h += (r.days || {})[today] || 0; }
      for (const [v, n] of Object.entries(r.versions || {})) { const k = `${r.app} ${v}`; out.topVersions[k] = (out.topVersions[k] || 0) + n; }
    }
    out.topVersions = Object.entries(out.topVersions).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k, n]) => ({ k, n }));
    return out;
  }

  function allReports() { return [...reports.values()].sort((a, b) => b.lastAt - a.lastAt); }

  function event(type, text, extra = {}) {
    const e = { at: Date.now(), type, text: clip(text, 600), ...extra };
    events.push(e);
    while (events.length > MAX_EVENTS) events.shift();
    try { fs.appendFileSync(eventsFile, JSON.stringify(e) + '\n'); } catch (err) { /* disk full */ }
    emit('event', e);
    return e;
  }
  const listEvents = (limit = 500, type = '') => events.filter((e) => !type || e.type === type).slice(-limit).reverse();

  return {
    addReport, listReports, getReport, update, updateMany, deleteMany, purge, daily, counts, allReports, compact, event, listEvents, signature,
    on: (fn) => { listeners.add(fn); return () => listeners.delete(fn); }, dir,
  };
}

module.exports = { createStore, clip, cmpVersion, KINDS };
