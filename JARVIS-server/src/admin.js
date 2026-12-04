'use strict';
/**
 * Super-admin panel at /admin. One password (scrypt-hashed in data/admin.json; ADMIN_PASSWORD overrides it), a signed HttpOnly SameSite=Strict
 * session cookie, and a small single-page dashboard:
 *   Overview  – server health, relay rooms/clients, report counts per app, location groups, memory
 *   Reports   – every crash / error / issue from JARVIS Desktop, JARVIS Android and this server, folded by signature, filter + search,
 *               open the full stack / logs / device, mark resolved, delete
 *   Events    – server starts, restarts, crashes, admin logins
 * JSON API under /admin/api/* (same cookie; POST/DELETE also need the X-Jarvis-Admin header, which a cross-site form cannot send).
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const SESSION_HOURS = 12;

function createAdmin({ store, locations, devices, dataDir, trustProxy, version, getRelayStats, getConfig }) {
  const secretFile = path.join(dataDir, 'session.key');
  let secret;
  try { secret = fs.readFileSync(secretFile); } catch (e) { secret = crypto.randomBytes(32); fs.writeFileSync(secretFile, secret, { mode: 0o600 }); }
  const attempts = new Map();
  const t = setInterval(() => attempts.clear(), 10 * 60000);
  t.unref();

  const ipOf = (req) => (trustProxy && String(req.headers['x-forwarded-for'] || '').split(',')[0].trim()) || (req.socket && req.socket.remoteAddress) || '';
  const sign = (v) => crypto.createHmac('sha256', secret).update(v).digest('base64url');
  function makeCookie() {
    const exp = String(Date.now() + SESSION_HOURS * 3600000);
    return `jadm=${exp}.${sign(exp)}; HttpOnly; SameSite=Strict; Path=/admin; Max-Age=${SESSION_HOURS * 3600}`;
  }
  function authed(req) {
    const m = /(?:^|;\s*)jadm=(\d+)\.([A-Za-z0-9_-]+)/.exec(req.headers.cookie || '');
    if (!m) return false;
    const good = sign(m[1]);
    if (good.length !== m[2].length || !crypto.timingSafeEqual(Buffer.from(good), Buffer.from(m[2]))) return false;
    return Number(m[1]) > Date.now();
  }
  function send(res, status, body, headers = {}) {
    const isStr = typeof body === 'string';
    res.writeHead(status, {
      'Content-Type': isStr ? 'text/html; charset=utf-8' : 'application/json', 'Cache-Control': 'no-store',
      'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
      'Content-Security-Policy': "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
      ...headers,
    });
    res.end(isStr ? body : JSON.stringify(body));
  }
  function body(req) {
    return new Promise((resolve) => {
      let s = '';
      req.on('data', (c) => { s += c; if (s.length > 8192) req.destroy(); });
      req.on('end', () => resolve(s));
      req.on('error', () => resolve(''));
    });
  }

  async function handle(req, res, url) {
    const q = new URL(req.url, 'http://x').searchParams;
    if (url === '/admin/login' && req.method === 'POST') {
      const ip = ipOf(req);
      const n = (attempts.get(ip) || 0) + 1;
      attempts.set(ip, n);
      if (n > 10) { send(res, 429, page('Too many attempts. Wait ten minutes.', true)); return; }
      const raw = await body(req);
      const pw = new URLSearchParams(raw).get('password') || '';
      if (store.checkPassword(pw)) {
        attempts.delete(ip);
        store.event('admin', `Admin signed in from ${ip}`);
        send(res, 303, '', { Location: '/admin', 'Set-Cookie': makeCookie() });
      } else {
        store.event('admin', `Wrong admin password from ${ip}`);
        send(res, 401, page('Wrong password.', true));
      }
      return;
    }
    if (url === '/admin/logout') { send(res, 303, '', { Location: '/admin', 'Set-Cookie': 'jadm=; Path=/admin; Max-Age=0' }); return; }
    if (!authed(req)) {
      if (url.startsWith('/admin/api/')) send(res, 401, { error: 'login' });
      else send(res, 200, page('', true));
      return;
    }
    if (url === '/admin' || url === '/admin/') { send(res, 200, page('', false)); return; }

    // -------------------------------------------------------------------------------------------- JSON API
    if (req.method !== 'GET' && req.headers['x-jarvis-admin'] !== '1') { send(res, 403, { error: 'csrf' }); return; }
    const readJsonBody = async () => { try { return JSON.parse(await body(req) || '{}'); } catch (e) { return {}; } };
    if (url === '/admin/api/overview') {
      const mem = process.memoryUsage();
      const recent = store.listReports({ status: 'open', limit: 6 }).map(({ stack, logs, message, note, ...r }) => r);
      send(res, 200, {
        version, pid: process.pid, node: process.version, uptimeSec: Math.round(process.uptime()),
        restarts: Number(process.env.JARVIS_RESTARTS || 0), rssMb: Math.round(mem.rss / 1048576), heapMb: Math.round(mem.heapUsed / 1048576),
        load: require('os').loadavg()[0], relay: getRelayStats(), reports: store.counts(), daily: store.daily(14), recent,
        locations: locations.stats(), devices: devices ? devices.stats() : { total: 0, online: 0, byApp: {} }, config: getConfig ? getConfig() : {},
      });
      return;
    }
    if (url === '/admin/api/devices') { send(res, 200, { devices: devices ? devices.list() : [] }); return; }
    const dm = /^\/admin\/api\/devices\/([A-Za-z0-9_-]{6,40})$/.exec(url);
    if (dm && req.method === 'DELETE') { send(res, 200, { ok: devices ? devices.remove(dm[1]) : false }); return; }
    if (url === '/admin/api/locations') { send(res, 200, { stats: locations.stats(), groups: locations.overview ? locations.overview() : [] }); return; }
    if (url === '/admin/api/reports') {
      send(res, 200, { reports: store.listReports({ app: q.get('app') || '', kind: q.get('kind') || '', status: q.get('status') || '', q: q.get('q') || '',
        install: q.get('install') || '', limit: 500 }).map(({ stack, logs, ...r }) => ({ ...r, hasStack: !!stack, hasLogs: !!logs })) });
      return;
    }
    if (url === '/admin/api/reports/bulk' && req.method === 'POST') {
      const b = await readJsonBody();
      const ids = Array.isArray(b.ids) ? b.ids.filter((x) => /^[0-9a-f]{16}$/.test(x)).slice(0, 1000) : [];
      let n = 0;
      if (b.action === 'delete') n = store.deleteMany(ids);
      else if (b.action === 'resolve' || b.action === 'reopen') n = store.setStatusMany(ids, b.action === 'resolve' ? 'resolved' : 'open');
      store.event('admin', `Bulk ${b.action} on ${n} report(s)`);
      send(res, 200, { ok: true, n });
      return;
    }
    if (url === '/admin/api/export') {
      const all = store.allReports();
      if (q.get('format') === 'csv') {
        const cols = ['id', 'app', 'kind', 'status', 'count', 'title', 'version', 'device', 'os', 'firstAt', 'lastAt'];
        const cell = (v) => '"' + String(v ?? '').replace(/"/g, '""').replace(/\r?\n/g, ' ') + '"';
        const csv = [cols.join(',')].concat(all.map((r) => cols.map((c) => cell(c.endsWith('At') ? new Date(r[c]).toISOString() : r[c])).join(','))).join('\n');
        res.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="jarvis-reports.csv"', 'Cache-Control': 'no-store' });
        res.end(csv);
      } else {
        res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Disposition': 'attachment; filename="jarvis-reports.json"', 'Cache-Control': 'no-store' });
        res.end(JSON.stringify(all, null, 1));
      }
      return;
    }
    const m = /^\/admin\/api\/reports\/([0-9a-f]{16})$/.exec(url);
    if (m) {
      if (req.method === 'GET') { const r = store.getReport(m[1]); send(res, r ? 200 : 404, r || { error: 'not_found' }); return; }
      if (req.method === 'DELETE') { send(res, 200, { ok: store.deleteReport(m[1]) }); return; }
      if (req.method === 'POST') {
        const b = await readJsonBody();
        const r = store.setStatus(m[1], b.status);
        send(res, r ? 200 : 404, r || { error: 'not_found' });
        return;
      }
    }
    if (url === '/admin/api/events') {
      const type = q.get('type') || '';
      send(res, 200, { events: store.listEvents(500).filter((e) => !type || e.type === type) });
      return;
    }
    if (url === '/admin/api/password' && req.method === 'POST') {
      const b = await readJsonBody();
      if (!store.checkPassword(b.current)) { send(res, 403, { error: 'Current password is wrong.' }); return; }
      if (String(b.next || '').length < 10) { send(res, 400, { error: 'Use at least 10 characters.' }); return; }
      store.setPassword(b.next);
      try { fs.unlinkSync(path.join(dataDir, 'FIRST_ADMIN_PASSWORD.txt')); } catch (e) { /* not there */ }
      store.event('admin', 'Admin password changed');
      send(res, 200, { ok: true });
      return;
    }
    send(res, 404, { error: 'not_found' });
  }

  return { handle: (req, res, url) => { handle(req, res, url).catch((e) => { if (!res.headersSent) send(res, 500, { error: e.message }); }); }, close: () => clearInterval(t) };
}

function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }


const CSS = `
:root{--bg:#060a14;--bg2:#0a1020;--panel:#101727;--panel2:#16203a;--line:#1f2b45;--text:#eaf1ff;--mute:#8a97b4;--acc:#22d3ee;--acc2:#4c9bff;--bad:#ff6b7d;--warn:#ffc15e;--ok:#3be3a0;--vio:#8e8cff}
*{box-sizing:border-box}html,body{height:100%}body{margin:0;background:radial-gradient(1200px 600px at 20% -10%,#0f2a3a 0,transparent 60%),var(--bg);color:var(--text);font:14px/1.5 Inter,system-ui,-apple-system,Segoe UI,sans-serif}
a{color:var(--acc);text-decoration:none}.app{display:grid;grid-template-columns:230px 1fr;min-height:100vh}
aside{background:linear-gradient(180deg,#0b1222,#080d19);border-right:1px solid var(--line);padding:18px 12px;position:sticky;top:0;height:100vh;display:flex;flex-direction:column;gap:4px}
.brand{display:flex;align-items:center;gap:10px;padding:6px 10px 18px}.orb{width:30px;height:30px;border-radius:50%;background:radial-gradient(circle at 35% 35%,#7ff3ff,var(--acc) 40%,#0b3b52 75%);box-shadow:0 0 18px #22d3ee88}
.brand b{letter-spacing:.14em;font-size:13px}.brand small{display:block;color:var(--mute);font-size:11px;letter-spacing:.06em}
aside button{display:flex;align-items:center;gap:10px;background:none;border:0;color:var(--mute);padding:9px 12px;border-radius:10px;cursor:pointer;font:inherit;text-align:left}
aside button:hover{background:#111a2e;color:var(--text)}aside button.on{background:linear-gradient(90deg,#22d3ee22,#4c9bff11);color:var(--text);box-shadow:inset 2px 0 0 var(--acc)}
aside .badge{margin-left:auto;background:var(--bad);color:#200;border-radius:99px;font-size:11px;padding:0 7px;font-weight:700}aside .sp{flex:1}
main{padding:24px 28px;max-width:1400px;width:100%}h2{margin:0 0 4px;font-size:22px}.sub{color:var(--mute);margin-bottom:18px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px}.card{background:linear-gradient(180deg,#131c30,var(--panel));border:1px solid var(--line);border-radius:16px;padding:14px 16px}
.k{color:var(--mute);font-size:11.5px;text-transform:uppercase;letter-spacing:.08em}.v{font-size:28px;font-weight:650;margin-top:2px}.v small{font-size:13px;color:var(--mute);font-weight:400}
.two{display:grid;grid-template-columns:2fr 1fr;gap:12px;margin-top:12px}@media(max-width:980px){.two{grid-template-columns:1fr}.app{grid-template-columns:1fr}aside{position:static;height:auto;flex-direction:row;flex-wrap:wrap}}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}select,input,button.b{background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:10px;padding:8px 11px;font:inherit}
button.b{cursor:pointer}button.b:hover{border-color:var(--acc)}button.p{background:linear-gradient(90deg,var(--acc),var(--acc2));color:#03131c;border:0;font-weight:600}button.d{color:var(--bad)}
table{width:100%;border-collapse:separate;border-spacing:0}td,th{padding:10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{color:var(--mute);font-weight:500;font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;position:sticky;top:0;background:var(--panel)}
tr.r{cursor:pointer}tr.r:hover td{background:#141e33}.tbl{background:var(--panel);border:1px solid var(--line);border-radius:16px;overflow:auto;max-height:70vh}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:11.5px;border:1px solid var(--line);white-space:nowrap}.crash{color:var(--bad);border-color:#5a2a35}.error{color:var(--warn);border-color:#5a4520}
.issue{color:var(--acc);border-color:#1f4660}.restart,.log{color:var(--mute)}.resolved{color:var(--ok);border-color:#1e4f3a}.desktop{color:var(--acc2)}.android{color:var(--ok)}.server{color:var(--vio)}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#3a4560}.dot.on{background:var(--ok);box-shadow:0 0 8px var(--ok)}
pre{background:#070b14;border:1px solid var(--line);border-radius:12px;padding:12px;overflow:auto;max-height:420px;white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Consolas,monospace}
.muted{color:var(--mute)}.err{color:var(--bad)}.ok{color:var(--ok)}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.login{max-width:360px;margin:14vh auto;text-align:center;padding:28px}.login input{width:100%;margin:14px 0}.login button{width:100%}
.drawer{position:fixed;inset:0 0 0 auto;width:min(760px,96vw);background:var(--bg2);border-left:1px solid var(--line);transform:translateX(100%);transition:transform .22s ease;z-index:20;overflow:auto;padding:22px}
.drawer.on{transform:none}.scrim{position:fixed;inset:0;background:#0009;z-index:19;display:none}.scrim.on{display:block}
.chart svg{width:100%;height:170px}.legend{display:flex;gap:14px;font-size:12px;color:var(--mute)}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.list .it{display:flex;gap:10px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}.list .it:last-child{border:0}
.empty{padding:28px;text-align:center;color:var(--mute)}code{background:#0a1020;border:1px solid var(--line);padding:1px 6px;border-radius:6px}
`;

function page(message, login) {
  const head = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Server · Admin</title><style>${CSS}</style>`;
  if (login) {
    return head + `<form class="login card" method="post" action="/admin/login"><div class="orb" style="margin:0 auto 12px;width:46px;height:46px"></div><h2 style="letter-spacing:.14em">J.A.R.V.I.S.</h2><div class="muted">Server · super-admin</div>
${message ? `<p class="err">${esc(message)}</p>` : ''}<input type="password" name="password" placeholder="Admin password" autofocus required>
<button class="b p" type="submit">Sign in</button><p class="muted" style="font-size:12px">The first start prints a password in the server console and in data/FIRST_ADMIN_PASSWORD.txt, or set ADMIN_PASSWORD.</p></form>`;
  }
  return head + `<div class="app"><aside><div class="brand"><div class="orb"></div><div><b>J.A.R.V.I.S.</b><small>SERVER CONTROL</small></div></div>
<button data-t="overview" class="on">◉ Overview</button><button data-t="devices">▣ Devices</button><button data-t="reports">⚠ Reports <span class="badge" id="nb" hidden></span></button>
<button data-t="relay">⇄ Relay</button><button data-t="locations">⌖ Locations</button><button data-t="events">☰ Events</button><button data-t="settings">⚙ Settings</button>
<span class="sp"></span><div class="muted" style="padding:6px 12px;font-size:12px" id="clock"></div><a href="/admin/logout" style="padding:6px 12px">Sign out</a></aside>
<main id="main"></main></div><div class="scrim" id="scrim"></div><div class="drawer" id="drawer"></div>
<script>
const $=(s,e=document)=>e.querySelector(s),$$=(s,e=document)=>[...e.querySelectorAll(s)],main=$('#main');
const esc=(s)=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ago=(t)=>{if(!t)return'never';const s=(Date.now()-t)/1000;return s<60?Math.round(s)+'s ago':s<3600?Math.round(s/60)+'m ago':s<86400?Math.round(s/3600)+'h ago':Math.round(s/86400)+'d ago'};
const api=async(u,o={})=>{const r=await fetch(u,{...o,headers:{'Content-Type':'application/json','X-Jarvis-Admin':'1',...(o.headers||{})}});if(r.status===401)location.reload();return r.json()};
const card=(k,v,sub='')=>'<div class="card"><div class="k">'+k+'</div><div class="v">'+v+(sub?' <small>'+sub+'</small>':'')+'</div></div>';
const COLORS={desktop:'#4c9bff',android:'#3be3a0',server:'#8e8cff',unknown:'#8a97b4'};
let tab='overview',filt={app:'',kind:'',status:'open',q:'',install:''},sel=new Set();
$$('aside button[data-t]').forEach(b=>b.onclick=()=>go(b.dataset.t));
function go(t,extra){tab=t;$$('aside button[data-t]').forEach(x=>x.classList.toggle('on',x.dataset.t===t));if(extra)Object.assign(filt,extra);render()}
function render(){({overview,devices,reports,relay,locations,events,settings})[tab]()}
function closeDrawer(){$('#drawer').classList.remove('on');$('#scrim').classList.remove('on')}$('#scrim').onclick=closeDrawer;
function chart(days){const W=700,H=160,P=22,max=Math.max(1,...days.map(d=>d.total)),bw=(W-P*2)/days.length;let s='<svg viewBox="0 0 '+W+' '+(H+22)+'" preserveAspectRatio="none">';
 for(let i=0;i<=4;i++){const y=P+(H-P*2)*i/4;s+='<line x1="'+P+'" x2="'+(W-P)+'" y1="'+y+'" y2="'+y+'" stroke="#1f2b45"/>'}
 days.forEach((d,i)=>{let y=H-P;const x=P+i*bw+bw*.18,w=bw*.64;for(const[a,n]of Object.entries(d.byApp)){const h=(H-P*2)*n/max;y-=h;s+='<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3" fill="'+(COLORS[a]||COLORS.unknown)+'"><title>'+d.day+' '+a+': '+n+'</title></rect>'}
 if(i%2===0)s+='<text x="'+(x+w/2)+'" y="'+(H+12)+'" fill="#8a97b4" font-size="10" text-anchor="middle">'+d.day.slice(5)+'</text>'});return s+'</svg>'}
async function overview(){const o=await api('/admin/api/overview');const r=o.reports;$('#nb').hidden=!r.open;$('#nb').textContent=r.open;
 main.innerHTML='<h2>Overview</h2><div class="sub">Live status of this server and every JARVIS device that reports to it. Refreshes every 10 s.</div><div class="grid">'
 +card('Devices online',o.devices.online,'of '+o.devices.total)+card('Open issues',r.open,r.total+' total')+card('Reports · 24 h',r.last24h)
 +card('Relay',o.relay.clients+' <small>clients</small>',o.relay.rooms+' rooms')+card('Live locations',o.locations.members,o.locations.groups+' groups')
 +card('Uptime',Math.floor(o.uptimeSec/3600)+'h '+Math.round(o.uptimeSec%3600/60)+'m',o.restarts+' restarts')+card('Memory',o.rssMb+' MB','heap '+o.heapMb+' MB')+card('CPU load',o.load.toFixed(2))+'</div>'
 +'<div class="two"><div class="card chart"><div class="row"><b>Reports · last 14 days</b><span class="sp" style="flex:1"></span><div class="legend">'+Object.entries(COLORS).slice(0,3).map(([a,c])=>'<span><i style="background:'+c+'"></i>'+a+'</span>').join('')+'</div></div>'+chart(o.daily)+'</div>'
 +'<div class="card"><b>Latest open issues</b><div class="list">'+(o.recent.length?o.recent.map(x=>'<div class="it r" data-id="'+x.id+'" style="cursor:pointer"><span class="pill '+x.kind+'">'+x.kind+'</span><span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(x.title)+'</span><span class="muted">'+ago(x.lastAt)+'</span></div>').join(''):'<div class="empty">No open issues. ✓</div>')+'</div></div></div>'
 +'<div class="two"><div class="card"><b>By app</b><div class="grid" style="margin-top:8px">'+(Object.entries(r.byApp).map(([a,n])=>card('<span class="'+a+'">'+a+'</span>',n,'reports')).join('')||'<div class="empty">No reports yet. Apps send crashes here once they know this server (they find it on the same Wi-Fi by themselves).</div>')+'</div></div>'
 +'<div class="card"><b>Server</b><p class="muted">v'+esc(o.version)+' · node '+esc(o.node)+' · pid '+o.pid+'<br>Relay forwarded '+(o.relay.forwarded||0)+' frames, rejected '+(o.relay.rejected||0)+'<br>Relay token: '+(o.config.relayToken?'<span class="ok">required</span>':'<span class="muted">open</span>')+' · Report token: '+(o.config.reportToken?'<span class="ok">required</span>':'<span class="muted">open</span>')+' · LAN beacon: '+(o.config.lanBeacon?'<span class="ok">on</span>':'off')+'</p></div></div>';
 $$('.it.r').forEach(e=>e.onclick=()=>openReport(e.dataset.id))}
async function devices(){const d=await api('/admin/api/devices');
 main.innerHTML='<h2>Devices</h2><div class="sub">Every JARVIS install that checked in. Online = seen in the last 6 minutes.</div>'+(d.devices.length?'<div class="tbl"><table><tr><th>Device</th><th>App</th><th>Version</th><th>OS</th><th>Link</th><th>Health</th><th>Last seen</th><th></th></tr>'+d.devices.map(x=>'<tr><td><span class="dot '+(x.online?'on':'')+'"></span><b>'+esc(x.name||x.device||x.install)+'</b><div class="muted" style="font-size:12px">'+esc(x.device)+' · '+esc(x.ip)+'</div></td><td><span class="pill '+x.app+'">'+x.app+'</span></td><td>'+esc(x.version)+'</td><td class="muted">'+esc(x.os)+'</td><td>'+(x.link.paired?(x.link.connected?'<span class="ok">● '+esc(x.link.route||'linked')+'</span>':'<span class="warn" style="color:var(--warn)">● offline</span>')+(x.link.peer?'<div class="muted" style="font-size:12px">'+esc(x.link.peer)+'</div>':''):'<span class="muted">not paired</span>')+'</td><td>'+(x.safeMode?'<span class="pill error">safe mode '+x.safeMode+'</span> ':'')+(x.lastCrash?'<span class="pill crash">crash '+ago(x.lastCrash)+'</span>':'<span class="muted">ok</span>')+(x.pending?' <span class="muted">'+x.pending+' queued</span>':'')+'</td><td title="'+new Date(x.lastSeen).toLocaleString()+'">'+ago(x.lastSeen)+'</td><td class="row"><button class="b" data-rep="'+esc(x.install)+'">Reports</button><button class="b d" data-del="'+esc(x.install)+'">Forget</button></td></tr>').join('')+'</table></div>':'<div class="card empty">No device has checked in yet. Point JARVIS Desktop at this server (Settings › Link › Server) and the phone gets it from the PC.</div>');
 $$('[data-rep]').forEach(b=>b.onclick=()=>go('reports',{install:b.dataset.rep,status:''}));$$('[data-del]').forEach(b=>b.onclick=async()=>{if(confirm('Forget this device? It reappears when it checks in again.')){await api('/admin/api/devices/'+b.dataset.del,{method:'DELETE'});devices()}})}
async function reports(){sel.clear();
 main.innerHTML='<h2>Reports</h2><div class="sub">Crashes, errors and bug reports, folded by signature.</div><div class="bar"><select id="fa"><option value="">All apps</option><option>desktop</option><option>android</option><option>server</option></select>'
 +'<select id="fk"><option value="">All kinds</option><option>crash</option><option>error</option><option>issue</option><option>restart</option><option>log</option></select>'
 +'<select id="fs"><option value="open">Open</option><option value="resolved">Resolved</option><option value="">Any status</option></select>'
 +'<input id="fq" placeholder="Search title, stack, device" style="flex:1;min-width:200px">'+(filt.install?'<span class="pill">device '+esc(filt.install.slice(0,8))+' <a href="#" id="fx">×</a></span>':'')
 +'<button class="b" id="fr">Refresh</button><a class="b" style="padding:8px 11px;border:1px solid var(--line);border-radius:10px" href="/admin/api/export?format=csv">CSV</a><a class="b" style="padding:8px 11px;border:1px solid var(--line);border-radius:10px" href="/admin/api/export?format=json">JSON</a></div>'
 +'<div class="bar" id="bulk" hidden><b id="bn"></b><button class="b" data-a="resolve">Resolve</button><button class="b" data-a="reopen">Reopen</button><button class="b d" data-a="delete">Delete</button></div><div id="list"></div>';
 $('#fa').value=filt.app;$('#fk').value=filt.kind;$('#fs').value=filt.status;$('#fq').value=filt.q;if($('#fx'))$('#fx').onclick=(e)=>{e.preventDefault();filt.install='';reports()};
 const upd=()=>{$('#bulk').hidden=!sel.size;$('#bn').textContent=sel.size+' selected'};
 const load=async()=>{Object.assign(filt,{app:$('#fa').value,kind:$('#fk').value,status:$('#fs').value,q:$('#fq').value});const d=await api('/admin/api/reports?'+new URLSearchParams(filt));
  $('#list').innerHTML=d.reports.length?'<div class="tbl"><table><tr><th><input type="checkbox" id="all"></th><th>Kind</th><th>Title</th><th>App</th><th>Count</th><th>Devices</th><th>Last</th></tr>'+d.reports.map(r=>'<tr class="r" data-id="'+r.id+'"><td><input type="checkbox" class="ck" data-id="'+r.id+'"></td><td><span class="pill '+r.kind+'">'+r.kind+'</span>'+(r.status==='resolved'?' <span class="pill resolved">resolved</span>':'')+'</td><td>'+esc(r.title)+'<div class="muted" style="font-size:12px">'+esc(r.device)+'</div></td><td><span class="'+r.app+'">'+esc(r.app)+'</span> <span class="muted">'+esc(r.version)+'</span></td><td>'+r.count+'</td><td>'+((r.installs||[]).length||1)+'</td><td title="'+new Date(r.lastAt).toLocaleString()+'">'+ago(r.lastAt)+'</td></tr>').join('')+'</table></div>':'<div class="card empty">Nothing here.</div>';
  $$('tr.r').forEach(tr=>tr.onclick=(e)=>{if(e.target.type!=='checkbox')openReport(tr.dataset.id)});
  $$('.ck').forEach(c=>c.onchange=()=>{c.checked?sel.add(c.dataset.id):sel.delete(c.dataset.id);upd()});
  if($('#all'))$('#all').onchange=(e)=>{$$('.ck').forEach(c=>{c.checked=e.target.checked;c.checked?sel.add(c.dataset.id):sel.delete(c.dataset.id)});upd()}};
 $$('#bulk [data-a]').forEach(b=>b.onclick=async()=>{if(b.dataset.a==='delete'&&!confirm('Delete '+sel.size+' report(s)?'))return;await api('/admin/api/reports/bulk',{method:'POST',body:JSON.stringify({ids:[...sel],action:b.dataset.a})});sel.clear();upd();load()});
 ['fa','fk','fs'].forEach(i=>$('#'+i).onchange=load);$('#fq').oninput=()=>{clearTimeout(window._q);window._q=setTimeout(load,300)};$('#fr').onclick=load;load()}
async function openReport(id){const r=await api('/admin/api/reports/'+id);const d=$('#drawer');
 d.innerHTML='<div class="row"><span class="pill '+r.kind+'">'+r.kind+'</span><span class="pill '+r.status+'">'+r.status+'</span><span class="sp" style="flex:1"></span><button class="b" id="dc">Close</button></div><h2 style="margin:12px 0 4px">'+esc(r.title)+'</h2>'
 +'<p class="muted"><span class="'+r.app+'">'+esc(r.app)+'</span> '+esc(r.version)+' · '+esc(r.device)+' · '+esc(r.os)+'<br>seen '+r.count+'× on '+((r.installs||[]).length||1)+' device(s) · first '+new Date(r.firstAt).toLocaleString()+' · last '+new Date(r.lastAt).toLocaleString()+(r.ip?' · '+esc(r.ip):'')+'</p>'
 +'<div class="row" style="margin:10px 0"><button class="b p" id="rs">'+(r.status==='open'?'Mark resolved':'Reopen')+'</button><button class="b" id="cp">Copy for a bug ticket</button><button class="b d" id="rd">Delete</button></div>'
 +(r.message?'<h4>Message</h4><pre>'+esc(r.message)+'</pre>':'')+(r.note?'<h4>User note</h4><pre>'+esc(r.note)+'</pre>':'')+(r.stack?'<h4>Stack</h4><pre>'+esc(r.stack)+'</pre>':'')+(r.logs?'<h4>Recent log</h4><pre>'+esc(r.logs)+'</pre>':'');
 $('#dc').onclick=closeDrawer;$('#rs').onclick=async()=>{await api('/admin/api/reports/'+id,{method:'POST',body:JSON.stringify({status:r.status==='open'?'resolved':'open'})});closeDrawer();render()};
 $('#rd').onclick=async()=>{if(!confirm('Delete this report?'))return;await api('/admin/api/reports/'+id,{method:'DELETE'});closeDrawer();render()};
 $('#cp').onclick=()=>{navigator.clipboard&&navigator.clipboard.writeText('['+r.app+' '+r.version+'] '+r.title+'\\n'+r.device+' / '+r.os+'\\nSeen '+r.count+' times\\n\\n'+(r.message||'')+'\\n\\n'+(r.stack||''));$('#cp').textContent='Copied ✓'};
 d.classList.add('on');$('#scrim').classList.add('on')}
async function relay(){const o=await api('/admin/api/overview');const x=o.relay;
 main.innerHTML='<h2>Relay</h2><div class="sub">Forwards end-to-end encrypted Link frames between a paired PC and phone when they are not on the same Wi-Fi. It never sees keys, commands, audio or files.</div><div class="grid">'
 +card('Clients',x.clients)+card('Rooms',x.rooms,'paired pairs online')+card('Frames forwarded',x.forwarded||0)+card('Rejected',x.rejected||0)+card('Relay uptime',Math.round((x.uptimeSec||0)/60)+' min')+'</div>'
 +'<div class="card" style="margin-top:12px"><b>Connect the apps</b><p class="muted">Server URL for both apps: <code>'+esc(location.origin.replace(/^http/,'ws'))+'/ws</code>. Set it once on the PC (Settings › Link); the PC passes it to the phone over the encrypted link. On the same Wi-Fi both apps also find this server by themselves.</p></div>'}
async function locations(){const d=await api('/admin/api/locations');
 main.innerHTML='<h2>Live locations</h2><div class="sub">End-to-end encrypted groups. The server sees only random ids, member counts and times, never names or positions.</div><div class="grid">'+card('Groups',d.stats.groups)+card('Sharing now',d.stats.members)+card('Watching live',d.stats.listeners||0)+'</div>'
 +(d.groups.length?'<div class="tbl" style="margin-top:12px"><table><tr><th>Group</th><th>Sharing</th><th>Watching</th><th>Age</th><th>Last update</th><th>Ends in</th></tr>'+d.groups.map(g=>'<tr><td><code>'+esc(g.id)+'</code></td><td>'+g.members+'</td><td>'+g.listeners+'</td><td>'+g.ageMin+' min</td><td>'+g.lastUpdateSec+' s ago</td><td>'+(g.endsInMin>0?g.endsInMin+' min':'—')+'</td></tr>').join('')+'</table></div>':'<div class="card empty" style="margin-top:12px">No live location groups right now.</div>')}
async function events(){main.innerHTML='<h2>Events</h2><div class="sub">Server starts, restarts, crashes, sign-ins and admin actions.</div><div class="bar"><select id="et"><option value="">All</option><option>start</option><option>crash</option><option>admin</option></select></div><div id="el"></div>';
 const load=async()=>{const d=await api('/admin/api/events?type='+$('#et').value);$('#el').innerHTML='<div class="tbl"><table><tr><th>When</th><th>Type</th><th>What</th></tr>'+d.events.map(e=>'<tr><td title="'+new Date(e.at).toLocaleString()+'">'+ago(e.at)+'</td><td><span class="pill '+(e.type==='crash'?'crash':'')+'">'+esc(e.type)+'</span></td><td>'+esc(e.text)+'</td></tr>').join('')+'</table></div>'};$('#et').onchange=load;load()}
function settings(){main.innerHTML='<h2>Settings</h2><div class="sub">Account and how the apps connect.</div><div class="two"><div class="card"><b>Change admin password</b><input id="p1" type="password" placeholder="Current password" style="width:100%;margin:10px 0 8px"><input id="p2" type="password" placeholder="New password (10+ characters)" style="width:100%;margin-bottom:8px"><button class="b p" id="ps">Save</button> <span id="pm"></span></div>'
 +'<div class="card"><b>Endpoints</b><p class="muted">Link relay <code>'+esc(location.origin.replace(/^http/,'ws'))+'/ws</code><br>Crash &amp; bug reports <code>'+esc(location.origin)+'/api/report</code><br>Device check-in <code>'+esc(location.origin)+'/api/hello</code><br>Live location <code>'+esc(location.origin)+'/api/loc/…</code></p><p class="muted">Tokens are set with RELAY_TOKEN and REPORT_TOKEN in the environment. Behind a reverse proxy set TRUST_PROXY=1.</p></div></div>';
 $('#ps').onclick=async()=>{const r=await api('/admin/api/password',{method:'POST',body:JSON.stringify({current:$('#p1').value,next:$('#p2').value})});$('#pm').textContent=r.ok?'Saved.':r.error;$('#pm').className=r.ok?'ok':'err'}}
setInterval(()=>{$('#clock').textContent=new Date().toLocaleTimeString();if(tab==='overview'||tab==='devices'||tab==='relay'||tab==='locations')render()},10000);render();
</script>`;
}

module.exports = { createAdmin };
