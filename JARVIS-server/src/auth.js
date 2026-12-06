'use strict';
/**
 * Super-admin accounts (DATA_DIR/admins.json): several people, three roles, optional two-step sign-in (TOTP, any authenticator app).
 *
 *   owner   everything, including accounts, tokens, server settings and backups
 *   admin   reports, devices (incl. remote commands and blocking), relay, announcements
 *   viewer  read-only
 *
 * Passwords: scrypt. Sessions: an HMAC-signed HttpOnly SameSite=Strict cookie holding user, expiry and the user's session generation
 * (changing the password or "sign out everywhere" bumps it, which kills every old cookie). The first start creates "admin" (owner) with a
 * random password printed once (or ADMIN_PASSWORD). The v2 data/admin.json is migrated automatically.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROLES = ['owner', 'admin', 'viewer'];
const SESSION_HOURS = 12;

// ------------------------------------------------------------------------------------------------ TOTP (RFC 6238)
const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
function b32encode(buf) {
  let bits = 0; let val = 0; let out = '';
  for (const b of buf) { val = (val << 8) | b; bits += 8; while (bits >= 5) { out += B32[(val >>> (bits - 5)) & 31]; bits -= 5; } }
  if (bits > 0) out += B32[(val << (5 - bits)) & 31];
  return out;
}
function b32decode(s) {
  const clean = String(s || '').toUpperCase().replace(/[^A-Z2-7]/g, '');
  let bits = 0; let val = 0; const out = [];
  for (const c of clean) { val = (val << 5) | B32.indexOf(c); bits += 5; if (bits >= 8) { out.push((val >>> (bits - 8)) & 255); bits -= 8; } }
  return Buffer.from(out);
}
function totp(secret, t = Date.now(), step = 30) {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(t / 1000 / step)));
  const h = crypto.createHmac('sha1', b32decode(secret)).update(counter).digest();
  const o = h[h.length - 1] & 15;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1000000)).padStart(6, '0');
}
function totpOk(secret, code) {
  const c = String(code || '').replace(/\s/g, '');
  if (!/^\d{6}$/.test(c)) return false;
  return [-1, 0, 1].some((w) => totp(secret, Date.now() + w * 30000) === c);
}

// ------------------------------------------------------------------------------------------------ accounts
function createAuth(dir, { envPassword = '' } = {}) {
  const file = path.join(dir, 'admins.json');
  const keyFile = path.join(dir, 'session.key');
  let secret;
  try { secret = fs.readFileSync(keyFile); if (secret.length < 32) throw new Error('short'); } catch (e) { secret = crypto.randomBytes(32); fs.writeFileSync(keyFile, secret, { mode: 0o600 }); }

  let users = [];
  try { users = JSON.parse(fs.readFileSync(file, 'utf8')).users || []; } catch (e) { /* first start or v2 */ }
  if (!users.length) {
    try { // v2 single admin
      const a = JSON.parse(fs.readFileSync(path.join(dir, 'admin.json'), 'utf8'));
      if (a && a.hash) users = [{ user: 'admin', role: 'owner', salt: a.salt, hash: a.hash, gen: 1, created: Date.now() }];
    } catch (e) { /* none */ }
  }
  const save = () => { const tmp = file + '.tmp'; fs.writeFileSync(tmp, JSON.stringify({ users }, null, 1), { mode: 0o600 }); fs.renameSync(tmp, file); };
  const hash = (pw, salt = crypto.randomBytes(16).toString('hex')) => ({ salt, hash: crypto.scryptSync(String(pw), salt, 32).toString('hex') });
  const find = (u) => users.find((x) => x.user === String(u || '').toLowerCase());

  let createdPassword = '';
  if (envPassword) {
    const owner = find('admin') || users.find((u) => u.role === 'owner');
    if (owner) { Object.assign(owner, hash(envPassword)); owner.fromEnv = true; } else users.push({ user: 'admin', role: 'owner', ...hash(envPassword), gen: 1, created: Date.now(), fromEnv: true });
    save();
  } else if (!users.length) {
    createdPassword = crypto.randomBytes(12).toString('base64url');
    users.push({ user: 'admin', role: 'owner', ...hash(createdPassword), gen: 1, created: Date.now() });
    save();
  }

  function checkPassword(user, pw) {
    const u = find(user);
    if (!u) { crypto.scryptSync(String(pw || ''), 'x'.repeat(32), 32); return null; }  // same time for unknown users
    const h = crypto.scryptSync(String(pw || ''), u.salt, 32);
    return crypto.timingSafeEqual(h, Buffer.from(u.hash, 'hex')) ? u : null;
  }

  const sign = (v) => crypto.createHmac('sha256', secret).update(v).digest('base64url');
  function cookieFor(u, secure) {
    const exp = Date.now() + SESSION_HOURS * 3600000;
    const v = `${Buffer.from(u.user).toString('base64url')}.${u.gen || 1}.${exp}`;
    return `jadm=${v}.${sign(v)}; HttpOnly; SameSite=Strict; Path=/admin; Max-Age=${SESSION_HOURS * 3600}${secure ? '; Secure' : ''}`;
  }
  function session(req) {
    const m = /(?:^|;\s*)jadm=([A-Za-z0-9_-]+)\.(\d+)\.(\d+)\.([A-Za-z0-9_-]+)/.exec(req.headers.cookie || '');
    if (!m) return null;
    const v = `${m[1]}.${m[2]}.${m[3]}`;
    const good = sign(v);
    if (good.length !== m[4].length || !crypto.timingSafeEqual(Buffer.from(good), Buffer.from(m[4]))) return null;
    if (Number(m[3]) < Date.now()) return null;
    const u = find(Buffer.from(m[1], 'base64url').toString());
    if (!u || u.disabled || String(u.gen || 1) !== m[2]) return null;
    return { user: u.user, role: u.role, totp: !!u.totp };
  }
  const can = (s, need) => !!s && ROLES.indexOf(s.role) <= ROLES.indexOf(need);

  function list() { return users.map((u) => ({ user: u.user, role: u.role, totp: !!u.totp, created: u.created, lastLogin: u.lastLogin || 0, disabled: !!u.disabled })); }
  function add(user, role, pw) {
    const name = String(user || '').toLowerCase().trim();
    if (!/^[a-z0-9._-]{3,32}$/.test(name)) return { error: 'Use 3-32 letters, digits, dot, dash or underscore.' };
    if (find(name)) return { error: 'That name is taken.' };
    if (!ROLES.includes(role)) return { error: 'Unknown role.' };
    if (String(pw || '').length < 10) return { error: 'Use a password of at least 10 characters.' };
    users.push({ user: name, role, ...hash(pw), gen: 1, created: Date.now() });
    save();
    return { ok: true };
  }
  function patch(user, p) {
    const u = find(user);
    if (!u) return { error: 'not_found' };
    if (p.role && ROLES.includes(p.role)) {
      if (u.role === 'owner' && p.role !== 'owner' && users.filter((x) => x.role === 'owner' && !x.disabled).length < 2) return { error: 'Keep at least one owner.' };
      u.role = p.role;
    }
    if (typeof p.disabled === 'boolean') {
      if (p.disabled && u.role === 'owner' && users.filter((x) => x.role === 'owner' && !x.disabled).length < 2) return { error: 'Keep at least one owner.' };
      u.disabled = p.disabled; u.gen = (u.gen || 1) + 1;
    }
    if (p.password) { if (String(p.password).length < 10) return { error: 'Use at least 10 characters.' }; Object.assign(u, hash(p.password)); u.gen = (u.gen || 1) + 1; }
    if (p.resetTotp) { delete u.totp; delete u.totpPending; }
    if (p.signOutEverywhere) u.gen = (u.gen || 1) + 1;
    save();
    return { ok: true };
  }
  function remove(user) {
    const u = find(user);
    if (!u) return { error: 'not_found' };
    if (u.role === 'owner' && users.filter((x) => x.role === 'owner').length < 2) return { error: 'Keep at least one owner.' };
    users = users.filter((x) => x !== u);
    save();
    return { ok: true };
  }
  function touchLogin(user) { const u = find(user); if (u) { u.lastLogin = Date.now(); save(); } }

  function totpStart(user) {
    const u = find(user);
    if (!u) return { error: 'not_found' };
    u.totpPending = b32encode(crypto.randomBytes(20));
    save();
    return { secret: u.totpPending, uri: `otpauth://totp/JARVIS%20Server:${encodeURIComponent(u.user)}?secret=${u.totpPending}&issuer=JARVIS%20Server` };
  }
  function totpConfirm(user, code) {
    const u = find(user);
    if (!u || !u.totpPending) return { error: 'Start the setup first.' };
    if (!totpOk(u.totpPending, code)) return { error: 'That code is not right. Check the phone clock.' };
    u.totp = u.totpPending; delete u.totpPending; save();
    return { ok: true };
  }
  function totpCheck(u, code) { return !u.totp || totpOk(u.totp, code); }

  return { checkPassword, cookieFor, session, can, list, add, patch, remove, touchLogin, totpStart, totpConfirm, totpCheck, createdPassword, find };
}

module.exports = { createAuth, totp, b32encode, b32decode, ROLES };
