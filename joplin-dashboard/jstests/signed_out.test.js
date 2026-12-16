// Browser test: an expired Cloudflare Access login, and a server that does not answer. A small proxy plays Access:
// the page itself loads (as from cache) while /api/* is redirected to a login page on another origin (so fetch fails
// with a CORS error, like glithero.cloudflareaccess.com), answers 403 HTML, answers HTML, or never answers.
// Starts a stub Joplin, a fake sync loop (answers /shared/sync-now like headless-joplin/joplin-sync-run) and the
// dashboard on free local ports (never 5050 or 41184), and drives headless Chrome over the DevTools protocol.
// Skipped when Chrome is not installed. Takes about 20 s (the page polls the sync status every 15 s).
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const http = require('node:http');
const net = require('node:net');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');

const ROOT = path.join(__dirname, '..');
const CHROME = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']
  .find((c) => spawnSync('which', [c]).status === 0);
const PY = fs.existsSync(path.join(ROOT, '.venv', 'bin', 'python')) ? path.join(ROOT, '.venv', 'bin', 'python') : 'python3';

const freePort = () => new Promise((res) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function stubJoplin(port, notes) {
  const folders = [{ id: 'f1', title: 'Alpha', parent_id: '' }];
  const srv = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    res.setHeader('content-type', 'application/json');
    if (u === '/folders') return res.end(JSON.stringify({ items: folders, has_more: false }));
    if (u === '/notes') return res.end(JSON.stringify({ items: notes, has_more: false }));
    if (u.startsWith('/notes/')) return res.end(JSON.stringify(notes[0]));
    res.end('{}');
  });
  return new Promise((r) => srv.listen(port, '127.0.0.1', () => r(srv)));
}

function startProxy(target, loginPort) {
  const st = { mode: 'in', pageHits: 0, sockets: new Set(), pageRequests: [] };
  const srv = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    const api = u.startsWith('/api/');
    if (u === '/') { st.pageHits++; st.pageRequests.push(st.mode); }
    if (api && st.mode === 'out') { res.writeHead(302, { location: `http://127.0.0.1:${loginPort}/login?redirect_url=${encodeURIComponent(u)}` }); return res.end(); }
    if (api && st.mode === 'out403') { res.writeHead(403, { 'content-type': 'text/html' }); return res.end('<html>Access denied</html>'); }
    if (api && st.mode === 'html') { res.writeHead(200, { 'content-type': 'text/html' }); return res.end('<html>Sign in with Google</html>'); }
    if (api && st.mode === 'hang') return;   // never answers
    if (u === '/' && st.mode.startsWith('out') && st.pageHits > 1) { res.writeHead(302, { location: `http://127.0.0.1:${loginPort}/login` }); return res.end(); }
    const p = http.request({ host: '127.0.0.1', port: target, path: req.url, method: req.method, headers: req.headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
    p.on('error', () => res.end());
    req.pipe(p);
  });
  srv.on('connection', (s) => { st.sockets.add(s); s.on('close', () => st.sockets.delete(s)); });
  return new Promise((r) => srv.listen(0, '127.0.0.1', () => r({ srv, st, port: srv.address().port })));
}

test('signed out and unreachable: the status tile and Settings say so, tap signs in, Retry recovers', { skip: !CHROME && 'Chrome not installed', timeout: 120000 }, async () => {
  const [jport, dport, cport, lport] = [await freePort(), await freePort(), await freePort(), await freePort()];
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-out-'));
  const shared = path.join(tmp, 'shared');
  fs.mkdirSync(shared);
  fs.writeFileSync(path.join(shared, 'last-sync.json'), JSON.stringify({ started_at: new Date().toISOString(), finished_at: new Date().toISOString(), reason: 'timer', ok: true, fetched: 0, updated: 0 }));
  const notes = [{ id: 'n1', title: 'Note', parent_id: 'f1', is_todo: 0, body: '- [ ] first task (Owner: Jason) <!-- tid:a00001 -->' }];
  const stub = await stubJoplin(jport, notes);
  const login = http.createServer((req, res) => { res.setHeader('content-type', 'text/html'); res.end('<html><title>Access login</title>Sign in with Google</html>'); });
  await new Promise((r) => login.listen(lport, '127.0.0.1', r));
  const app = spawn(PY, ['joplin_dashboard.py'], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, JOPLIN_TOKEN: 'x', JOPLIN_URL: `http://127.0.0.1:${jport}`, PORT: String(dport), BIND_HOST: '127.0.0.1', DASHBOARD_KEY: '', SETTINGS_FILE: path.join(tmp, 'settings.json'), GCAL_ICAL_URL: '', SHARED_DIR: shared },
  });
  const proxy = await startProxy(dport, lport);
  const chrome = spawn(CHROME, ['--headless=new', '--no-sandbox', `--remote-debugging-port=${cport}`, `--user-data-dir=${path.join(tmp, 'prof')}`, 'about:blank'], { stdio: 'ignore' });
  let ws;
  try {
    for (let i = 0; i < 40; i++) { try { await fetch(`http://127.0.0.1:${dport}/`); break; } catch (_) { await sleep(250); } }
    let tabs;
    for (let i = 0; i < 40; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${cport}/json`)).json(); break; } catch (_) { await sleep(250); } }
    ws = new WebSocket(tabs.find((t) => t.type === 'page').webSocketDebuggerUrl);
    await new Promise((r) => (ws.onopen = r));
    let id = 0; const pend = new Map();
    ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) pend.get(d.id)(d); };
    const send = (method, params) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async (expr) => (await send('Runtime.evaluate', { expression: expr, returnByValue: true })).result.result.value;
    const until = async (expr, ms) => { for (let t = 0; t < ms; t += 200) { const v = await ev(expr); if (v) return v; await sleep(200); } return ev(expr); };
    const tile = `(() => { const t = document.getElementById('tJoplin'); return JSON.stringify({ label: t.querySelector('.l').textContent, glyph: t.querySelector('.g').textContent, cls: t.className, sync: document.getElementById('tSync').hidden, clipped: [...t.querySelectorAll('*')].some((e) => e.scrollWidth > e.clientWidth + 1) }); })()`;
    const T = async () => JSON.parse(await ev(tile));
    const base = `http://127.0.0.1:${proxy.port}/#today`;
    await send('Page.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 780, deviceScaleFactor: 1, mobile: true });

    // 1. The Access login has ended: the page comes up, every /api call is redirected to another origin.
    proxy.st.mode = 'out';
    await send('Page.navigate', { url: base });
    assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === 'Signed out, tap to sign in'`, 8000), 'signed out shown, not Checking: ' + await ev(tile));
    let t = await T();
    assert.match(t.cls, /\bbad\b/);
    assert.strictEqual(t.glyph, '✕');
    assert.strictEqual(t.sync, true, 'one wide tile');
    assert.strictEqual(t.clipped, false, 'label fits');
    assert.strictEqual(await ev(`document.getElementById('upd').hidden`), true);
    // Settings rows say it too, with a Sign in button.
    await ev(`document.getElementById('gear').click()`);
    assert.ok(await until(`document.getElementById('sJoplinV').textContent === 'Signed out'`, 3000));
    assert.deepStrictEqual(JSON.parse(await ev(`JSON.stringify(['sJoplinV', 'sAccessV', 'sCalV'].map((i) => document.getElementById(i).textContent))`)), ['Signed out', 'Signed out', 'Signed out']);
    assert.strictEqual(await ev(`document.getElementById('sLinkBtn').textContent`), 'Sign in');
    assert.strictEqual(await ev(`document.getElementById('sLinkRow').hidden`), false);
    await ev(`document.getElementById('gear').click()`);
    // Tap: a full navigation to this page, which Access sends to its login.
    await ev(`document.getElementById('tJoplin').click()`);
    assert.ok(await until(`location.origin === 'http://127.0.0.1:${lport}'`, 5000), 'navigated to the login: ' + await ev('location.href'));
    assert.ok(proxy.st.pageRequests.length >= 2, 'the page was requested again (not served from cache): ' + proxy.st.pageRequests);

    // 2. Signed in again; then HTML instead of JSON, then a 403 page: each reads signed out; a good answer recovers.
    proxy.st.mode = 'in';
    await send('Page.navigate', { url: base });
    assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === 'Joplin' && !document.getElementById('tSync').hidden`, 10000), 'normal again: ' + await ev(tile));
    for (const mode of ['html', 'out403', 'out']) {
      proxy.st.mode = mode;
      await ev(`document.getElementById('refresh').click()`);
      assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === 'Signed out, tap to sign in'`, 8000), `${mode}: ` + await ev(tile));
      proxy.st.mode = 'in';
      await ev(`document.getElementById('refresh').click()`);
      assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === 'Joplin'`, 8000), `${mode} recovers: ` + await ev(tile));
    }

    // 3. The server never answers: Checking for 10 s, then "Can't reach server" (amber) with the reason and Retry.
    proxy.st.mode = 'hang';
    await send('Page.navigate', { url: 'about:blank' });
    await send('Page.navigate', { url: base });
    await sleep(2000);
    assert.strictEqual(await ev(`document.querySelector('#tJoplin .l').textContent`), 'Checking…', 'Checking at first');
    assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === "Can't reach server"`, 12000), 'after 10 s: ' + await ev(tile));
    t = await T();
    assert.match(t.cls, /\bwarn\b/);
    assert.strictEqual(t.glyph, '!');
    await ev(`document.getElementById('gear').click()`);
    assert.ok(await until(`document.getElementById('sJoplinV').textContent === "Can't reach"`, 3000));
    assert.strictEqual(await ev(`document.getElementById('sLinkBtn').textContent`), 'Retry');
    assert.strictEqual(await ev(`document.getElementById('sJoplin').textContent`), 'No answer from the server yet.');
    await ev(`document.getElementById('gear').click()`);
    await ev(`document.getElementById('tJoplin').click()`);
    assert.ok(await until(`getComputedStyle(document.getElementById('spop')).display === 'block'`, 2000), 'popover');
    const pop = await ev(`document.getElementById('spop').innerText`);
    assert.match(pop, /Can't reach server/);
    assert.match(pop, /Reason: No answer from the server yet\./);
    proxy.st.mode = 'in';
    await sleep(400);   // past the ghost-tap guard
    await ev(`document.querySelector('#spop [data-retry]').click()`);
    assert.ok(await until(`document.querySelector('#tJoplin .l').textContent === 'Joplin'`, 10000), 'Retry recovers: ' + await ev(tile));
  } finally {
    if (ws) ws.close();
    proxy.st.sockets.forEach((s) => s.destroy());
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill(); app.kill(); stub.close(); proxy.srv.close(); login.close();
    await Promise.race([gone, sleep(3000)]);
    try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch (_) { /* Chrome may still hold its profile; the OS cleans tmp */ }
  }
});
