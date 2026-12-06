'use strict';
/**
 * Runtime settings the super-admin can change without a restart (DATA_DIR/settings.json). Environment variables give the first values;
 * once something is changed in the panel the file wins (except values the environment LOCKS, shown as "set by the environment").
 *
 *   relayToken / reportToken   shared secrets the apps must send (empty = open)
 *   publicUrl                  what the apps should use, e.g. wss://jarvis.example.com/ws (announced on the LAN and shown in the panel)
 *   announcement               {text, level, until} shown in JARVIS Desktop / Android (sent with the hello answer)
 *   latest                     {desktop:{version,url,notes}, android:{...}} - the apps show "update available"
 *   minVersion                 {desktop, android} - older apps are told to update (they keep working)
 *   maintenance                true: reports are still accepted, the relay refuses NEW rooms with a friendly error
 *   acceptReports              false: /api/report answers 503 (apps keep their queue)
 *   bannedIps                  [ip|prefix*] refused everywhere (relay, reports, hello)
 *   limits                     {reportsPerMin, hellosPerMin, relayConnPerIp, relayMsgPerSec}
 *   retentionDays              resolved reports older than this are purged daily (0 = keep)
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const DEFAULTS = {
  relayToken: '', reportToken: '', publicUrl: '', announcement: { text: '', level: 'info', until: 0 },
  latest: { desktop: { version: '', url: '', notes: '' }, android: { version: '', url: '', notes: '' } },
  minVersion: { desktop: '', android: '' }, maintenance: false, acceptReports: true, bannedIps: [],
  limits: { reportsPerMin: 60, hellosPerMin: 60, relayConnPerIp: 20, relayMsgPerSec: 80 }, retentionDays: 90,
};

function createSettings(dir, env = {}) {
  const file = path.join(dir, 'settings.json');
  let saved = {};
  try { saved = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { /* first start */ }
  const locked = new Set(Object.keys(env).filter((k) => env[k] !== undefined && env[k] !== ''));
  const merge = (a, b) => {
    const out = { ...a };
    for (const [k, v] of Object.entries(b || {})) out[k] = v && typeof v === 'object' && !Array.isArray(v) && a[k] && typeof a[k] === 'object' ? merge(a[k], v) : v;
    return out;
  };
  let cur = merge(merge(DEFAULTS, saved), {});
  for (const k of locked) cur[k] = env[k];

  function save() {
    const tmp = file + '.tmp';
    const out = { ...cur };
    for (const k of locked) delete out[k];
    fs.writeFileSync(tmp, JSON.stringify(out, null, 1), { mode: 0o600 });
    fs.renameSync(tmp, file);
  }

  function get() { return cur; }
  function set(patch) {
    const p = { ...patch };
    for (const k of locked) delete p[k];
    cur = merge(cur, p);
    if (patch.bannedIps) cur.bannedIps = [...new Set(patch.bannedIps.map(String).map((s) => s.trim()).filter(Boolean))].slice(0, 500);
    save();
    return cur;
  }
  function isBanned(ip) {
    const s = String(ip || '');
    return cur.bannedIps.some((b) => (b.endsWith('*') ? s.startsWith(b.slice(0, -1)) : s === b));
  }
  const newToken = () => crypto.randomBytes(18).toString('base64url');
  /** Public view for the admin panel: tokens are shown (the owner needs them), locked keys are flagged. */
  const view = () => ({ ...cur, locked: [...locked] });

  return { get, set, isBanned, newToken, view, locked };
}

module.exports = { createSettings, DEFAULTS };
