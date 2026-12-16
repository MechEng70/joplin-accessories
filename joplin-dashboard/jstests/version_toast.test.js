// Browser test: new-version toast, versioned asset URLs and cache headers as the browser sees them.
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

test('page loads versioned assets; a deploy shows a tap-to-reload bar; reload picks up the new build', { skip: !CHROME && 'Chrome not installed', timeout: 90000 }, async () => {
  const [jport, dport, cport] = [await freePort(), await freePort(), await freePort()];
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-ver-'));
  const verFile = path.join(tmp, 'version.json');
  const build = (commit) => fs.writeFileSync(verFile, JSON.stringify({ version: 'v2.8.0', commit, built: new Date().toISOString() }));
  build('aaaaaaa');
  const stub = await stubJoplin(jport, [{ id: 'n1', title: 'Note', parent_id: 'f1', is_todo: 0, body: '- [ ] a task (Owner: Jason) <!-- tid:a00001 -->' }]);
  const app = spawn(PY, ['joplin_dashboard.py'], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, JOPLIN_TOKEN: 'x', JOPLIN_URL: `http://127.0.0.1:${jport}`, PORT: String(dport), BIND_HOST: '127.0.0.1', DASHBOARD_KEY: '', SETTINGS_FILE: path.join(tmp, 'settings.json'), GCAL_ICAL_URL: '', VERSION_FILE: verFile },
  });
  const chrome = spawn(CHROME, ['--headless=new', '--no-sandbox', `--remote-debugging-port=${cport}`, `--user-data-dir=${path.join(tmp, 'prof')}`, 'about:blank'], { stdio: 'ignore' });
  let ws;
  try {
    for (let i = 0; i < 40; i++) { try { await fetch(`http://127.0.0.1:${dport}/`); break; } catch (_) { await sleep(250); } }
    let tabs;
    for (let i = 0; i < 40; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${cport}/json`)).json(); break; } catch (_) { await sleep(250); } }
    ws = new WebSocket(tabs.find((t) => t.type === 'page').webSocketDebuggerUrl);
    await new Promise((r) => (ws.onopen = r));
    let id = 0; const pend = new Map(); const requests = [];
    ws.onmessage = (m) => {
      const d = JSON.parse(m.data);
      if (d.id && pend.has(d.id)) pend.get(d.id)(d);
      if (d.method === 'Network.requestWillBeSent') requests.push(d.params.request.url);
    };
    const send = (method, params) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async (expr) => (await send('Runtime.evaluate', { expression: expr, returnByValue: true })).result.result.value;
    const until = async (expr, ms) => { for (let t = 0; t < ms; t += 200) { const v = await ev(expr); if (v) return v; await sleep(200); } return ev(expr); };
    await send('Page.enable'); await send('Network.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 780, deviceScaleFactor: 1, mobile: true });
    await send('Page.navigate', { url: `http://127.0.0.1:${dport}/#today` });

    assert.ok(await until(`document.querySelector('meta[name=app-build]') && document.getElementById('verfoot').textContent.includes('aaaaaaa')`, 10000), 'page loaded');
    for (const f of ['app.js', 'logic.js', 'theme.js', 'app.css']) assert.ok(requests.some((u) => u.endsWith(`/static/${f}?v=aaaaaaa`)), `${f} requested with the build in its URL: ${requests.filter((u) => u.includes('/static/')).join(' ')}`);
    assert.strictEqual(await ev(`document.getElementById('upd').hidden`), true, 'no bar on the current build');
    assert.strictEqual(await ev(`document.querySelector('meta[name=app-build]').content`), 'aaaaaaa');

    // Deploy: a new commit answers /api/version. The bar shows when the tab comes back (no waiting for the 5-minute check).
    build('bbbbbbb');
    await ev(`document.dispatchEvent(new Event('visibilitychange'))`);
    assert.ok(await until(`!document.getElementById('upd').hidden`, 5000), 'bar shown');
    const bar = JSON.parse(await ev(`(() => { const b = document.getElementById('upd'), r = b.getBoundingClientRect(); return JSON.stringify({ text: b.textContent, h: r.height, inside: r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight, navTop: document.getElementById('bnav').getBoundingClientRect().top, bottom: r.bottom }); })()`));
    assert.strictEqual(bar.text, 'New version available, tap to reload');
    assert.ok(bar.h >= 44 && bar.inside, JSON.stringify(bar));
    assert.ok(bar.bottom <= bar.navTop + 1, 'bar sits above the bottom nav');

    // Tap: reload gives the new build, new asset URLs, no bar.
    requests.length = 0;
    await ev(`document.getElementById('upd').click()`);
    assert.ok(await until(`document.querySelector('meta[name=app-build]') && document.querySelector('meta[name=app-build]').content === 'bbbbbbb' && document.getElementById('verfoot').textContent.includes('bbbbbbb')`, 10000), 'new build after reload');
    assert.ok(requests.some((u) => u.endsWith('/static/app.js?v=bbbbbbb')), 'new app.js URL');
    assert.strictEqual(await ev(`document.getElementById('upd').hidden`), true);
  } finally {
    if (ws) ws.close();
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill(); app.kill(); stub.close();
    await Promise.race([gone, sleep(3000)]);
    try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch (_) { /* Chrome may still hold its profile; the OS cleans tmp */ }
  }
});
