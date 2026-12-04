'use strict';
/**
 * Live location groups (like WhatsApp live location, for 2–20 people / devices). End-to-end encrypted: the apps derive the group id and an
 * AES-256-GCM key from the group's invite code (docs/LINK_PROTOCOL.md §10), so this server only ever sees a random group id, random member
 * ids and ciphertext. It cannot read names or positions, and positions are never written to disk: they expire after the time each member chose.
 *
 *   POST   /api/loc/<gid>            {member, blob, ttl}   share / update my position (ttl: seconds, 60 … 86400)
 *   GET    /api/loc/<gid>                                   everyone's latest blobs (+ the group's own info)
 *   GET    /api/loc/<gid>/stream                            Server-Sent Events: a "members" event now and after every change (live map, no polling)
 *   DELETE /api/loc/<gid>/<member>                          stop sharing
 *
 * v2.1: the group lives on while anyone is sharing and for 10 minutes after (so a member who refreshes slowly doesn't break it), the stream
 * pushes changes instantly, and the admin panel sees group counts and ages (never contents).
 */
const HEX32 = /^[0-9a-f]{32}$/;
const HEX16 = /^[0-9a-f]{16}$/;
const MAX_MEMBERS = 20;
const MAX_BLOB = 4096;
const GRACE_MS = 10 * 60 * 1000;
const MAX_STREAMS_PER_GROUP = 40;

function createLocations() {
  /** gid -> {members: Map(member -> {blob, at, until}), created, active, streams: Set(res)} */
  const groups = new Map();

  function group(gid, create) {
    let g = groups.get(gid);
    if (!g && create) { g = { members: new Map(), created: Date.now(), active: Date.now(), streams: new Set() }; groups.set(gid, g); }
    return g;
  }

  function snapshot(g) {
    return { members: g ? [...g.members].map(([member, v]) => ({ member, blob: v.blob, at: v.at, until: v.until })) : [],
      created: g ? g.created : 0, serverTime: Date.now() };
  }

  function push(g) {
    if (!g || !g.streams.size) return;
    const data = `event: members\ndata: ${JSON.stringify(snapshot(g))}\n\n`;
    for (const res of g.streams) { try { res.write(data); } catch (e) { g.streams.delete(res); } }
  }

  function sweep() {
    const now = Date.now();
    for (const [gid, g] of groups) {
      let changed = false;
      for (const [id, v] of g.members) if (v.until < now) { g.members.delete(id); changed = true; }
      if (changed) push(g);
      if (g.members.size === 0 && g.streams.size === 0 && now - g.active > GRACE_MS) groups.delete(gid);
    }
  }
  const timer = setInterval(sweep, 15000);
  timer.unref();
  const ping = setInterval(() => { for (const g of groups.values()) for (const res of g.streams) { try { res.write(': ping\n\n'); } catch (e) { g.streams.delete(res); } } }, 25000);
  ping.unref();

  function update(gid, member, blob, ttl) {
    if (!HEX32.test(gid) || !HEX16.test(member)) return { status: 400, body: { error: 'bad_id' } };
    if (typeof blob !== 'string' || blob.length > MAX_BLOB || !/^[A-Za-z0-9+/=]+$/.test(blob)) return { status: 400, body: { error: 'bad_blob' } };
    const t = Math.max(60, Math.min(86400, Number(ttl) || 900));
    const g = group(gid, true);
    if (!g.members.has(member) && g.members.size >= MAX_MEMBERS) return { status: 409, body: { error: 'group_full' } };
    const now = Date.now();
    g.members.set(member, { blob, at: now, until: now + t * 1000 });
    g.active = now;
    push(g);
    return { status: 200, body: { ok: true, members: g.members.size } };
  }

  function list(gid) {
    if (!HEX32.test(gid)) return { status: 400, body: { error: 'bad_id' } };
    sweep();
    return { status: 200, body: snapshot(groups.get(gid)) };
  }

  /** Server-Sent Events for one group. Returns false when refused (caller answers). */
  function stream(gid, req, res) {
    if (!HEX32.test(gid)) return { status: 400, body: { error: 'bad_id' } };
    const g = group(gid, true);
    if (g.streams.size >= MAX_STREAMS_PER_GROUP) return { status: 429, body: { error: 'too_many_listeners' } };
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', Connection: 'keep-alive', 'X-Accel-Buffering': 'no' });
    res.write(`retry: 3000\nevent: members\ndata: ${JSON.stringify(snapshot(g))}\n\n`);
    g.streams.add(res);
    g.active = Date.now();
    const done = () => { g.streams.delete(res); g.active = Date.now(); };
    req.on('close', done);
    res.on('error', done);
    return null;
  }

  function leave(gid, member) {
    const g = groups.get(gid);
    if (g) { g.members.delete(member); g.active = Date.now(); push(g); }
    return { status: 200, body: { ok: true } };
  }

  function stats() {
    let members = 0; let listeners = 0;
    for (const g of groups.values()) { members += g.members.size; listeners += g.streams.size; }
    return { groups: groups.size, members, listeners };
  }

  /** For the admin panel: sizes and ages only, never blobs. The group id is shortened. */
  function overview() {
    const now = Date.now();
    return [...groups].map(([gid, g]) => ({
      id: gid.slice(0, 6) + '…', members: g.members.size, listeners: g.streams.size, ageMin: Math.round((now - g.created) / 60000),
      lastUpdateSec: Math.round((now - g.active) / 1000),
      endsInMin: g.members.size ? Math.round((Math.max(...[...g.members.values()].map((v) => v.until)) - now) / 60000) : 0,
    })).sort((a, b) => a.lastUpdateSec - b.lastUpdateSec);
  }

  function close() {
    clearInterval(timer); clearInterval(ping);
    for (const g of groups.values()) for (const res of g.streams) { try { res.end(); } catch (e) { /* gone */ } }
  }

  return { update, list, stream, leave, stats, overview, close };
}

module.exports = { createLocations };
