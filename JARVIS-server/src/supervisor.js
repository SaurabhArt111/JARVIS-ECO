#!/usr/bin/env node
'use strict';
/**
 * Keeps JARVIS-Server running: starts src/index.js as a child (passing every flag on), restarts it when it exits with an error or stops
 * sending its heartbeat (event loop stuck), with back-off 1 s, 2 s, 4 s … 60 s that resets after 5 minutes of healthy running.
 * A clean exit (Ctrl+C, SIGTERM, code 0) and configuration errors (bad --interface = 2, port in use = 3) are not restarted.
 *
 *   npm start [-- --interface lan]       Docker, pm2 and systemd can do the same job (see README); running both is harmless.
 */
const { fork } = require('child_process');
const path = require('path');

const APP = path.join(__dirname, 'index.js');
const HEARTBEAT_MS = Number(process.env.SUPERVISOR_HEARTBEAT_MS || 30000);
const NO_RESTART = new Set([0, 2, 3]);
let restarts = 0;
let delay = 1000;
let child = null;
let stopping = false;
let lastBeat = Date.now();
let startedAt = 0;

const log = (...a) => console.log(new Date().toISOString(), '[supervisor]', ...a);

function start() {
  startedAt = Date.now();
  lastBeat = Date.now();
  child = fork(APP, process.argv.slice(2), { env: { ...process.env, JARVIS_RESTARTS: String(restarts), JARVIS_SUPERVISED: '1' }, stdio: 'inherit' });
  child.on('message', (m) => { if (m && (m.beat || m.ready)) lastBeat = Date.now(); });
  child.on('exit', (code, signal) => {
    child = null;
    if (stopping) { process.exit(0); return; }
    if (!signal && NO_RESTART.has(code)) { log(code === 0 ? 'server exited cleanly' : `server could not start (code ${code}); fix the setting and start again`); process.exit(code); return; }
    if (Date.now() - startedAt > 5 * 60000) delay = 1000;
    restarts += 1;
    log(`server stopped (code ${code}, signal ${signal || '-'}); restart #${restarts} in ${delay / 1000}s`);
    setTimeout(start, delay);
    delay = Math.min(delay * 2, 60000);
  });
}

setInterval(() => {
  if (child && Date.now() - lastBeat > HEARTBEAT_MS) {
    log(`no heartbeat for ${Math.round((Date.now() - lastBeat) / 1000)}s; restarting the stuck server`);
    lastBeat = Date.now();
    child.kill('SIGKILL');
  }
}, 5000);

function stop() {
  stopping = true;
  if (child) child.kill('SIGTERM'); else process.exit(0);
  setTimeout(() => process.exit(0), 6000).unref();
}
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
start();
