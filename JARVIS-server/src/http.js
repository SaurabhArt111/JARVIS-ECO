'use strict';
/**
 * Small HTTP helpers shared by every route: body reading (with gzip / deflate and a hard size limit that still ANSWERS the client with
 * 413 instead of cutting the connection), JSON replies with security headers, the client IP (proxy-aware) and a fixed-window rate limiter.
 */
const zlib = require('zlib');
const crypto = require('crypto');

const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'X-Frame-Options': 'DENY',
  'Cache-Control': 'no-store',
};

class HttpError extends Error {
  constructor(status, code, message) { super(message || code); this.status = status; this.code = code; }
}

/**
 * Reads the request body. Decompresses gzip / deflate. Over `limit` bytes (after decompression) the rest is drained and an
 * HttpError(413) is thrown, so the caller can still send a proper answer (clients then split their batch).
 */
function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const enc = String(req.headers['content-encoding'] || '').toLowerCase().trim();
    let stream = req;
    if (enc === 'gzip' || enc === 'x-gzip') stream = req.pipe(zlib.createGunzip());
    else if (enc === 'deflate') stream = req.pipe(zlib.createInflate());
    else if (enc && enc !== 'identity') { req.resume(); reject(new HttpError(415, 'encoding', `Content-Encoding ${enc} is not supported`)); return; }
    const chunks = [];
    let size = 0;
    let over = false;
    stream.on('data', (c) => {
      if (over) return;
      size += c.length;
      if (size > limit) { over = true; chunks.length = 0; return; }
      chunks.push(c);
    });
    stream.on('end', () => {
      if (over) reject(new HttpError(413, 'too_large', `Body is larger than ${limit} bytes`));
      else resolve(Buffer.concat(chunks).toString('utf8'));
    });
    stream.on('error', (e) => reject(new HttpError(400, 'bad_body', e.message)));
    req.on('aborted', () => reject(new HttpError(400, 'aborted')));
  });
}

async function readJson(req, limit) {
  const raw = await readBody(req, limit);
  if (!raw.trim()) return {};
  try { return JSON.parse(raw); } catch (e) { throw new HttpError(400, 'bad_json', 'Body is not valid JSON'); }
}

function send(res, status, body, headers = {}) {
  if (res.headersSent) { try { res.end(); } catch (e) { /* gone */ } return; }
  const isBuf = Buffer.isBuffer(body);
  const isStr = typeof body === 'string';
  const type = isBuf || isStr ? 'text/plain; charset=utf-8' : 'application/json; charset=utf-8';
  res.writeHead(status, { 'Content-Type': type, ...SECURITY_HEADERS, ...headers });
  res.end(isBuf || isStr ? body : JSON.stringify(body));
}

function sendError(res, e) {
  const status = (e && e.status) || 500;
  send(res, status, { ok: false, error: (e && e.code) || 'server_error', message: status === 500 ? 'Internal error' : e.message });
}

function clientIp(req, trustProxy) {
  if (trustProxy) {
    const cf = String(req.headers['cf-connecting-ip'] || '').trim();
    if (cf) return cf;
    const xf = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
    if (xf) return xf;
    const xr = String(req.headers['x-real-ip'] || '').trim();
    if (xr) return xr;
  }
  let ip = (req.socket && req.socket.remoteAddress) || '';
  if (ip.startsWith('::ffff:')) ip = ip.slice(7);
  return ip;
}

/** Fixed-window limiter: allow(key) is false once `max` hits happened in the current window. `max` may be a function (runtime settings). */
function limiter(max, windowMs) {
  let hits = new Map();
  const t = setInterval(() => { hits = new Map(); }, windowMs);
  t.unref();
  return {
    allow(key) { const n = (hits.get(key) || 0) + 1; hits.set(key, n); return n <= (typeof max === 'function' ? max() : max); },
    close: () => clearInterval(t),
  };
}

function safeEqual(a, b) {
  const x = Buffer.from(String(a || ''));
  const y = Buffer.from(String(b || ''));
  return x.length === y.length && x.length > 0 && crypto.timingSafeEqual(x, y);
}

/** True for loopback, RFC 1918, CGNAT (100.64/10), link-local and IPv6 ULA / link-local addresses. */
function isPrivateIp(ip) {
  const s = String(ip || '').replace(/^::ffff:/, '');
  if (s === '::1' || s === 'localhost') return true;
  const m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(s);
  if (m) {
    const [a, b] = [Number(m[1]), Number(m[2])];
    return a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127) || (a === 169 && b === 254);
  }
  return /^f[cd]/i.test(s) || /^fe80/i.test(s);
}

module.exports = { HttpError, readBody, readJson, send, sendError, clientIp, limiter, safeEqual, isPrivateIp, SECURITY_HEADERS };
