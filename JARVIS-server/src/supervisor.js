#!/usr/bin/env node
'use strict';
/**
 * Keeps JARVIS-Server running: starts src/app.js as a child, restarts it when it exits with an error or stops sending its heartbeat
 * (event loop stuck), with back-off (1 s, 2 s, 4 s … 60 s) that resets after 5 minutes of healthy running. Each restart is passed on as
 * JARVIS_RESTARTS so it shows in the admin panel. A clean exit (code 0, e.g. Ctrl+C / SIGTERM) is not restarted.
 *
 *   npm start            (= node src/supervisor.js)     npm run lan   (adds --lan)
 * Docker, pm2 and systemd can do the same job; see README.md. Running both is harmless.
 */
const { fork } = require('child_process');
const path = require('path');

const APP = path.join(__dirname, 'app.js');
const HEARTBEAT_MS = Number(process.env.SUPERVISOR_HEARTBEAT_MS || 30000);
let restarts = 0;
let delay = 1000;
let child = null;
let stopping = false;
let lastBeat = Date.now();
let startedAt = 0;

function log(...a) { console.log(new Date().toISOString(), '[supervisor]', ...a); }

function start() {
  startedAt = Date.now();
  lastBeat = Date.now();
  child = fork(APP, process.argv.slice(2), { env: { ...process.env, JARVIS_RESTARTS: String(restarts), JARVIS_SUPERVISED: '1' }, stdio: 'inherit' });
  child.on('message', (m) => { if (m && (m.beat || m.ready)) lastBeat = Date.now(); });
  child.on('exit', (code, signal) => {
    child = null;
    if (stopping) { process.exit(0); return; }
    if (code === 0 && !signal) { log('server exited cleanly; not restarting'); process.exit(0); return; }
    if (Date.now() - startedAt > 5 * 60000) delay = 1000;
    restarts += 1;
    log(`server stopped (code ${code}, signal ${signal || '-'}); restart #${restarts} in ${delay / 1000}s`);
    setTimeout(start, delay);
    delay = Math.min(delay * 2, 60000);
  });
}

setInterval(() => {
  if (child && Date.now() - lastBeat > HEARTBEAT_MS) {
    log(`no heartbeat for ${Math.round((Date.now() - lastBeat) / 1000)}s; killing the stuck server`);
    lastBeat = Date.now();
    child.kill('SIGKILL');
  }
}, 5000);

function stop() {
  stopping = true;
  if (child) child.kill('SIGTERM'); else process.exit(0);
  setTimeout(() => process.exit(0), 5000).unref();
}
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
start();
