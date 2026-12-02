'use strict';
/**
 * Live location groups (like WhatsApp live location, for 2 or more people / devices). End-to-end encrypted: the apps derive the group id
 * and an AES-256-GCM key from the group's invite code (docs/LINK_PROTOCOL.md §10), so this server only ever sees a random group id, random member
 * ids and ciphertext. It cannot read names or positions, and nothing is written to disk: positions expire after the time each member chose.
 *
 *   POST   /api/loc/<gid>            {member, blob, ttl}  share / update my position (ttl: seconds, 60 … 86400)
 *   GET    /api/loc/<gid>                                  everyone's latest blobs
 *   DELETE /api/loc/<gid>/<member>                         stop sharing
 */
const HEX32 = /^[0-9a-f]{32}$/;
const HEX16 = /^[0-9a-f]{16}$/;
const MAX_MEMBERS = 20;
const MAX_BLOB = 4096;

function createLocations() {
  /** gid -> Map(member -> {blob, at, until}) */
  const groups = new Map();

  function sweep() {
    const now = Date.now();
    for (const [gid, m] of groups) {
      for (const [id, v] of m) if (v.until < now) m.delete(id);
      if (m.size === 0) groups.delete(gid);
    }
  }
  const timer = setInterval(sweep, 30000);
  timer.unref();

  function update(gid, member, blob, ttl) {
    if (!HEX32.test(gid) || !HEX16.test(member)) return { status: 400, body: { error: 'bad_id' } };
    if (typeof blob !== 'string' || blob.length > MAX_BLOB || !/^[A-Za-z0-9+/=]+$/.test(blob)) return { status: 400, body: { error: 'bad_blob' } };
    const t = Math.max(60, Math.min(86400, Number(ttl) || 900));
    let m = groups.get(gid);
    if (!m) { m = new Map(); groups.set(gid, m); }
    if (!m.has(member) && m.size >= MAX_MEMBERS) return { status: 409, body: { error: 'group_full' } };
    const now = Date.now();
    m.set(member, { blob, at: now, until: now + t * 1000 });
    return { status: 200, body: { ok: true, members: m.size } };
  }

  function list(gid) {
    if (!HEX32.test(gid)) return { status: 400, body: { error: 'bad_id' } };
    sweep();
    const m = groups.get(gid);
    return { status: 200, body: { members: m ? [...m].map(([member, v]) => ({ member, blob: v.blob, at: v.at, until: v.until })) : [] } };
  }

  function leave(gid, member) {
    const m = groups.get(gid);
    if (m) { m.delete(member); if (m.size === 0) groups.delete(gid); }
    return { status: 200, body: { ok: true } };
  }

  function stats() {
    let members = 0;
    for (const m of groups.values()) members += m.size;
    return { groups: groups.size, members };
  }

  return { update, list, leave, stats, close: () => clearInterval(timer) };
}

module.exports = { createLocations };
