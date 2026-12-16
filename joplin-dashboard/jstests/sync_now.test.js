// Browser test: server sync status, the Sync now button and the re-read on a new sync time.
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

const status = (o) => JSON.stringify({ reason: 'timer', ok: true, fetched: 0, updated: 0, counts: {}, summary: '', error: null, ...o });

test('Sync now and new server syncs re-read the data; header shows the server sync time', { skip: !CHROME && 'Chrome not installed', timeout: 90000 }, async () => {
  const [jport, dport, cport] = [await freePort(), await freePort(), await freePort()];
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-sync-'));
  const shared = path.join(tmp, 'shared');
  fs.mkdirSync(shared);
  const ago = (s) => new Date(Date.now() - s * 1000).toISOString();
  fs.writeFileSync(path.join(shared, 'last-sync.json'), status({ started_at: ago(62), finished_at: ago(60) }));

  const notes = [{ id: 'n1', title: 'Note', parent_id: 'f1', is_todo: 0, body: '- [ ] first task (Owner: Jason) <!-- tid:a00001 -->' }];
  const stub = await stubJoplin(jport, notes);

  // Fake sync loop: take the trigger, "sync" (the note gains a task), write the status.
  let manualSyncs = 0;
  const loop = setInterval(() => {
    const trig = path.join(shared, 'sync-now');
    if (!fs.existsSync(trig)) return;
    fs.unlinkSync(trig);
    const started = new Date().toISOString();
    notes[0].body += '\n- [ ] added by sync now (Owner: Jason) <!-- tid:a00002 -->';
    manualSyncs++;
    setTimeout(() => fs.writeFileSync(path.join(shared, 'last-sync.json'), status({ reason: 'manual', started_at: started, finished_at: new Date().toISOString(), fetched: 1, updated: 1 })), 300);
  }, 200);

  const app = spawn(PY, ['joplin_dashboard.py'], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, JOPLIN_TOKEN: 'x', JOPLIN_URL: `http://127.0.0.1:${jport}`, PORT: String(dport), BIND_HOST: '127.0.0.1', DASHBOARD_KEY: '', SETTINGS_FILE: path.join(tmp, 'settings.json'), GCAL_ICAL_URL: '', SHARED_DIR: shared },
  });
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
    // The desktop line is one pill per part; the server part is the one that says Server or Syncing.
    const PILL = `[...document.querySelectorAll('#sline .sp')].find((e) => /Server|Syncing/.test(e.textContent))`;
    const SNAP = `JSON.stringify({ sync: (${PILL} || {}).textContent, hidden: !${PILL},
      state: ${PILL} && ${PILL}.className.replace('sp ', ''), btn: !document.getElementById('syncnow').hidden,
      note: document.getElementById('note').textContent, text: document.body.innerText })`;
    const snap = async () => JSON.parse(await ev(SNAP));

    await send('Page.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', { url: `http://127.0.0.1:${dport}/#tasks` });

    // 1. Status in the header, button shown (no DASHBOARD_KEY means logged in).
    assert.ok(await until(`/^Server synced \\d\\d:\\d\\d:\\d\\d · 1 min ago$/.test((${PILL} || {}).textContent || '') && document.body.innerText.includes('first task')`, 10000), JSON.stringify(await snap()));
    let s = await snap();
    assert.strictEqual(s.hidden, false);
    assert.strictEqual(s.state, 'ok');
    assert.strictEqual(s.btn, true, 'Sync now button visible');
    assert.ok(!s.text.includes('added by sync now'));
    // Version from /api/version (no version.json outside Docker: "dev") in the Settings footer and the title tooltip.
    assert.ok(await until(`document.getElementById('verfoot').textContent === 'dev' && document.getElementById('ttl').title === 'dev'`, 5000), 'version shown');

    // 2. Sync now: Syncing..., then the new task appears and the note says Server synced.
    await ev(`document.getElementById('syncnow').click()`);
    assert.ok(await until(`(${PILL} || {}).textContent === 'Syncing…'`, 3000), 'shows Syncing…');
    assert.ok(await until(`document.body.innerText.includes('added by sync now')`, 15000), 'data re-read after Sync now');
    s = await snap();
    assert.strictEqual(s.note, 'Server synced');
    assert.match(s.sync, /^Server synced \d\d:\d\d:\d\d · \d+ s ago$/);
    assert.strictEqual(manualSyncs, 1);
    const age = (t) => Number((t.match(/· (\d+) s ago$/) || [])[1]);
    const before = age(s.sync);
    assert.ok(await until(`(((${PILL} || {}).textContent || '').match(/· (\\d+) s ago$/) || [])[1] >= ${before + 5}`, 8000), 'age ticks every 5 s: ' + (await snap()).sync);

    // 3. A change-triggered sync (no click) that failed: the next 15 s poll re-reads and the header turns amber.
    notes[0].body += '\n- [ ] arrived by change (Owner: Jason) <!-- tid:a00003 -->';
    fs.writeFileSync(path.join(shared, 'last-sync.json'), status({ reason: 'change', ok: false, error: 'Error: test', started_at: new Date().toISOString(), finished_at: new Date(Date.now() + 1000).toISOString() }));
    assert.ok(await until(`document.body.innerText.includes('arrived by change')`, 20000), 'data re-read after a new sync time');
    s = await snap();
    assert.match(s.sync, /^Server sync failed \d\d:\d\d:\d\d ✕ · \d+ s ago$/);
    assert.strictEqual(s.state, 'bad');
    assert.match(s.sync, /✕/, 'a failed sync has a glyph, not only a color');
  } finally {
    clearInterval(loop);
    if (ws) ws.close();
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill(); app.kill(); stub.close();
    await Promise.race([gone, sleep(3000)]);
    try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch (_) { /* Chrome may still hold its profile; the OS cleans tmp */ }
  }
});
