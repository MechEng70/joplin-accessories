// Browser tests for the v2.3.3 phone round, driven with touch input only (CDP touch events with touch emulation,
// a mobile viewport and no mouse). A stub Joplin on a free port records every write; the dashboard runs on another
// free port (never 5050 or 41184). Skipped when Chrome is not installed.
//   - a single tap on ⋯ (and a finger bounce right after) never triggers a menu item or any write
//   - undo after a phone action reverts it, held (nothing written) and committed (the server puts the line back)
//   - a transient Joplin error does not turn the page read-only
//   - read-only shows the actions disabled with "Log in to edit"
//   - Settings and every sheet scroll inside themselves at 360x780 with overflowing content, page behind locked
//   - phone header: title not cut, sync status on one line, at 360px
//   - notebook sheet: a demoted root shows only as a sub-notebook; roots collapse, and stay open across a reload
//   - Tasks > Notebook: sub-notebook subgroups that fold and stay folded; sub-notebook chips drill down, no overflow
//   - sheet headers at 360px: buttons never shrink, overlap or clip; long titles wrap beside them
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
const KEY = 'touch-test-key';

const freePort = () => new Promise((res) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const day = (n) => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d); };

function stubJoplin(port, folders = [{ id: 'f1', title: 'Alpha', parent_id: '' }], extraNotes = []) {
  const lines = [
    `- [ ] overdue one (Owner: Jason, due: ${day(-2)}) <!-- tid:a00001 -->`,
    `- [ ] due today (Owner: Jason, due: ${day(0)}) <!-- tid:a00002 -->`,
  ];
  for (let i = 0; i < 12; i++) lines.push(`- [ ] coming ${i} (Owner: Jason, due: ${day(2 + (i % 4))}) <!-- tid:c${String(i).padStart(5, '0')} -->`);
  const st = { body: lines.join('\n') + '\n', puts: 0, fail: false };
  const note = () => ({ id: 'n1', title: 'Note', parent_id: 'f1', is_todo: 0, body: st.body });
  const srv = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    res.setHeader('content-type', 'application/json');
    if (st.fail && req.method === 'GET' && u !== '/ping') { res.statusCode = 500; return res.end('{"error":"stub down"}'); }
    if (req.method === 'PUT' && u === '/notes/n1') {
      let b = '';
      req.on('data', (c) => { b += c; });
      req.on('end', () => { st.body = JSON.parse(b).body; st.puts++; res.end('{}'); });
      return;
    }
    if (u === '/folders') return res.end(JSON.stringify({ items: folders, has_more: false }));
    if (u === '/notes') return res.end(JSON.stringify({ items: [note(), ...extraNotes.map((n) => ({ is_todo: 0, ...n }))], has_more: false }));
    if (u === '/notes/n1') return res.end(JSON.stringify(note()));
    res.end('{}');
  });
  return new Promise((r) => srv.listen(port, '127.0.0.1', () => r({ srv, st })));
}

// One headless Chrome, one page, driven over the DevTools protocol.
async function cdpPage(cport) {
  let tabs;
  for (let i = 0; i < 40; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${cport}/json`)).json(); break; } catch (_) { await sleep(250); } }
  const ws = new WebSocket(tabs.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pend = new Map(); const errors = [];
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.id && pend.has(d.id)) pend.get(d.id)(d);
    if (d.method === 'Runtime.exceptionThrown') errors.push(d.params.exceptionDetails.text + ' ' + ((d.params.exceptionDetails.exception || {}).description || ''));
    if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') errors.push(d.params.args.map((a) => a.value).join(' '));
  };
  const send = (method, params) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result.exceptionDetails) throw new Error('eval failed: ' + expr.slice(0, 80) + ' ' + JSON.stringify(r.result.exceptionDetails.exception));
    return r.result.result.value;
  };
  await send('Page.enable');
  await send('Runtime.enable');
  const page = {
    ws, send, ev, errors,
    async size(width, height) {
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2.625, mobile: true });
      await send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
      await send('Emulation.setEmulatedMedia', { features: [{ name: 'hover', value: 'none' }, { name: 'pointer', value: 'coarse' }] });
    },
    async go(url) { await send('Page.navigate', { url }); await sleep(300); },
    async tapXY(x, y, holdMs = 40) {
      await send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
      await sleep(holdMs);
      await send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    },
    // Scrolled into view first when it is off screen, the way a person would before tapping it.
    async center(sel) {
      return ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e || !e.getBoundingClientRect().width) return null;
        let r = e.getBoundingClientRect();
        const navTop = document.getElementById('bnav').getBoundingClientRect().top || innerHeight;
        if (r.top < 0 || r.bottom > navTop) { e.scrollIntoView({ block: 'center' }); r = e.getBoundingClientRect(); }
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
    },
    async tap(sel) {
      const c = await page.center(sel);
      if (!c) assert.fail('not visible: ' + sel + ' ' + await ev(`(() => { const e = document.querySelector(${JSON.stringify(sel.replace(/ \[data-act=\w+\]$/, ''))}); return e ? e.outerHTML.slice(0, 1500) : 'missing'; })()`));
      await page.tapXY(c.x, c.y);
      return c;
    },
    async until(expr, ms = 10000) {
      for (let t = 0; t < ms; t += 100) { if (await ev(expr)) return true; await sleep(100); }
      throw new Error('timed out waiting for ' + expr);
    },
    async swipeUp(x, y, dy) {   // a finger drag upward (synthesizeScrollGesture does not scroll in headless Chrome)
      await send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
      for (let i = 1; i <= 20; i++) { await send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y - (dy * i) / 20 }] }); await sleep(10); }
      await send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    },
  };
  return page;
}

async function withApp(fn, { key = KEY, title = 'fractional MedTech', folders, notebooks = {}, notes = [] } = {}) {
  const [jport, dport, cport] = [await freePort(), await freePort(), await freePort()];
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-touch-'));
  fs.writeFileSync(path.join(tmp, 'settings.json'), JSON.stringify({ notebooks, branding: { title, subtitle: '' } }));
  fs.mkdirSync(path.join(tmp, 'shared'));
  fs.writeFileSync(path.join(tmp, 'shared', 'last-sync.json'), JSON.stringify({ started_at: new Date(Date.now() - 4000).toISOString(), finished_at: new Date().toISOString(), reason: 'timer', ok: true, fetched: 0, updated: 0 }));
  fs.writeFileSync(path.join(tmp, 'shared', 'last-tasksync.json'), JSON.stringify({ finished_at: new Date(Date.now() - 60000).toISOString(), ok: true, reason: 'timer', notes_written: 3 }));
  const stub = await stubJoplin(jport, folders, notes);
  const app = spawn(PY, ['joplin_dashboard.py'], {
    cwd: ROOT, stdio: 'ignore',
    env: { ...process.env, JOPLIN_TOKEN: 'x', JOPLIN_URL: `http://127.0.0.1:${jport}`, PORT: String(dport), BIND_HOST: '127.0.0.1', DASHBOARD_KEY: key,
      SETTINGS_FILE: path.join(tmp, 'settings.json'), SHARED_DIR: path.join(tmp, 'shared'), GCAL_ICAL_URL: '', TASK_CACHE_SECONDS: '0' },
  });
  const chrome = spawn(CHROME, ['--headless=new', '--no-sandbox', `--remote-debugging-port=${cport}`, `--user-data-dir=${path.join(tmp, 'prof')}`, 'about:blank'], { stdio: 'ignore' });
  let page;
  try {
    for (let i = 0; i < 40; i++) { try { await fetch(`http://127.0.0.1:${dport}/api/status`); break; } catch (_) { await sleep(250); } }
    page = await cdpPage(cport);
    const base = `http://127.0.0.1:${dport}`;
    await fn({ page, base, stub: stub.st, settingsFile: path.join(tmp, 'settings.json') });
    assert.deepStrictEqual(page.errors, [], 'page errors');
  } finally {
    if (page) page.ws.close();
    const gone = new Promise((r) => chrome.once('exit', r));
    chrome.kill(); app.kill(); stub.srv.close();
    await Promise.race([gone, sleep(3000)]);
    try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }); } catch (_) { /* Chrome may still hold its profile */ }
  }
}

const loaded = '!!document.querySelector(".card[data-id=c00001]")';
const toast = 'getComputedStyle(document.getElementById("toast")).display !== "none"';
const cardDue = (id) => `(() => { const t = document.querySelector('.card[data-id=${id}] .meta'); return t ? t.textContent : null; })()`;
const OPTS = { skip: !CHROME && 'Chrome not installed', timeout: 120000 };

async function openComing(page) {
  await page.tap('#tpick [data-tsec=coming]');
  await page.until('document.querySelector("#comingList .card[data-id=c00009]").getBoundingClientRect().height > 0');
}
// Puts a card low on the screen, just above the bottom nav, where a thumb hits it.
async function cardLow(page, id) {
  await page.ev(`(() => { const c = document.querySelector('#comingList .card[data-id=${id}]'); scrollBy(0, c.getBoundingClientRect().bottom - (innerHeight - 80)); })()`);
  await sleep(200);
}

test('one tap on ⋯ (and a finger bounce) never triggers a menu item or a write', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    for (const [w, h] of [[412, 839], [360, 780], [412, 780]]) {
      await page.size(w, h);
      await page.go(`${base}/login?key=${KEY}`);
      await page.go(`${base}/#today`);
      await page.until(loaded);
      await openComing(page);
      for (const id of ['c00005', 'c00009']) {
        await cardLow(page, id);
        const before = await page.ev(cardDue(id));
        const at = await page.tap(`#comingList .card[data-id=${id}] [data-act=dots]`);
        await sleep(60);
        await page.tapXY(at.x, at.y);           // second contact 100 ms later, same spot
        await sleep(400);
        assert.strictEqual(await page.ev(toast), false, `${w}x${h} ${id}: a change was queued`);
        assert.strictEqual(await page.ev(cardDue(id)), before, `${w}x${h} ${id}: card changed`);
        // The menu is open and no item is under the finger.
        const m = await page.ev(`(() => { const m = document.getElementById('menu'); const r = m.getBoundingClientRect(); return { shown: m.style.display === 'block', top: r.top, bottom: r.bottom }; })()`);
        assert.ok(m.shown, `${w}x${h} ${id}: menu open`);
        assert.ok(at.y < m.top - 12 || at.y > m.bottom + 12, `${w}x${h} ${id}: menu (${m.top}-${m.bottom}) over the finger at ${at.y}`);
        await sleep(350);
        await page.tapXY(5, 200);   // close it (outside)
        await sleep(200);
      }
    }
    assert.strictEqual(stub.puts, 0, 'nothing written');
  });
});

test('undo after a phone action reverts it: held (no write) and committed (line put back)', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    await page.size(412, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openComing(page);
    const original = stub.body;
    const id = 'c00002';
    const before = await page.ev(cardDue(id));
    // Held: +1 then Undo within the window.
    await page.tap(`#comingList .card[data-id=${id}] .cacts [data-act=d1]`);
    await page.until(toast);
    assert.notStrictEqual(await page.ev(cardDue(id)), before, '+1 shows at once');
    const u = await page.center('#undo');
    const under = await page.ev(`document.elementFromPoint(${u.x}, ${u.y}).closest('#toast') !== null`);
    assert.ok(under, 'the Undo button is not covered (bottom nav)');
    await page.tap('#undo');
    await sleep(300);
    assert.strictEqual(await page.ev(cardDue(id)), before, 'held change undone on screen');
    await sleep(4500);
    assert.strictEqual(stub.puts, 0, 'held change never written');
    // Committed: +1, let it save, then Undo.
    await page.tap(`#comingList .card[data-id=${id}] .cacts [data-act=d1]`);
    await page.until(toast);
    for (let i = 0; i < 80 && stub.puts < 1; i++) await sleep(100);
    assert.strictEqual(stub.puts, 1, 'written after the 4 s window');
    assert.notStrictEqual(stub.body, original);
    assert.ok(await page.ev(toast), 'Undo still offered after the write');
    await page.tap('#undo');
    for (let i = 0; i < 50 && stub.puts < 2; i++) await sleep(100);
    assert.strictEqual(stub.puts, 2, 'revert written');
    assert.strictEqual(stub.body, original, 'note is back to the original line');
    await page.until(`${cardDue(id)} === ${JSON.stringify(before)}`);
    // Done via the circle, committed, then undone.
    await page.tap(`#comingList .card[data-id=${id}] [data-act=done]`);
    for (let i = 0; i < 80 && stub.puts < 3; i++) await sleep(100);
    assert.match(stub.body, /- \[x\] coming 2/);
    await page.tap('#undo');
    for (let i = 0; i < 50 && stub.puts < 4; i++) await sleep(100);
    assert.strictEqual(stub.body, original, 'done undone');
  });
});

test('a failed undo shows an error, never silence', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    await page.size(412, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openComing(page);
    await page.tap('#comingList .card[data-id=c00003] .cacts [data-act=d1]');
    for (let i = 0; i < 80 && stub.puts < 1; i++) await sleep(100);
    stub.body = stub.body.replace('coming 3', 'coming 3 edited in Joplin');   // changed since: undo must refuse
    await page.tap('#undo');
    await page.until('getComputedStyle(document.getElementById("note")).display !== "none" && /Undo failed/.test(document.getElementById("note").textContent)');
    const n = await page.ev(`(() => { const e = document.getElementById('note'); const r = e.getBoundingClientRect(); const nav = document.getElementById('bnav').getBoundingClientRect(); return { err: e.classList.contains('err'), role: e.getAttribute('role'), above: r.bottom <= nav.top }; })()`);
    assert.deepStrictEqual(n, { err: true, role: 'alert', above: true });
    assert.strictEqual(stub.puts, 1, 'nothing overwritten');
  });
});

test('a transient Joplin error never turns the page read-only', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    stub.fail = true;
    await page.tap('#refresh');
    await page.until('!document.getElementById("banner").hidden');
    await page.tap('#gear');
    await sleep(200);
    const s = await page.ev(`({ ro: document.body.classList.contains('ro'), access: document.getElementById('sAccessV').textContent, joplin: document.getElementById('sJoplinV').textContent, d1: document.querySelector('.card .cacts [data-act=d1]').disabled, sync: document.getElementById('syncnow').hidden })`);
    assert.deepStrictEqual(s, { ro: false, access: 'Logged in', joplin: 'Refresh failed', d1: false, sync: false });
    // A fresh page whose first load fails: still logged in.
    await page.go(`${base}/#today`);
    await sleep(1500);
    const f = await page.ev(`({ ro: document.body.classList.contains('ro'), access: document.getElementById('sAccessV').textContent })`);
    assert.deepStrictEqual(f, { ro: false, access: 'Logged in' });
    stub.fail = false;
  });
});

test('read-only: actions are visibly disabled with "Log in to edit"', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    await page.size(360, 780);
    await page.go(`${base}/#today`);   // no key link: read-only
    await page.until(loaded);
    await openComing(page);
    const r = await page.ev(`(() => { const c = document.querySelector('#comingList .card[data-id=c00004]');
      const q = (s) => c.querySelector(s);
      return { d1: q('.cacts [data-act=d1]').disabled, date: q('.cacts [data-act=date]').disabled, owner: q('.cacts [data-act=owner]').disabled, done: q('[data-act=done]').disabled,
        hint: q('.cacts .rohint') && q('.cacts .rohint').textContent, hintShown: !!(q('.cacts .rohint') && q('.cacts .rohint').getBoundingClientRect().width),
        dim: getComputedStyle(q('.cacts [data-act=d1]')).opacity, ro: document.body.classList.contains('ro') }; })()`);
    assert.deepStrictEqual(r, { d1: true, date: true, owner: true, done: true, hint: 'Log in to edit', hintShown: true, dim: '0.4', ro: true });
    // A swipe right (Done) does nothing but say so.
    const c = await page.center('#comingList .card[data-id=c00004] .meta');
    await page.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: c.x - 60, y: c.y }] });
    for (let i = 1; i <= 6; i++) { await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: c.x - 60 + i * 30, y: c.y }] }); await sleep(16); }
    await page.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await sleep(300);
    assert.strictEqual(await page.ev(toast), false);
    assert.match(await page.ev('document.getElementById("note").textContent'), /log in to edit/i);
    assert.strictEqual(stub.puts, 0);
  });
});

// Every sheet and Settings: scrolls inside itself, stays inside the visible viewport and above the bottom nav,
// the page behind does not move.
const SCROLL_CHECK = (sel) => `(() => {
  const el = document.querySelector(${JSON.stringify(sel)});
  const r = el.getBoundingClientRect(), vh = window.visualViewport ? visualViewport.height : innerHeight;
  const nav = document.getElementById('bnav').getBoundingClientRect();
  // What a finger touches just inside the panel's bottom edge: the panel, not the bottom nav.
  const edge = document.elementFromPoint(r.left + r.width / 2, Math.min(r.bottom, vh) - 6);
  const reachable = !!(edge && el.contains(edge));
  return { overflow: el.scrollHeight > el.clientHeight + 4, oy: getComputedStyle(el).overflowY, top: r.top, bottom: r.bottom, vh, navTop: nav.top, reachable,
    locked: document.documentElement.classList.contains('locked'), scrollTop: el.scrollTop, winY: scrollY };
})()`;
const FILL = (sel) => `(() => { const el = document.querySelector(${JSON.stringify(sel)}); const box = el.querySelector('.fill') || el.appendChild(Object.assign(document.createElement('div'), { className: 'fill' }));
  box.innerHTML = Array.from({ length: 40 }, (_, i) => '<p style="padding:8px 0">filler ' + i + '</p>').join('') + '<p id="lastline">last line</p>'; return true; })()`;

async function checkScroll(page, sel, label) {
  await page.ev(FILL(sel));
  await sleep(100);
  const a = await page.ev(SCROLL_CHECK(sel));
  assert.ok(a.overflow, `${label}: content overflows (test setup)`);
  assert.ok(['auto', 'scroll'].includes(a.oy), `${label}: overflow-y ${a.oy}`);
  assert.ok(a.top >= 0 && a.bottom <= a.vh + 1, `${label}: inside the visible viewport (${a.top}-${a.bottom} of ${a.vh})`);
  assert.ok(a.reachable, `${label}: its bottom edge is covered (bottom ${a.bottom}, nav top ${a.navTop})`);
  assert.ok(a.locked, `${label}: page behind is locked`);
  const lo = Math.min(a.bottom, a.vh) - 30, span = Math.min(300, lo - Math.max(a.top, 0) - 60);
  let b = a;
  for (let i = 0; i < 25; i++) {   // drag until it stops moving: the end
    await page.swipeUp(180, Math.round(lo), span);
    await sleep(250);
    const n = await page.ev(SCROLL_CHECK(sel));
    if (n.scrollTop <= b.scrollTop) { b = n; break; }
    b = n;
  }
  assert.ok(b.scrollTop > a.scrollTop + 100, `${label}: touch scroll moved it (${a.scrollTop} -> ${b.scrollTop})`);
  assert.strictEqual(b.winY, a.winY, `${label}: the page behind scrolled`);
  const last = await page.ev(`(() => { const r = document.getElementById('lastline').getBoundingClientRect(); const c = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect(); return r.bottom <= c.bottom + 1 && r.top >= c.top - 1; })()`);
  assert.ok(last, `${label}: the last line can be scrolled into view`);
  await page.ev(`document.querySelector(${JSON.stringify(sel)}).querySelector('.fill').remove()`);
}

test('360x780: Settings and every sheet scroll inside themselves, page behind locked', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await page.ev('scrollTo(0, 120)');
    await page.tap('#gear');
    await sleep(400);
    await checkScroll(page, '#set', 'Settings');
    // Appearance
    await page.ev('document.getElementById("set").scrollTop = 0');
    await sleep(100);
    await page.tap('#apEdit');
    await page.until('!document.getElementById("apsheet").hidden');
    await sleep(400);
    await checkScroll(page, '#apsheet .sheet', 'Appearance');
    await page.ev('document.getElementById("apdone").click()');
    await sleep(300);
    // Every other sheet, opened the way the page opens it where that is one tap, else by unhiding it.
    const sheets = [['#pplsheet', 'People: Merge and Hide'], ['#mgsheet', 'Merge'], ['#asheet', 'Reassign / Add a person'], ['#fsheet', 'Board filters'], ['#nbsheet', 'Dashboard: notebooks and colors'], ['#kvsheet', 'Joplin: 00 notes (Kanban)'], ['#csheet', 'Confirm'], ['#nsheet', 'Note'], ['#dsheet', 'Set date']];
    for (const [id, label] of sheets) {
      await page.ev(`document.querySelector('${id}').hidden = false`);
      await sleep(400);
      await checkScroll(page, `${id} .sheet`, label);
      await page.ev(`document.querySelector('${id}').hidden = true`);
      await sleep(200);
    }
    await page.ev('document.getElementById("set").style.display = "none"');
    await sleep(200);
    assert.strictEqual(await page.ev('document.documentElement.classList.contains("locked")'), false, 'unlocked when everything is closed');
  });
});

test('Reassign sheet opened from the card person icon scrolls at 360x780', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openComing(page);
    await page.tap('#comingList .card[data-id=c00001] .cacts [data-act=owner]');
    await page.until('!document.getElementById("asheet").hidden');
    await sleep(400);
    await checkScroll(page, '#asheet .sheet', 'Reassign');
  });
});

test('phone header at 360px and 412px: title, date, then Joplin and Sync tiles with the three icon buttons in one row', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    for (const [w, h] of [[360, 780], [412, 780]]) {
      await page.size(w, h);
      await page.go(`${base}/login?key=${KEY}`);
      await page.go(`${base}/#today`);
      await page.until(loaded);
      await page.until('!document.getElementById("tSync").hidden && document.querySelector("#tSync .l").textContent.startsWith("Sync ")');
      const r = await page.ev(`(() => {
        const box = (id) => { const r = document.getElementById(id).getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom), left: r.left, right: r.right, w: Math.round(r.width), h: Math.round(r.height) }; };
        const h = document.getElementById('ttl');
        const items = ['tJoplin', 'tSync', 'refresh', 'syncnow', 'gear'].map((id) => ({ id, ...box(id) }));
        const clipped = [...document.querySelectorAll('.stile, .stile *')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className + ':' + e.textContent);
        return { title: h.textContent, cut: h.scrollWidth > h.clientWidth + 1, items, ttl: box('ttl'), sub: box('sub'), kpi: box('hkpi'), kpiTile: Math.round(document.querySelector('.hkpi .kpi').getBoundingClientRect().height),
          joplin: document.getElementById('tJoplin').innerText.replace(/\\s+/g, ' ').trim(), sync: document.getElementById('tSync').innerText.replace(/\\s+/g, ' ').trim(),
          jcls: document.getElementById('tJoplin').className, scls: document.getElementById('tSync').className, clipped,
          sline: getComputedStyle(document.getElementById('sline')).display, doc: document.documentElement.scrollWidth, vw: innerWidth };
      })()`);
      assert.strictEqual(r.title, 'fractional MedTech');
      assert.strictEqual(r.cut, false, `${w}: title cut`);
      assert.strictEqual(r.sline, 'none', `${w}: desktop line hidden on a phone`);
      assert.strictEqual(r.items.length, 5);
      const visible = r.items.filter((i) => i.w > 0);
      assert.deepStrictEqual(visible.map((i) => i.id), ['tJoplin', 'tSync', 'refresh', 'syncnow', 'gear'], `${w}: all five items shown (Sync now needs write access)`);
      assert.ok(visible.every((i) => Math.abs(i.top + i.h / 2 - (visible[0].top + visible[0].h / 2)) <= 2), `${w}: one row ${JSON.stringify(visible)}`);
      assert.ok(visible.every((i) => i.left >= 0 && i.right <= r.vw + 0.5), `${w}: items inside the screen ${JSON.stringify(visible)}`);
      assert.ok(visible[0].right <= visible[1].left + 1 && visible[1].right <= visible[2].left + 1, `${w}: tiles first, then the icons`);
      assert.ok(r.ttl.bottom <= r.sub.top + 1 && r.sub.bottom <= visible[0].top + 1, `${w}: title, date, then the row`);
      assert.ok(r.kpi.top >= visible[0].bottom - 1, `${w}: count tiles below the row`);
      assert.ok(Math.abs(visible[0].h - r.kpiTile) <= 1 && Math.abs(visible[1].h - r.kpiTile) <= 1, `${w}: tiles as tall as the count tiles (${visible[0].h}/${r.kpiTile})`);
      assert.ok(Math.abs(visible[0].w - visible[1].w) <= 1, `${w}: tiles share the width`);
      assert.match(r.joplin, /^\u2713 Joplin$/);
      assert.match(r.sync, /^\u2713 Sync \d\d:\d\d$/);
      assert.ok(/\bok\b/.test(r.jcls) && /\bok\b/.test(r.scls), `${w}: both tiles green (${r.jcls}, ${r.scls})`);
      assert.deepStrictEqual(r.clipped, [], `${w}: tile text clipped`);
      assert.ok(r.doc <= r.vw, `${w}: page scrolls sideways`);
    }
  });
});

test('status tiles are tinted by state: each state paints its own tint from the theme tokens', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await page.until('!document.getElementById("tSync").hidden');
    const colors = await page.ev(`(() => {
      const t = document.getElementById('tJoplin'), out = {}, saved = t.className;
      const probe = document.createElement('i'); document.body.append(probe);
      for (const st of ['ok', 'warn', 'bad', 'wait']) {
        t.className = 'stile ' + st;
        const cs = getComputedStyle(t);
        probe.style.background = st === 'wait' ? 'var(--header-btn)' : 'var(--st-' + st + '-bg)';
        probe.style.color = st === 'wait' ? 'var(--header-ink)' : 'var(--st-' + st + '-ink)';
        out[st] = { bg: cs.backgroundColor, ink: cs.color, wantBg: getComputedStyle(probe).backgroundColor, wantInk: getComputedStyle(probe).color };
      }
      t.className = saved; probe.remove();
      return out;
    })()`);
    for (const st of ['ok', 'warn', 'bad', 'wait']) {
      assert.strictEqual(colors[st].bg, colors[st].wantBg, `${st} tint`);
      assert.strictEqual(colors[st].ink, colors[st].wantInk, `${st} text`);
    }
    assert.strictEqual(new Set(['ok', 'warn', 'bad', 'wait'].map((k) => colors[k].bg)).size, 4, 'four different tints');
  });
});

test('tapping a status tile opens the popover (host, last fetch, server sync, Lists); the ghost tap does not hit it; outside tap closes', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await page.until('!document.getElementById("tSync").hidden && document.querySelector("#tSync .l").textContent.startsWith("Sync ")');
    await page.tap('#tJoplin');
    await page.until('getComputedStyle(document.getElementById("spop")).display === "block"');
    const t = await page.ev(`document.getElementById('spop').innerText`);
    assert.match(t, /Joplin/);
    assert.match(t, /Host /);
    assert.match(t, /Last fetch \d\d:\d\d:\d\d/);
    assert.match(t, /Connected/);
    assert.match(t, /Server synced \d\d:\d\d:\d\d/);
    assert.match(t, /Reason: the 5-minute timer/);
    assert.match(t, /Lists updated \d\d:\d\d:\d\d \(Task Sync\)/);
    assert.match(t, /3 notes written/);
    const fit = await page.ev(`(() => { const r = document.getElementById('spop').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; })()`);
    assert.ok(fit, 'popover inside the screen');
    assert.strictEqual(await page.ev(`document.getElementById('tJoplin').getAttribute('aria-expanded')`), 'true');
    // The other tile re-points the same popover; the same tile again closes it.
    await page.tap('#tSync');
    await page.until('document.getElementById("tSync").getAttribute("aria-expanded") === "true"');
    assert.strictEqual(await page.ev(`document.getElementById('tJoplin').getAttribute('aria-expanded')`), 'false');
    await page.tap('#tSync');
    await page.until('getComputedStyle(document.getElementById("spop")).display === "none"');
    await page.tap('#tJoplin');
    await page.until('getComputedStyle(document.getElementById("spop")).display === "block"');
    await sleep(400);
    await page.tapXY(10, 600);
    await page.until('getComputedStyle(document.getElementById("spop")).display === "none"');
  });
});

test('desktop: the detailed line keeps its labels and glyphs and opens the same popover on click', OPTS, async () => {
  await withApp(async ({ page, base }) => {
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await page.until('/Lists/.test(document.getElementById("sline").innerText)');
    const r = await page.ev(`({ line: [...document.querySelectorAll('#sline .sp')].map((e) => e.textContent), tiles: getComputedStyle(document.getElementById('stat')).display, cls: [...document.querySelectorAll('#sline .sp')].map((e) => e.className) })`);
    assert.match(r.line.join(' | '), /^Joplin \u2713 \u00b7 fetched \d\d:\d\d \| Server synced \d\d:\d\d:\d\d \u00b7 \d+ s ago \| Lists \d\d:\d\d$/);
    assert.deepStrictEqual(r.cls, ['sp ok', 'sp ok', 'sp ok']);
    assert.strictEqual(r.tiles, 'none', 'tiles are phone only');
    await page.ev(`document.getElementById('sline').click()`);
    await page.until('getComputedStyle(document.getElementById("spop")).display === "block"');
    assert.match(await page.ev(`document.getElementById('spop').innerText`), /Lists updated \d\d:\d\d:\d\d \(Task Sync\)[\s\S]*3 notes written/);
    await page.ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))`);
    await page.until('getComputedStyle(document.getElementById("spop")).display === "none"');
  });
});

test('notebook sheet at 360x780: PapEasy only under 99 Past Engagements, collapse survives a reload', OPTS, async () => {
  const folders = [
    { id: 'f1', title: 'Alpha', parent_id: '' },
    { id: 'past', title: '99 Past Engagements', parent_id: '' },
    { id: 'pap', title: 'PapEasy', parent_id: 'past' },
    { id: 'papn', title: 'Notes', parent_id: 'pap' },
  ];
  // PapEasy was a root when settings.json first saw it.
  const notebooks = { pap: { enabled: false, color: '#7F77DD', label: 'PapEasy' } };
  await withApp(async ({ page, base, settingsFile }) => {
    const openSheet = async () => {
      await page.tap('#gear');
      await sleep(300);
      await page.tap('#nbedit');
      await page.until('!!document.querySelector("#nblist .nbrow[data-id=past]")');
      await sleep(400); // past the ghost-tap guard (Logic.TAP_GUARD_MS), like a person
    };
    const shown = (sel) => `(() => { const e = document.querySelector('${sel}'); return !!e && e.getBoundingClientRect().height > 0; })()`;
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openSheet();
    assert.strictEqual(await page.ev('document.getElementById("nbh").textContent'), 'Dashboard: notebooks and colors');
    assert.strictEqual(await page.ev('!!document.querySelector("#nblist .nbrow[data-id=pap]")'), false, 'no root row for PapEasy');
    assert.strictEqual(await page.ev('!!document.querySelector("#nbsubs-past .nbsub[data-id=pap]")'), true, 'PapEasy under 99 Past Engagements');
    assert.strictEqual(await page.ev('document.querySelectorAll("#nblist [data-id=pap]").length'), 1, 'PapEasy listed once');
    // Collapsed by default, with the count; the disclosure is a real button with a thumb-sized target.
    const disc = '#nblist .nbrow[data-id=past] button.disc';
    assert.strictEqual(await page.ev(`document.querySelector('${disc}').getAttribute('aria-expanded')`), 'false');
    assert.strictEqual(await page.ev(shown('#nbsubs-past')), false, 'collapsed by default');
    assert.strictEqual(await page.ev('document.querySelector(".nbrow[data-id=past] .nbcount").textContent'), '2 sub-notebooks, 1 off');
    const box = await page.ev(`(() => { const r = document.querySelector('${disc}').getBoundingClientRect(); return [r.width, r.height]; })()`);
    assert.ok(box[0] >= 44 && box[1] >= 44, `disclosure target ${box}`);
    assert.strictEqual(await page.ev('!!document.querySelector(".nbrow[data-id=f1] button.disc")'), false, 'no arrow without sub-notebooks');
    const sheet = await page.ev('(() => { const s = document.querySelector("#nbsheet .sheet"); return [s.scrollWidth, s.clientWidth]; })()');
    assert.ok(sheet[0] <= sheet[1], `sheet fits 360px: ${sheet}`);
    // Open, switch PapEasy on, save.
    await page.tap(disc);
    await sleep(200);
    assert.strictEqual(await page.ev(`document.querySelector('${disc}').getAttribute('aria-expanded')`), 'true');
    assert.strictEqual(await page.ev(shown('#nbsubs-past .nbsub[data-id=pap]')), true, 'open shows the sub-notebooks');
    await page.tap('#nbsubs-past .nbsub[data-id=pap] .tg');
    await sleep(200);
    await page.tap('#nbdone');
    await page.until('document.getElementById("nbsheet").hidden');
    // Reload: still open on this device.
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openSheet();
    assert.strictEqual(await page.ev(`document.querySelector('${disc}').getAttribute('aria-expanded')`), 'true', 'open after reload');
    assert.strictEqual(await page.ev(shown('#nbsubs-past .nbsub[data-id=pap]')), true);
    // Collapse, then the root switch still works and the hidden sub-notebook switches still save.
    await page.tap(disc);
    await sleep(200);
    assert.strictEqual(await page.ev('document.querySelector(".nbrow[data-id=past] .nbcount").textContent'), '2 sub-notebooks, 0 off');
    await page.tap('#nblist .nbrow[data-id=past] .tg');
    await sleep(200);
    await page.tap('#nbdone');
    await page.until('document.getElementById("nbsheet").hidden');
    await sleep(300);
    const saved = JSON.parse(fs.readFileSync(settingsFile, 'utf8'));
    assert.strictEqual(saved.notebooks.past.enabled, false, 'root switch saved while collapsed');
    assert.strictEqual(saved.subnotebooks.pap.enabled, true, 'sub-notebook switch kept');
    assert.strictEqual(saved.subnotebooks.pap.former_color, '#7F77DD');
    assert.ok(!('pap' in saved.notebooks), 'no root entry for PapEasy');
    assert.ok(!('_live' in saved), 'live list not saved');
    await page.go(`${base}/#today`);
    await page.until(loaded);
    await openSheet();
    assert.strictEqual(await page.ev(`document.querySelector('${disc}').getAttribute('aria-expanded')`), 'false', 'closed after reload');
  }, { folders, notebooks });
});

test('Tasks > Notebook at 360x780: Teaching shows MSM and UGA subgroups, folds survive a reload, chips drill down', OPTS, async () => {
  const folders = [
    { id: 'f1', title: 'Alpha', parent_id: '' },
    { id: 'teach', title: 'Teaching', parent_id: '' },
    { id: 'msm', title: 'MSM - MSBT', parent_id: 'teach' },
    { id: 'msbt', title: 'MSBT', parent_id: 'msm' },
    { id: 'uga', title: 'UGA', parent_id: 'teach' },
  ];
  const notes = [
    { id: 'tn0', title: 'Teaching root', parent_id: 'teach', body: '- [ ] teach root task (Owner: Jason) <!-- tid:t00001 -->\n' },
    { id: 'tn1', title: 'MSBT', parent_id: 'msbt', body: '- [ ] msbt one (Owner: Jason) <!-- tid:t00002 -->\n- [ ] msbt two (Owner: Jason) <!-- tid:t00003 -->\n' },
    { id: 'tn2', title: 'UGA', parent_id: 'uga', body: '- [ ] uga one (Owner: Jason) <!-- tid:t00004 -->\n' },
  ];
  await withApp(async ({ page, base }) => {
    const subHeads = 'JSON.stringify([...document.querySelectorAll("#tkList .tksub .tkst")].map((b) => [b.dataset.tk, b.querySelector(".tkn1").textContent, b.querySelector(".tkc").textContent.trim(), b.getAttribute("aria-expanded")]))';
    const noSideways = '(() => document.documentElement.scrollWidth <= innerWidth)()';
    const showTasks = async () => {
      await page.go(`${base}/#tasks`);
      await page.until('!!document.querySelector("#tkList .card[data-id=t00002]") || !!document.querySelector("#tkList [data-tk^=notebook]")');
    };
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await showTasks();
    await page.tap('#tkGroup [data-tkg=notebook]');
    await page.until('!!document.querySelector("#tkList .tksub")');
    assert.deepStrictEqual(JSON.parse(await page.ev(subHeads)), [
      ['notebook:teach/teach', 'Teaching', '1', 'true'],
      ['notebook:teach/msbt', 'MSM - MSBT / MSBT', '2', 'true'],
      ['notebook:teach/uga', 'UGA', '1', 'true'],
    ]);
    assert.strictEqual(await page.ev('document.querySelector("#tkList [data-tk=\'notebook:teach\'] .tkc").textContent.trim()'), '4', 'root total');
    assert.strictEqual(await page.ev('!!document.querySelector("#tkList [data-tk=\'notebook:f1\']").closest("section").querySelector(".tksub")'), false, 'one subgroup: no subgroup header');
    const h = await page.ev('document.querySelector("#tkList .tkst").getBoundingClientRect().height');
    assert.ok(h >= 44, `subgroup header height ${h}`);
    assert.strictEqual(await page.ev(noSideways), true, 'no sideways scroll with subgroups');
    // Fold UGA, then reload: still folded, the others open.
    await page.tap('#tkList [data-tk="notebook:teach/uga"]');
    await page.until('document.querySelector("#tkList [data-tk=\'notebook:teach/uga\']").getAttribute("aria-expanded") === "false"');
    assert.strictEqual(await page.ev('!!document.querySelector("#tkList .card[data-id=t00004]")'), false, 'folded subgroup hides its cards');
    await showTasks();
    await page.until('!!document.querySelector("#tkList .tksub")');
    assert.deepStrictEqual(JSON.parse(await page.ev(subHeads)).map((r) => r[3]), ['true', 'true', 'false'], 'fold kept after reload');
    // Chip drill-down: pick Teaching in the phone notebook menu, then a sub-notebook chip.
    await page.ev('(() => { const s = document.getElementById("mNb"); s.value = "teach"; s.dispatchEvent(new Event("change")); })()');
    await page.until('!document.getElementById("subnbs").hidden');
    const chips = 'JSON.stringify([...document.querySelectorAll("#subnbs .chip")].map((c) => [c.dataset.sub, c.textContent.replace(/\\s+/g, " ").trim(), c.getAttribute("aria-pressed")]))';
    assert.deepStrictEqual(JSON.parse(await page.ev(chips)), [
      ['', 'All of Teaching', 'true'],
      ['msm', 'MSM - MSBT 2', 'false'],
      ['msbt', 'MSM - MSBT / MSBT 2', 'false'],
      ['uga', 'UGA 1', 'false'],
    ]);
    const tall = await page.ev('Math.min(...[...document.querySelectorAll("#subnbs .chip")].map((c) => c.getBoundingClientRect().height))');
    assert.ok(tall >= 44, `chip height ${tall}`);
    assert.strictEqual(await page.ev(noSideways), true, 'no sideways scroll with the chip row');
    await page.tap('#subnbs [data-sub=msm]');
    await page.until('document.getElementById("tkCount").textContent === "2 open tasks"');
    assert.strictEqual(await page.ev('document.querySelector("#subnbs [data-sub=msm]").getAttribute("aria-pressed")'), 'true');
    await page.tap('#subnbs [data-sub=""]');
    await page.until('document.getElementById("tkCount").textContent === "4 open tasks"');
    // All notebooks clears both rows.
    await page.ev('(() => { const s = document.getElementById("mNb"); s.value = ""; s.dispatchEvent(new Event("change")); })()');
    await page.until('document.getElementById("subnbs").hidden');
    // Desktop: root chip, then a sub-notebook chip; All clears both rows.
    await page.size(1200, 900);
    await sleep(300);
    await page.tap('#clients [data-nb=teach]');
    await page.until('!document.getElementById("subnbs").hidden');
    await page.tap('#subnbs [data-sub=uga]');
    await page.until('document.getElementById("tkCount").textContent === "1 open task"');
    await page.tap('#clients [data-nb=""]');
    await page.until('document.getElementById("subnbs").hidden');
    assert.strictEqual(await page.ev('document.querySelector("#clients [data-nb=\'\']").getAttribute("aria-pressed")'), 'true');
    await page.tap('#clients [data-nb=teach]');
    await page.until('!document.getElementById("subnbs").hidden');
    assert.strictEqual(await page.ev('document.querySelector("#subnbs [data-sub=\'\']").getAttribute("aria-pressed")'), 'true', 'sub choice cleared by All');
  }, { folders, notes });
});

// Sheet header at 360px: the buttons keep their size and sit side by side; a long title wraps beside them.
const HEADER_CHECK = (sel) => `(() => {
  const sheet = document.querySelector(${JSON.stringify(sel + ' .sheet')});
  const head = sheet.querySelector(':scope > header');
  const s = sheet.getBoundingClientRect(), h2 = head.querySelector('h2').getBoundingClientRect();
  const btns = [...head.querySelectorAll('.sheetbtns button')].filter((b) => b.getBoundingClientRect().width);
  const bad = [];
  btns.forEach((b, i) => {
    const r = b.getBoundingClientRect(), name = b.textContent.trim();
    if (b.scrollWidth > b.clientWidth + 1 || b.scrollHeight > b.clientHeight + 1) bad.push('clipped: ' + name);
    if (r.left < s.left - 0.5 || r.right > s.right + 0.5 || r.right > innerWidth + 0.5) bad.push('outside the sheet: ' + name);
    if (r.left < h2.right - 0.5 && r.top < h2.bottom && r.bottom > h2.top) bad.push('over the title: ' + name);
    const next = btns[i + 1];
    if (next) {
      const n = next.getBoundingClientRect();
      if (r.right > n.left + 0.5 && r.top < n.bottom && r.bottom > n.top) bad.push('overlaps: ' + name + ' / ' + next.textContent.trim());
    }
  });
  return { bad, buttons: btns.length, titleLines: Math.round(h2.height / parseFloat(getComputedStyle(head.querySelector('h2')).lineHeight || 24)) };
})()`;

test('360x780: sheet header buttons never overlap or clip (Dashboard: notebooks and colors, Joplin: 00 notes)', OPTS, async () => {
  const folders = [
    { id: 'f1', title: 'Alpha', parent_id: '' },
    { id: 'f2', title: 'Beta', parent_id: 'f1' },
  ];
  await withApp(async ({ page, base, settingsFile }) => {
    // Task Sync's status: last pass 3 minutes ago, next one in 12 (the Kanban sheet shows both times).
    const at = (min) => new Date(Date.now() + min * 60000).toISOString();
    fs.writeFileSync(path.join(path.dirname(settingsFile), 'shared', 'task-sync-status.json'),
      JSON.stringify({ finished_at: at(-3), next_run_at: at(12), ok: true, interval_seconds: 900 }));
    await page.size(360, 780);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#today`);
    await page.until(loaded);
    // The page shows times in the server's zone (TZ, default America/New_York), like the app's fmtClock.
    // Settings rows at 360px: the longer v2.4.2 descriptions wrap, every Edit button keeps its full size.
    await page.tap('#gear');
    await sleep(300);
    const squeezed = await page.ev(`[...document.querySelectorAll('#set .row button.chip')].filter((b) => b.offsetParent && (() => { const r = b.getBoundingClientRect(); return b.scrollWidth > b.clientWidth + 1 || r.width < 44 || r.right > innerWidth; })()).map((b) => b.id)`);
    assert.deepStrictEqual(squeezed, [], 'squeezed Settings buttons: ' + squeezed.join(', '));
    const widths = await page.ev(`[...new Set(['apEdit', 'calEdit', 'pplEdit', 'nbedit', 'kvEdit'].map((id) => Math.round(document.getElementById(id).getBoundingClientRect().width)))]`);
    assert.strictEqual(widths.length, 1, 'all Edit buttons the same width: ' + widths.join(', '));
    await page.tap('#gear');
    await sleep(300);
    const clock = (iso) => new Intl.DateTimeFormat('en-GB', { timeZone: process.env.TZ || 'America/New_York', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(iso));
    const status = JSON.parse(fs.readFileSync(path.join(path.dirname(settingsFile), 'shared', 'task-sync-status.json')));
    for (const [btn, sheet, ready, close, label, nbtn] of [
      ['#nbedit', '#nbsheet', '!!document.querySelector("#nblist .nbrow")', '#nbcancel', 'Dashboard: notebooks and colors', 2],
      ['#kvEdit', '#kvsheet', '!!document.querySelector("#kvlist .kvrow")', '#kvcancel', 'Joplin: 00 notes (Kanban)', 2],
      ['#calEdit', '#calsheet', '!!document.querySelector("#calstat dd") && !/Checking/.test(document.getElementById("calstat").textContent)', '#caldone', 'Calendar', 1]]) {
      await page.tap('#gear');
      await sleep(300);
      await page.tap(btn);
      await page.until(ready);
      await sleep(400);
      assert.strictEqual(await page.ev(`document.querySelector('${sheet} h2').textContent`), label);
      const m = await page.ev(HEADER_CHECK(sheet));
      assert.strictEqual(m.buttons, nbtn, `${label}: ${nbtn} header button(s)`);
      assert.deepStrictEqual(m.bad, [], `${label}: ${m.bad.join('; ')}`);
      if (sheet === '#kvsheet') {
        const lines = await page.ev('[...document.querySelectorAll("#kvstatus .kvline")].map((e) => e.textContent)');
        assert.deepStrictEqual(lines, [`Task Sync last ran ${clock(status.finished_at)}.`,
          `Changes apply at the next pass, about ${clock(status.next_run_at)}.`]);
      }
      if (sheet === '#calsheet') {
        // No link on this server: Off, the field and buttons fit at 360px, nothing clipped or off screen.
        assert.match(await page.ev('document.getElementById("calstat").textContent'), /Off/);
        await page.ev('document.getElementById("calurl").value = "https://calendar.google.com/calendar/ical/x/basic.ics"; document.getElementById("calurl").dispatchEvent(new Event("input"))');
        const bad = await page.ev(`[...document.querySelectorAll('#calsheet .calbtns button, #calurl')].filter((b) => b.getBoundingClientRect().width).filter((b) => { const r = b.getBoundingClientRect(); return r.left < 0 || r.right > innerWidth + 0.5 || (b.tagName === 'BUTTON' && b.scrollWidth > b.clientWidth + 1); }).map((b) => b.id)`);
        assert.deepStrictEqual(bad, [], 'calendar controls clipped: ' + bad.join(', '));
        assert.strictEqual(await page.ev('document.getElementById("calsave").disabled'), false);
        assert.strictEqual(await page.ev('document.documentElement.scrollWidth <= innerWidth'), true, 'no sideways scroll');
      }
      await page.tap(close);
      await page.until(`document.querySelector('${sheet}').hidden`);
      await sleep(300);
    }
    // The same rule holds for every other sheet header (opened by unhiding).
    for (const id of ['#pplsheet', '#mgsheet', '#asheet', '#fsheet', '#csheet', '#nsheet', '#dsheet', '#apsheet', '#calsheet']) {
      await page.ev(`document.querySelector('${id}').hidden = false`);
      await sleep(200);
      const m = await page.ev(HEADER_CHECK(id));
      assert.deepStrictEqual(m.bad, [], `${id}: ${m.bad.join('; ')}`);
      await page.ev(`document.querySelector('${id}').hidden = true`);
    }
  }, { folders });
});

// v2.4.1 regression: on the phone a swipe right on a card showed no Done edge, and after one swipe + Undo every
// later swipe did nothing until a reload. Swipe right must show the Done edge while the finger moves, queue Done with
// the amber Undo, Undo must put the card back, and a second swipe must still work: on Today, Board and Tasks, with no
// notebook picked, a root picked and a sub-notebook chip picked.
test('phone swipe right: Done edge, Undo restores, a second swipe still works (every tab, every chip)', OPTS, async () => {
  const folders = [
    { id: 'f1', title: 'Alpha', parent_id: '' },
    { id: 'zz', title: 'ZZ Test', parent_id: '' },
    { id: 'zzsub', title: 'ZZ Sub', parent_id: 'zz' },
  ];
  const notes = [
    { id: 'zn1', title: 'ZZ write test', parent_id: 'zz', body: `- [ ] ZZ write test (Owner: Jason, due: ${day(0)}) <!-- tid:z00001 -->\n- [ ] ZZ write test two (Owner: Jason, due: ${day(0)}) <!-- tid:z00002 -->\n` },
    { id: 'zn2', title: 'ZZ Sub roll-up test', parent_id: 'zzsub', body: `- [ ] ZZ roll-up test (Owner: Jason, due: ${day(0)}) <!-- tid:z00003 -->\n` },
  ];
  await withApp(async ({ page, base, stub }) => {
    // The first card for `id` that is on screen in the open tab, scrolled to the middle; null if none.
    const spot = (id) => page.ev(`(() => {
      const c = [...document.querySelectorAll('.card[data-id=${id}]')].find((e) => e.getBoundingClientRect().height > 0 && e.offsetParent);
      if (!c) return null;
      c.scrollIntoView({ block: 'center' });
      const r = c.querySelector('.meta').getBoundingClientRect();
      return { x: Math.round(Math.min(r.left + 40, innerWidth / 2 - 90)), y: Math.round(r.top + r.height / 2) };
    })()`);
    const cardState = (id) => page.ev(`(() => {
      const c = [...document.querySelectorAll('.card[data-id=${id}]')].find((e) => e.getBoundingClientRect().height > 0 && e.offsetParent);
      return c ? { done: c.classList.contains('done'), sw: c.dataset.sw || '', tf: c.style.transform } : null;
    })()`);
    const pickNb = async (root, sub) => {
      await page.ev(`(() => { const s = document.getElementById('mNb'); s.value = ${JSON.stringify(root)}; s.dispatchEvent(new Event('change')); })()`);
      await sleep(250);
      if (sub) { await page.tap(`#subnbs [data-sub=${sub}]`); await sleep(250); }
    };
    const swipeRight = async (id, where) => {
      const at = await spot(id);
      assert.ok(at, `${where}: card ${id} not on screen`);
      await page.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: at.x, y: at.y }] });
      let mid = null;
      for (let i = 1; i <= 6; i++) {
        await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at.x + i * 30, y: at.y }] });
        await sleep(16);
        if (i === 5) mid = await cardState(id);
      }
      await page.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      return mid;
    };
    await page.size(412, 839);
    await page.go(`${base}/login?key=${KEY}`);
    const tabs = [['today', '#today', 'z00001'], ['board', '#board', 'z00002'], ['tasks', '#tasks', 'z00003']];
    const chips = [['none', '', ''], ['root', 'zz', ''], ['sub', 'zz', 'zzsub']];
    for (const [tab, hash, id0] of tabs) {
      for (const [chipName, root, sub] of chips) {
        // The sub-notebook chip only holds the roll-up task.
        const id = sub ? 'z00003' : id0;
        const where = `${tab}/${chipName}`;
        await page.go(`${base}/${hash}`);
        await page.until('!!document.querySelector(".card[data-id=z00001]") || !!document.querySelector(".card[data-id=z00003]")');
        await pickNb(root, sub);
        for (const round of [1, 2]) {
          const mid = await swipeRight(id, `${where} swipe ${round}`);
          assert.ok(mid && mid.sw === 'done' && /translateX\(\d/.test(mid.tf), `${where} swipe ${round}: no Done edge while moving: ${JSON.stringify(mid)}`);
          await page.until(toast, 3000).catch(() => assert.fail(`${where} swipe ${round}: no Undo after the swipe`));
          assert.match(await page.ev('document.getElementById("toast").textContent'), /Marked done/, `${where} swipe ${round}: label`);
          await page.tap('#undo');
          await page.until(`!(${toast})`, 3000).catch(() => assert.fail(`${where} swipe ${round}: Undo stayed up`));
          const back = await cardState(id);
          assert.ok(back && !back.done && !back.sw && !back.tf, `${where} swipe ${round}: card not restored: ${JSON.stringify(back)}`);
        }
        await pickNb('', '');
      }
    }
    await sleep(UNDO_WAIT_MS);
    assert.strictEqual(stub.puts, 0, 'every Done was undone inside the window: nothing written');
  }, { folders, notes });
});
const UNDO_WAIT_MS = 4500;

// v2.4.1 root cause: a reload (the server synced, so the page re-reads Joplin) that re-renders the list while a finger
// is on a card replaced the card under the finger. Touch events stay on the removed node and never reach the swipe
// handlers: no Done edge, no Done, no Undo. Seen every few swipes on the phone once syncs got frequent. A reload during
// a card gesture must wait for the finger to lift; a cancelled gesture (system back gesture, an alert) leaves nothing.
test('phone swipe right survives a reload mid-gesture; touchcancel leaves nothing behind', OPTS, async () => {
  await withApp(async ({ page, base, stub }) => {
    const live = (id) => page.ev(`(() => { const c = document.querySelector('#tkList .card[data-id=${id}]'); return c ? { sw: c.dataset.sw || '', tf: c.style.transform, done: c.classList.contains('done') } : null; })()`);
    const reloadDone = '!document.getElementById("refresh").classList.contains("spin")';
    const origBody = stub.body;
    await page.size(412, 839);
    await page.go(`${base}/login?key=${KEY}`);
    await page.go(`${base}/#tasks`);
    await page.until('!!document.querySelector("#tkList .card[data-id=c00001]")');
    let added = 0;
    for (const round of [1, 2]) {
      const at = await page.ev(`(() => { const c = document.querySelector('#tkList .card[data-id=c00001]'); c.scrollIntoView({ block: 'center' }); const r = c.querySelector('.meta').getBoundingClientRect(); return { x: Math.round(r.left + 20), y: Math.round(r.top + r.height / 2) }; })()`);
      await page.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: at.x, y: at.y }] });
      for (let i = 1; i <= 3; i++) { await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at.x + i * 10, y: at.y }] }); await sleep(16); }
      // The server synced: a new task arrived, and the page re-reads while the finger is still down.
      added++;
      stub.body = origBody + `- [ ] added mid swipe ${round} (Owner: Jason, due: ${day(1)}) <!-- tid:m0000${round} -->\n`;
      await page.ev('document.getElementById("refresh").click()');
      await page.until(reloadDone, 5000);
      await sleep(100);
      for (let i = 4; i <= 14; i++) { await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at.x + i * 10, y: at.y }] }); await sleep(16); }
      const mid = await live('c00001');
      assert.ok(mid && mid.sw === 'done' && /translateX\(\d/.test(mid.tf), `round ${round}: no Done edge after a reload mid-swipe: ${JSON.stringify(mid)}`);
      await page.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await page.until(toast, 3000).catch(() => assert.fail(`round ${round}: the swipe was lost (no Undo) after a reload mid-swipe`));
      // The reload that waited for the finger is on screen now.
      await page.until(`!!document.querySelector("#tkList .card[data-id=m0000${round}]")`, 3000).catch(() => assert.fail(`round ${round}: the deferred reload never drew`));
      await page.tap('#undo');
      await page.until(`!(${toast})`, 3000);
      const back = await live('c00001');
      assert.ok(back && !back.done && !back.sw && !back.tf, `round ${round}: not restored: ${JSON.stringify(back)}`);
    }
    // touchcancel mid-swipe (Android's back gesture, a dialog): the card goes back and nothing stays blocked.
    const at = await page.ev(`(() => { const c = document.querySelector('#tkList .card[data-id=c00001]'); const r = c.querySelector('.meta').getBoundingClientRect(); return { x: Math.round(r.left + 20), y: Math.round(r.top + r.height / 2) }; })()`);
    await page.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: at.x, y: at.y }] });
    for (let i = 1; i <= 8; i++) { await page.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: at.x + i * 15, y: at.y }] }); await sleep(16); }
    await page.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] });
    await sleep(150);
    assert.deepStrictEqual(await live('c00001'), { sw: '', tf: '', done: false }, 'card back after touchcancel');
    assert.strictEqual(await page.ev(toast), false, 'a cancelled swipe queues nothing');
    stub.body = origBody + `- [ ] after cancel (Owner: Jason, due: ${day(1)}) <!-- tid:k00001 -->\n`;
    await page.ev('document.getElementById("refresh").click()');
    await page.until('!!document.querySelector("#tkList .card[data-id=k00001]")', 5000).catch(() => assert.fail('a reload after touchcancel never drew: rendering stuck'));
    assert.strictEqual(added, 2);
    await sleep(UNDO_WAIT_MS);
    assert.strictEqual(stub.puts, 0, 'nothing written');
  });
});
