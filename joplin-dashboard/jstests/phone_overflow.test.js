// Browser test: at phone widths nothing in the header tiles or the Today section pills overflows or is clipped.
// Starts a stub Joplin and the dashboard on free local ports (never 5050 or 41184) and drives headless Chrome over
// the DevTools protocol. Skipped when Chrome is not installed.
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
const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const day = (n) => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d); };

// N tasks in every Today section and N all-day events today: two-digit counts in all four pills (digits are
// tabular, so 12 is as wide as 99).
const N = 12;
const ymd = (n) => day(n).replace(/-/g, '');
function stubJoplin(port) {
  const lines = [];
  for (let i = 0; i < N; i++) {
    lines.push(`- [ ] overdue ${i} (Owner: Jason, due: ${day(-2)}) <!-- tid:o${String(i).padStart(5, '0')} -->`);
    lines.push(`- [ ] due today ${i} (Owner: Jason, due: ${day(0)}) <!-- tid:t${String(i).padStart(5, '0')} -->`);
    lines.push(`- [ ] soon ${i} (Owner: Jason, due: ${day(2)}) <!-- tid:s${String(i).padStart(5, '0')} -->`);
  }
  lines.push('- [ ] nobody has this <!-- tid:a00004 -->');
  const body = lines.join('\n');
  const ics = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:stub'].concat(...Array.from({ length: N }, (_, i) => [
    'BEGIN:VEVENT', `UID:e${i}`, `SUMMARY:Meeting ${i}`, `DTSTART;VALUE=DATE:${ymd(0)}`, `DTEND;VALUE=DATE:${ymd(1)}`, 'END:VEVENT'])).concat('END:VCALENDAR').join('\r\n');
  const folders = [{ id: 'f1', title: 'Alpha', parent_id: '' }];
  const notes = [{ id: 'n1', title: 'Note', parent_id: 'f1', is_todo: 0, body }];
  const srv = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/cal.ics') { res.setHeader('content-type', 'text/calendar'); return res.end(ics); }
    res.setHeader('content-type', 'application/json');
    if (u === '/folders') return res.end(JSON.stringify({ items: folders, has_more: false }));
    if (u === '/notes') return res.end(JSON.stringify({ items: notes, has_more: false }));
    if (u.startsWith('/notes/')) return res.end(JSON.stringify(notes[0]));
    res.end('{}');
  });
  return new Promise((r) => srv.listen(port, '127.0.0.1', () => r(srv)));
}

const MEASURE = `(() => {
  const bad = [];
  const chk = (root) => {
    if (!root) { bad.push('missing row'); return; }
    const rr = root.getBoundingClientRect();
    for (const el of [root, ...root.querySelectorAll('*')]) {
      const r = el.getBoundingClientRect();
      if (!r.width) continue;
      if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).display !== 'inline') bad.push('clipped: ' + el.textContent.trim());
      if (r.left < rr.left - 1 || r.right > rr.right + 1) bad.push('outside row: ' + el.textContent.trim());
      if (r.right > innerWidth + 0.5) bad.push('off screen: ' + el.textContent.trim());
    }
  };
  chk(document.getElementById('hkpi'));
  chk(document.getElementById('tpick'));
  const w = (sel) => [...document.querySelectorAll(sel)].map((e) => Math.round(e.getBoundingClientRect().width));
  const counts = [...document.querySelectorAll('#tpick button b')].map((b) => b.textContent);
  return JSON.stringify({ bad, doc: document.documentElement.scrollWidth, vw: innerWidth, tiles: w('#hkpi .kpi'), pills: w('#tpick button'), counts, last: document.querySelector('#tpick button:last-child').innerText.replace(/\\s+/g, ' ').trim() });
})()`;

test('360px and 390px: header tiles and Today pills fit with two-digit counts, equal widths, no clipping', { skip: !CHROME && 'Chrome not installed', timeout: 90000 }, async () => {
  const [jport, dport, cport] = [await freePort(), await freePort(), await freePort()];
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-ov-'));
  const stub = await stubJoplin(jport);
  const app = spawn(PY, ['joplin_dashboard.py'], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, JOPLIN_TOKEN: 'x', JOPLIN_URL: `http://127.0.0.1:${jport}`, PORT: String(dport), BIND_HOST: '127.0.0.1', DASHBOARD_KEY: '', SETTINGS_FILE: path.join(tmp, 'settings.json'), GCAL_ICAL_URL: `http://127.0.0.1:${jport}/cal.ics` },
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
    await send('Page.enable');
    await send('Page.navigate', { url: `http://127.0.0.1:${dport}/#today` });
    for (const width of [360, 390]) {
      await send('Emulation.setDeviceMetricsOverride', { width, height: 780, deviceScaleFactor: 1, mobile: true });
      let m;
      for (let i = 0; i < 40; i++) { await sleep(250); m = JSON.parse(await ev(MEASURE)); if (m.tiles.length === 4 && m.pills.length === 4 && m.counts.every((c) => c.length === 2)) break; }
      assert.deepStrictEqual(m.counts, ['12', '12', '12', '12'], `${width}: two-digit counts in every pill (test setup)`);
      assert.match(m.last, width === 360 ? /^Next ?12$/ : /^Coming up ?12$/, `${width}: last pill reads ${m.last}`);
      assert.strictEqual(m.tiles.length, 4, `${width}: four tiles`);
      assert.strictEqual(m.pills.length, 4, `${width}: four section pills`);
      assert.deepStrictEqual(m.bad, [], `${width}: ${m.bad.join('; ')}`);
      assert.ok(m.doc <= m.vw, `${width}: page scrolls sideways (${m.doc} > ${m.vw})`);
      assert.ok(Math.max(...m.tiles) - Math.min(...m.tiles) <= 1, `${width}: tiles equal width ${m.tiles}`);
      assert.ok(Math.max(...m.pills) - Math.min(...m.pills) <= 1, `${width}: pills equal width ${m.pills}`);
    }
  } finally {
    if (ws) ws.close();
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill(); app.kill(); stub.close();
    await Promise.race([gone, sleep(3000)]);
    try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch (_) { /* Chrome may still hold its profile; the OS cleans tmp */ }
  }
});
