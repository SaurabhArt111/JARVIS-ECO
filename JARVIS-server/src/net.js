'use strict';
/**
 * Network interfaces: which address(es) the server listens on, and the Wi-Fi announcement (UDP 47801) that lets JARVIS apps on the same
 * network find it by themselves.
 *
 * The bind is chosen with --interface / INTERFACE (or --host / HOST for a raw address). Accepted values:
 *   all        every IPv4 address (0.0.0.0) - the default for a hosted server behind a firewall / reverse proxy
 *   all6       every IPv4 and IPv6 address (::)
 *   lan        every private (LAN) IPv4 address of this machine, but NOT the public ones - good for a home PC
 *   local      127.0.0.1 only (put nginx / Caddy / Cloudflare Tunnel in front of it)
 *   <name>     an adapter by name, e.g. "Wi-Fi", "Ethernet", "eth0", "wlan0" (case-insensitive, prefix match)
 *   <address>  an IPv4 / IPv6 address of this machine, e.g. 192.168.1.20
 * Several values can be combined with commas: "Wi-Fi,local".
 */
const os = require('os');
const dgram = require('dgram');
const { isPrivateIp } = require('./http');

const BEACON_PORT = 47801;

function interfaces() {
  const out = [];
  for (const [name, list] of Object.entries(os.networkInterfaces())) {
    for (const a of list || []) {
      out.push({ name, address: a.address, family: a.family === 4 ? 'IPv4' : a.family === 6 ? 'IPv6' : a.family, netmask: a.netmask,
        internal: a.internal, mac: a.mac, private: isPrivateIp(a.address) });
    }
  }
  return out;
}

/** IPv4, not loopback: the addresses another device on the network can reach. */
function lanAddresses() {
  return interfaces().filter((a) => a.family === 'IPv4' && !a.internal).map(({ name, address, netmask }) => ({ name, address, netmask }));
}

function broadcastFor(address, netmask) {
  const ip = address.split('.').map(Number);
  const mask = netmask.split('.').map(Number);
  return ip.map((b, i) => (b & mask[i]) | (~mask[i] & 255)).join('.');
}

/**
 * Turns an --interface / --host value into a list of {host, label}. Throws with a helpful message (listing the adapters) when a name
 * matches nothing.
 */
function resolveBinds(spec) {
  const parts = String(spec || 'all').split(',').map((s) => s.trim()).filter(Boolean);
  const all = interfaces();
  const binds = [];
  const add = (host, label) => { if (!binds.some((b) => b.host === host)) binds.push({ host, label }); };
  for (const p of parts) {
    const k = p.toLowerCase();
    if (k === 'all' || k === '0.0.0.0' || k === '*') { add('0.0.0.0', 'all IPv4 interfaces'); continue; }
    if (k === 'all6' || k === '::') { add('::', 'all interfaces (IPv4 + IPv6)'); continue; }
    if (k === 'local' || k === 'localhost' || k === 'loopback' || k === '127.0.0.1') { add('127.0.0.1', 'this machine only'); continue; }
    if (k === 'lan' || k === 'private') {
      const lan = all.filter((a) => a.family === 'IPv4' && !a.internal && a.private);
      if (!lan.length) throw new Error('No private (LAN) IPv4 address found on this machine.\n' + describe(all));
      for (const a of lan) add(a.address, `${a.name} (LAN)`);
      continue;
    }
    if (/^[0-9.]+$/.test(k) || k.includes(':')) {
      if (!all.some((a) => a.address.toLowerCase() === k)) throw new Error(`${p} is not an address of this machine.\n` + describe(all));
      const a = all.find((x) => x.address.toLowerCase() === k);
      add(a.address, a.name);
      continue;
    }
    const byName = all.filter((a) => a.name.toLowerCase() === k || a.name.toLowerCase().startsWith(k));
    const v4 = byName.filter((a) => a.family === 'IPv4');
    const pick = v4.length ? v4 : byName;
    if (!pick.length) throw new Error(`No network adapter called "${p}".\n` + describe(all));
    for (const a of pick) add(a.address, a.name);
  }
  if (!binds.length) add('0.0.0.0', 'all IPv4 interfaces');
  return binds;
}

function describe(all = interfaces()) {
  const rows = all.filter((a) => a.family === 'IPv4' || !a.internal)
    .map((a) => `  ${a.name.padEnd(28)} ${a.address.padEnd(40)} ${a.internal ? 'loopback' : a.private ? 'LAN' : 'public'}`);
  return 'Network adapters on this machine:\n' + rows.join('\n') +
    '\nUse --interface <name|address|lan|local|all>, e.g. --interface "Wi-Fi" or --interface lan.';
}

/** Addresses the apps can use, for the binds actually in use (0.0.0.0 expands to every LAN address). */
function reachableUrls(binds, port, secure) {
  const out = [];
  const proto = secure ? 'wss' : 'ws';
  for (const b of binds) {
    if (b.host === '0.0.0.0' || b.host === '::') {
      for (const a of lanAddresses()) out.push({ name: a.name, address: a.address, url: `${proto}://${a.address}:${port}/ws` });
    } else if (b.host !== '127.0.0.1' && b.host !== '::1') {
      out.push({ name: b.label, address: b.host, url: `${proto}://${b.host.includes(':') ? `[${b.host}]` : b.host}:${port}/ws` });
    }
  }
  return out.filter((x, i, arr) => arr.findIndex((y) => y.url === x.url) === i);
}

/**
 * Announces the server on UDP 47801 every 5 s on the LAN addresses it listens on, so JARVIS Desktop / Android on the same Wi-Fi fill the
 * server address in by themselves. `getUrls()` returns [{address, url}] (recomputed each tick: Wi-Fi changes, laptops move).
 * When a public URL is configured, that is what gets announced (the apps then use the same address at home and away).
 */
function startBeacon({ getUrls, publicUrl, name, log }) {
  const sock = dgram.createSocket({ type: 'udp4', reuseAddr: true });
  let timer = null;
  sock.on('error', (e) => log && log('warn', `LAN announcement stopped: ${e.message}`));
  sock.bind(() => {
    try { sock.setBroadcast(true); } catch (e) { /* not allowed in some containers */ }
    const tick = () => {
      const lan = lanAddresses();
      for (const u of getUrls()) {
        const a = lan.find((x) => x.address === u.address);
        if (!a) continue;
        const msg = Buffer.from(JSON.stringify({ jl: 1, t: 'relay', url: publicUrl() || u.url, lan: u.url, name, v: 3 }));
        for (const dst of new Set([broadcastFor(a.address, a.netmask), '255.255.255.255'])) sock.send(msg, BEACON_PORT, dst, () => {});
      }
    };
    tick();
    timer = setInterval(tick, 5000);
    timer.unref();
  });
  return { close: () => { if (timer) clearInterval(timer); try { sock.close(); } catch (e) { /* closed */ } } };
}

module.exports = { interfaces, lanAddresses, broadcastFor, resolveBinds, describe, reachableUrls, startBeacon, BEACON_PORT };
