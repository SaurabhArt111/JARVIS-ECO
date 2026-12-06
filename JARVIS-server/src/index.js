#!/usr/bin/env node
'use strict';
/**
 * JARVIS-Server entry point.
 *
 *   node src/index.js                              all interfaces, port 8787 (a hosted server / Docker)
 *   node src/index.js --interface lan              only this machine's LAN addresses (home PC: reachable from the phone on the same Wi-Fi)
 *   node src/index.js --interface "Wi-Fi"          only the Wi-Fi adapter
 *   node src/index.js --interface 192.168.1.20     one address
 *   node src/index.js --interface local            127.0.0.1 only (behind nginx / Caddy / Cloudflare Tunnel)
 *   node src/index.js --pick                       choose the adapter from a list
 *   node src/index.js --list-interfaces            show the adapters and exit
 *
 * Every flag has an environment twin (a .env file next to package.json is read too):
 *   --port / PORT (8787)              --interface / INTERFACE (all)        --host / HOST (alias of --interface for a raw address)
 *   --public-url / PUBLIC_URL         wss://jarvis.example.com/ws: what the apps should use (announced on the LAN, shown in the panel)
 *   --data / DATA_DIR (./data)        --beacon / LAN_BEACON=1 (announce on the Wi-Fi; off by default) TRUST_PROXY=1 (behind a reverse proxy)
 *   ADMIN_PASSWORD  RELAY_TOKEN  REPORT_TOKEN  METRICS_TOKEN  REPORT_MAX_BYTES (4 MB)  MAX_FRAME_BYTES (1 MB)
 * Run it under src/supervisor.js (npm start) to have it restarted after a crash or a hang.
 */
const fs = require('fs');
const path = require('path');
const os = require('os');
const readline = require('readline');
const net = require('./net');

function loadDotEnv(file) {
  try {
    for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
      const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/.exec(line);
      if (!m || line.trim().startsWith('#')) continue;
      const v = m[2].replace(/^(['"])(.*)\1$/, '$2');
      if (process.env[m[1]] === undefined) process.env[m[1]] = v;
    }
  } catch (e) { /* no .env */ }
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) continue;
    const [k, inline] = a.slice(2).split('=');
    const next = argv[i + 1];
    if (inline !== undefined) out[k] = inline;
    else if (next !== undefined && !next.startsWith('--')) { out[k] = next; i++; } else out[k] = true;
  }
  return out;
}

async function pickInterface() {
  const list = net.interfaces().filter((a) => a.family === 'IPv4');
  console.log('\nWhere should JARVIS Server listen?\n');
  const options = [{ v: 'all', t: 'All interfaces (0.0.0.0) - hosted servers, Docker' }, { v: 'lan', t: 'Every LAN address of this PC (home network)' },
    { v: 'local', t: 'This machine only (127.0.0.1) - behind a reverse proxy' }]
    .concat(list.filter((a) => !a.internal).map((a) => ({ v: a.address, t: `${a.name} - ${a.address} (${a.private ? 'LAN' : 'public'})` })));
  options.forEach((o, i) => console.log(`  ${String(i + 1).padStart(2)}. ${o.t}`));
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const ans = await new Promise((r) => rl.question('\nNumber [1]: ', r));
  rl.close();
  const o = options[(parseInt(ans, 10) || 1) - 1] || options[0];
  console.log(`Using: ${o.t}\nTip: next time start with --interface "${o.v}" (or INTERFACE=${o.v} in .env)\n`);
  return o.v;
}

async function main() {
  loadDotEnv(path.join(__dirname, '..', '.env'));                 // your own settings win
  loadDotEnv(path.join(__dirname, '..', '.env.development'));     // then the development defaults (INTERFACE=local, PORT=8787)
  const args = parseArgs(process.argv.slice(2));
  if (args.help || args.h) { console.log(fs.readFileSync(__filename, 'utf8').split('*/')[0].replace(/^[\s\S]*?\/\*\*/, '').replace(/^ \* ?/gm, '')); return; }
  if (args['list-interfaces']) { console.log(net.describe()); return; }

  let spec = args.interface || args.host || process.env.INTERFACE || process.env.HOST || '';
  if (args.lan === true && !spec) spec = 'all';                    // v2 "--lan" meant "announce on the LAN"; listening stays on all
  if (args.pick) spec = await pickInterface();
  if (!spec) spec = 'all';
  let binds;
  try { binds = net.resolveBinds(spec); } catch (e) { console.error(e.message); process.exit(2); }

  const port = Number(args.port || process.env.PORT || 8787);
  const dataDir = path.resolve(args.data || process.env.DATA_DIR || path.join(__dirname, '..', 'data'));
  // v3.0.1: the apps use ONE configured server URL (like an API), so the Wi-Fi announcement is off unless asked for
  const beaconOn = !!args.beacon || process.env.LAN_BEACON === '1';
  const { createServer } = require('./server');
  const app = createServer({
    dataDir,
    trustProxy: process.env.TRUST_PROXY === '1' || args['trust-proxy'] === true,
    adminPassword: process.env.ADMIN_PASSWORD || '',
    metricsToken: process.env.METRICS_TOKEN || '',
    reportMaxBytes: Number(process.env.REPORT_MAX_BYTES) || undefined,
    maxFrameBytes: Number(process.env.MAX_FRAME_BYTES) || undefined,
    env: { relayToken: process.env.RELAY_TOKEN, reportToken: process.env.REPORT_TOKEN, publicUrl: args['public-url'] || process.env.PUBLIC_URL },
  });
  const log = app.log;

  const fatal = (kind) => (err) => {
    const e = err instanceof Error ? err : new Error(String(err));
    log('error', `[${kind}]`, e);
    try {
      app.store.addReport({ app: 'server', kind: 'crash', title: `${kind}: ${e.message}`, message: e.message, stack: e.stack, version: app.version,
        device: os.hostname(), os: `${process.platform} node ${process.version}` });
      app.store.event('crash', `${kind}: ${e.message}`);
    } catch (x) { /* disk may be the problem */ }
    process.exit(1);
  };
  process.on('uncaughtException', fatal('uncaughtException'));
  process.on('unhandledRejection', fatal('unhandledRejection'));

  try {
    await app.listen(binds, port);
  } catch (e) {
    const hint = e.code === 'EADDRINUSE' ? `Port ${port} is already in use (another JARVIS Server?). Use --port <n>.`
      : e.code === 'EADDRNOTAVAIL' ? 'That address is not on this machine any more (Wi-Fi changed?). Use --list-interfaces.'
        : e.code === 'EACCES' ? `Not allowed to use port ${port}. Use a port above 1024.` : e.message;
    console.error('Could not start: ' + hint);
    process.exit(e.code === 'EADDRINUSE' ? 3 : 1);
  }
  app.store.event('start', `JARVIS Server v${app.version} started (pid ${process.pid}${process.env.JARVIS_RESTARTS && process.env.JARVIS_RESTARTS !== '0' ? `, restart #${process.env.JARVIS_RESTARTS}` : ''})`);
  if (beaconOn) app.startBeacon();

  const st = app.settings.get();
  log('info', `JARVIS Server v${app.version} on port ${app.port}: ${binds.map((b) => `${b.host} (${b.label})`).join(', ')}`);
  for (const u of net.reachableUrls(binds, app.port, false)) log('info', `  server URL for the apps: ${u.url.replace(/^ws/, 'http').replace(/\/ws$/, '')}   (${u.name})  ->  JARVIS_SERVER_URL in .env / Settings`);
  if (binds.some((b) => b.host === '127.0.0.1')) log('info', `  this PC: http://localhost:${app.port}`);
  if (st.publicUrl) log('info', `  public address: ${st.publicUrl}`);
  log('info', `  admin panel: http://${binds[0].host === '0.0.0.0' || binds[0].host === '::' ? 'localhost' : binds[0].host}:${app.port}/admin`);
  if (app.auth.createdPassword) {
    log('info', `  FIRST ADMIN SIGN-IN  user: admin   password: ${app.auth.createdPassword}   (shown once; change it under Settings)`);
    try { fs.writeFileSync(path.join(dataDir, 'FIRST_ADMIN_PASSWORD.txt'), `user: admin\npassword: ${app.auth.createdPassword}\nDelete this file after you sign in and change the password.\n`, { mode: 0o600 }); } catch (e) { /* ignore */ }
  }
  if (!st.relayToken) log('info', '  No relay token: anyone who can reach this port can relay (frames stay end-to-end encrypted). Set one in the panel for a public server.');
  if (beaconOn && binds.some((b) => b.host !== '127.0.0.1' && b.host !== '::1')) log('info', '  Announcing on UDP 47801: JARVIS apps on this Wi-Fi find the server by themselves.');
  if (process.send) process.send({ ready: true });
  if (process.send) setInterval(() => { try { process.send({ beat: Date.now() }); } catch (e) { /* parent gone */ } }, 5000).unref();

  let stopping = false;
  const stop = (sig) => {
    if (stopping) return;
    stopping = true;
    log('info', `${sig}: shutting down`);
    app.store.event('stop', `Stopped (${sig})`);
    setTimeout(() => process.exit(0), 4000).unref();
    app.close().then(() => process.exit(0));
  };
  process.on('SIGINT', () => stop('SIGINT'));
  process.on('SIGTERM', () => stop('SIGTERM'));
}

if (require.main === module) main();
module.exports = { parseArgs, loadDotEnv, main };
