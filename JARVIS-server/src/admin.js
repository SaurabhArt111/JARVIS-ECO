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

function createAdmin({ store, locations, dataDir, trustProxy, version, getRelayStats }) {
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
    if (url === '/admin/api/overview') {
      const mem = process.memoryUsage();
      send(res, 200, {
        version, pid: process.pid, node: process.version, uptimeSec: Math.round(process.uptime()),
        restarts: Number(process.env.JARVIS_RESTARTS || 0), rssMb: Math.round(mem.rss / 1048576),
        relay: getRelayStats(), reports: store.counts(), locations: locations.stats(),
      });
      return;
    }
    if (url === '/admin/api/reports') {
      send(res, 200, { reports: store.listReports({ app: q.get('app') || '', kind: q.get('kind') || '', status: q.get('status') || '', q: q.get('q') || '' })
        .map(({ stack, logs, ...r }) => ({ ...r, hasStack: !!stack, hasLogs: !!logs })) });
      return;
    }
    const m = /^\/admin\/api\/reports\/([0-9a-f]{16})$/.exec(url);
    if (m) {
      if (req.method === 'GET') { const r = store.getReport(m[1]); send(res, r ? 200 : 404, r || { error: 'not_found' }); return; }
      if (req.method === 'DELETE') { send(res, 200, { ok: store.deleteReport(m[1]) }); return; }
      if (req.method === 'POST') {
        let b = {};
        try { b = JSON.parse(await body(req) || '{}'); } catch (e) { /* empty */ }
        const r = store.setStatus(m[1], b.status);
        send(res, r ? 200 : 404, r || { error: 'not_found' });
        return;
      }
    }
    if (url === '/admin/api/events') { send(res, 200, { events: store.listEvents(300) }); return; }
    if (url === '/admin/api/password' && req.method === 'POST') {
      let b = {};
      try { b = JSON.parse(await body(req) || '{}'); } catch (e) { /* empty */ }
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
:root{--bg:#0b0f17;--panel:#121826;--line:#222b3d;--text:#e6eaf2;--mute:#8b95a8;--acc:#4cc2ff;--bad:#ff6b6b;--warn:#ffb547;--ok:#3ddc97}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
a{color:var(--acc)}header{display:flex;align-items:center;gap:16px;padding:14px 22px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
header h1{font-size:16px;margin:0;letter-spacing:.08em}header nav{display:flex;gap:4px;margin-left:12px}header nav button{background:none;border:0;color:var(--mute);padding:7px 12px;border-radius:8px;cursor:pointer;font:inherit}
header nav button.on{background:var(--panel);color:var(--text)}header .sp{flex:1}main{padding:22px;max-width:1200px;margin:0 auto}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px}.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.card .k{color:var(--mute);font-size:12px;text-transform:uppercase;letter-spacing:.06em}.card .v{font-size:26px;font-weight:600;margin-top:4px}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}select,input,button.b{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:7px 10px;font:inherit}
button.b{cursor:pointer}button.b:hover{border-color:var(--acc)}table{width:100%;border-collapse:collapse}td,th{padding:9px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:12px;text-transform:uppercase}tr.r{cursor:pointer}tr.r:hover td{background:#161e2e}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line)}.crash{color:var(--bad);border-color:#5a2a2a}.error{color:var(--warn);border-color:#5a4520}
.issue{color:var(--acc);border-color:#1f4660}.restart,.log{color:var(--mute)}.resolved{color:var(--ok);border-color:#1e4f3a}
pre{background:#0a0d14;border:1px solid var(--line);border-radius:10px;padding:12px;overflow:auto;max-height:420px;white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Consolas,monospace}
.muted{color:var(--mute)}.login{max-width:340px;margin:12vh auto;text-align:center}.login input{width:100%;margin:14px 0}.login button{width:100%}
dialog{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:14px;max-width:900px;width:92vw;padding:20px}dialog::backdrop{background:#000a}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.err{color:var(--bad)}
`;

function page(message, login) {
  if (login) {
    return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Server · Admin</title><style>${CSS}</style>
<form class="login card" method="post" action="/admin/login"><h1 style="letter-spacing:.12em">J.A.R.V.I.S.</h1><div class="muted">Server admin</div>
${message ? `<p class="err">${esc(message)}</p>` : ''}<input type="password" name="password" placeholder="Admin password" autofocus required>
<button class="b" type="submit">Sign in</button><p class="muted" style="font-size:12px">First start prints a password in the server console and in data/FIRST_ADMIN_PASSWORD.txt, or set ADMIN_PASSWORD.</p></form>`;
  }
  return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Server · Admin</title><style>${CSS}</style>
<header><h1>J.A.R.V.I.S. SERVER</h1><nav><button data-t="overview" class="on">Overview</button><button data-t="reports">Reports</button><button data-t="events">Events</button><button data-t="settings">Settings</button></nav>
<span class="sp"></span><span class="muted" id="clock"></span><a href="/admin/logout">Sign out</a></header><main id="main"></main>
<dialog id="dlg"><div id="dlgBody"></div><div class="row" style="margin-top:14px"><span class="sp" style="flex:1"></span><button class="b" onclick="dlg.close()">Close</button></div></dialog>
<script>
const $=(s)=>document.querySelector(s), main=$('#main');
const esc=(s)=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ago=(t)=>{const s=(Date.now()-t)/1000;return s<60?Math.round(s)+'s ago':s<3600?Math.round(s/60)+'m ago':s<86400?Math.round(s/3600)+'h ago':Math.round(s/86400)+'d ago'};
const api=async(u,o={})=>{const r=await fetch(u,{...o,headers:{'Content-Type':'application/json','X-Jarvis-Admin':'1',...(o.headers||{})}});if(r.status===401)location.reload();return r.json()};
let tab='overview', filt={app:'',kind:'',status:'open',q:''};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.remove('on'));b.classList.add('on');tab=b.dataset.t;render()});
async function render(){({overview,reports,events,settings})[tab]()}
async function overview(){const o=await api('/admin/api/overview');const r=o.reports;
 const card=(k,v)=>'<div class="card"><div class="k">'+k+'</div><div class="v">'+v+'</div></div>';
 main.innerHTML='<div class="grid">'+card('Open issues',r.open)+card('Reports (24h)',r.last24h)+card('Relay clients',o.relay.clients)+card('Relay rooms',o.relay.rooms)
 +card('Location groups',o.locations.groups+' <span class="muted" style="font-size:14px">'+o.locations.members+' sharing</span>')+card('Uptime',Math.round(o.uptimeSec/60)+' min')+card('Restarts',o.restarts)+card('Memory',o.rssMb+' MB')+'</div>'
 +'<h3>Reports by app</h3><div class="grid">'+(Object.entries(r.byApp).map(([a,n])=>card(a,n)).join('')||'<p class="muted">No reports yet. JARVIS Desktop and Android send crashes here when a server URL is set.</p>')+'</div>'
 +'<h3>By kind</h3><div class="grid">'+Object.entries(r.byKind).map(([a,n])=>card(a,n)).join('')+'</div>'
 +'<p class="muted">v'+esc(o.version)+' · node '+esc(o.node)+' · pid '+o.pid+' · forwarded '+o.relay.forwarded+' frames · rejected '+o.relay.rejected+'</p>'}
async function reports(){
 main.innerHTML='<div class="bar"><select id="fa"><option value="">All apps</option><option>desktop</option><option>android</option><option>server</option></select>'
 +'<select id="fk"><option value="">All kinds</option><option>crash</option><option>error</option><option>issue</option><option>restart</option><option>log</option></select>'
 +'<select id="fs"><option value="open">Open</option><option value="resolved">Resolved</option><option value="">Any status</option></select>'
 +'<input id="fq" placeholder="Search title, stack, device" style="flex:1;min-width:200px"><button class="b" id="fr">Refresh</button></div><div id="list"></div>';
 $('#fa').value=filt.app;$('#fk').value=filt.kind;$('#fs').value=filt.status;$('#fq').value=filt.q;
 const go=async()=>{filt={app:$('#fa').value,kind:$('#fk').value,status:$('#fs').value,q:$('#fq').value};const d=await api('/admin/api/reports?'+new URLSearchParams(filt));
  $('#list').innerHTML=d.reports.length?'<table><tr><th>Kind</th><th>Title</th><th>App</th><th>Count</th><th>Last</th><th>Device</th></tr>'+d.reports.map(r=>'<tr class="r" data-id="'+r.id+'"><td><span class="pill '+r.kind+'">'+r.kind+'</span>'+(r.status==='resolved'?' <span class="pill resolved">resolved</span>':'')+'</td><td>'+esc(r.title)+'</td><td>'+esc(r.app)+' <span class="muted">'+esc(r.version)+'</span></td><td>'+r.count+'</td><td title="'+new Date(r.lastAt).toLocaleString()+'">'+ago(r.lastAt)+'</td><td class="muted">'+esc(r.device)+'</td></tr>').join('')+'</table>':'<p class="muted">Nothing here.</p>';
  document.querySelectorAll('tr.r').forEach(tr=>tr.onclick=()=>open(tr.dataset.id))};
 ['fa','fk','fs'].forEach(i=>$('#'+i).onchange=go);$('#fq').oninput=()=>{clearTimeout(window._q);window._q=setTimeout(go,300)};$('#fr').onclick=go;go()}
async function open(id){const r=await api('/admin/api/reports/'+id);
 $('#dlgBody').innerHTML='<div class="row"><span class="pill '+r.kind+'">'+r.kind+'</span><b style="font-size:16px">'+esc(r.title)+'</b></div>'
 +'<p class="muted">'+esc(r.app)+' '+esc(r.version)+' · '+esc(r.device)+' · '+esc(r.os)+' · seen '+r.count+'× · first '+new Date(r.firstAt).toLocaleString()+' · last '+new Date(r.lastAt).toLocaleString()+(r.ip?' · '+esc(r.ip):'')+'</p>'
 +(r.message?'<h4>Message</h4><pre>'+esc(r.message)+'</pre>':'')+(r.note?'<h4>User note</h4><pre>'+esc(r.note)+'</pre>':'')+(r.stack?'<h4>Stack</h4><pre>'+esc(r.stack)+'</pre>':'')+(r.logs?'<h4>Recent log</h4><pre>'+esc(r.logs)+'</pre>':'')
 +'<div class="row"><button class="b" id="rs">'+(r.status==='open'?'Mark resolved':'Reopen')+'</button><button class="b" id="rd" style="color:var(--bad)">Delete</button></div>';
 $('#rs').onclick=async()=>{await api('/admin/api/reports/'+id,{method:'POST',body:JSON.stringify({status:r.status==='open'?'resolved':'open'})});dlg.close();render()};
 $('#rd').onclick=async()=>{await api('/admin/api/reports/'+id,{method:'DELETE'});dlg.close();render()};dlg.showModal()}
async function events(){const d=await api('/admin/api/events');main.innerHTML='<table><tr><th>When</th><th>Type</th><th>What</th></tr>'+d.events.map(e=>'<tr><td title="'+new Date(e.at).toLocaleString()+'">'+ago(e.at)+'</td><td><span class="pill '+(e.type==='crash'?'crash':'')+'">'+esc(e.type)+'</span></td><td>'+esc(e.text)+'</td></tr>').join('')+'</table>'}
function settings(){main.innerHTML='<div class="card" style="max-width:420px"><h3 style="margin-top:0">Change admin password</h3><input id="p1" type="password" placeholder="Current password" style="width:100%;margin-bottom:8px"><input id="p2" type="password" placeholder="New password (10+ characters)" style="width:100%;margin-bottom:8px"><button class="b" id="ps">Save</button> <span id="pm"></span></div>'
 +'<div class="card" style="max-width:640px;margin-top:12px"><h3 style="margin-top:0">Connect the apps</h3><p class="muted">JARVIS Desktop: Settings › Link › Server URL. JARVIS Android: Settings › Link › Server. Use <code>'+esc(location.origin.replace(/^http/,'ws'))+'/ws</code>. Crash reports go to <code>'+esc(location.origin)+'/api/report</code> automatically once the server URL is set.</p></div>';
 $('#ps').onclick=async()=>{const r=await api('/admin/api/password',{method:'POST',body:JSON.stringify({current:$('#p1').value,next:$('#p2').value})});$('#pm').textContent=r.ok?'Saved.':r.error;$('#pm').className=r.ok?'':'err'}}
setInterval(()=>{$('#clock').textContent=new Date().toLocaleTimeString();if(tab==='overview')overview()},10000);render();
</script>`;
}

module.exports = { createAdmin };
