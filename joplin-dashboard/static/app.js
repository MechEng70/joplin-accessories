// Joplin dashboard frontend. Plain JS. Pure logic lives in logic.js (tested with node --test).
(() => {
  'use strict';
  const L = window.Logic;
  const { iso, parse, add, diffDays, monday, esc, mdInline } = L;
  const $ = (id) => document.getElementById(id);

  // Branding (server-side, same on every device). Always set as text, never as HTML.
  let BR = { title: 'Joplin tasks', subtitle: '', logo: null };
  try { BR = JSON.parse($('brand').textContent); } catch (_) { /* use the defaults */ }
  const VIEW_NAME = { today: 'Today', board: 'Board', tasks: 'Tasks' };
  function applyBrand(b) {
    BR = b;
    $('ttl').textContent = b.title;
    $('bsub').textContent = b.subtitle || '';
    $('bsub').hidden = !b.subtitle;
    const img = $('logo');
    if (b.logo) img.src = b.logo; else img.removeAttribute('src');
    img.hidden = !b.logo;
    document.title = `${b.title} · ${VIEW_NAME[S.view] || ''}`;
  }

  const ME = 'Jason';
  const VIEWS = L.VIEWS;
  const UNDO_MS = 4000;
  const UNDO_AFTER_MS = 8000;
  const NB_DEFAULT_COLOR = '#888780'; // allow-color: default for a notebook with no color set (user data)
  const isPhone = () => matchMedia('(max-width:700px)').matches;

  // ── State ──────────────────────────────────────────────────────────────────
  const S = {
    link: null, t0: Date.now(),   // link: why the page cannot reach its server ({kind: signed-out | unreachable, reason}); t0: page start
    data: null, tasks: [], error: null, loading: false, lastLoad: 0,
    today: parse(iso(new Date())), tz: undefined,
    owner: ME, nb: null, sub: null,   // sub: a sub-notebook below nb (second chip row), its whole subtree
    view: 'today', mbucket: null, wk: null,
    dragging: false, dirty: false, touching: false, touchAt: 0,
    selecting: false, sel: new Set(), q: '',
    access: null,    // write access as the server last stated it (null: not known yet); see Logic.accessFrom
    session: null,   // /api/status: access, Joplin host, calendar source; answers in milliseconds
  };
  S.wk = monday(S.today);
  const canWrite = () => S.access === true;
  const GESTURE_CAP_MS = 10000;
  const cardGesture = () => !!S.touching && Date.now() - S.touchAt < GESTURE_CAP_MS;
  const readOnly = () => S.access === false;

  // Per-device choices. Notebook settings and colors stay on the server (settings.json).
  const P = (() => {
    try {
      const m = L.migratePrefs(JSON.parse(localStorage.getItem('dashPrefs')));
      if (m.changed) localStorage.setItem('dashPrefs', JSON.stringify(m.prefs));
      return m.prefs;
    } catch (_) { return {}; }
  })();
  const saveP = () => { try { localStorage.setItem('dashPrefs', JSON.stringify(P)); } catch (_) { /* private mode */ } };

  const fmt = (d, o) => d.toLocaleDateString('en-US', o);
  const SHORT_DATE = { weekday: 'short', month: 'short', day: 'numeric' };
  const todayIso = () => iso(S.today);

  function setToday(isoStr) {
    if (!isoStr || isoStr === todayIso()) return;
    S.today = parse(isoStr);
    S.wk = monday(S.today);
  }

  // ── Filters ────────────────────────────────────────────────────────────────
  const byDue = (a, b) => (a.due || '9999').localeCompare(b.due || '9999') || a.title.localeCompare(b.title);

  // The one filter behind every view and every chip count (see Logic.filterTasks).
  function filtered(ignoreOwner) {
    return L.filterTasks(S.tasks, { owner: ignoreOwner ? null : S.owner, nb: S.nb, sub: S.sub, hideDone: P.hide });
  }
  // What the current view lists: the filters, plus the search box on Tasks. Select mode and Assign all use it.
  const visible = () => (S.view === 'tasks' ? L.searchTasks(filtered(), S.q) : filtered());
  const open = (list) => list.filter((t) => !t.done);
  const bucketOf = (t) => L.bucket(t.due, S.today);

  // ── Pending writes (4 s undo window) ───────────────────────────────────────
  function payload(item, t) {
    const cid = item.cid;
    if (item.op === 'done') return { url: '/api/task/complete', body: { tid: t.id, source_note_id: t.note_id, text: t.text, change_id: cid } };
    if (item.op === 'owner') return { url: '/api/task/owner', body: { id: t.id, source_note_id: t.note_id, text: t.text, owner: item.owner, mode: item.mode || 'set', old: item.old, change_id: cid } };
    return { url: '/api/task/due', body: { id: t.id, source_note_id: t.note_id, text: t.text, due: item.after.due, change_id: cid } };
  }
  // Each change carries its own id, so Undo can revert exactly that write on the server, even after a beacon.
  const newCid = () => 'c' + Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');
  // A failed or refused write: put the card back as it was before the change (unless a newer change holds it).
  function restoreItem(item) {
    item.failed = true;
    const t = S.tasks.find((x) => x.id === item.id);
    if (t && !Q.has(t.id)) Object.assign(t, item.prev);
    render();
  }

  async function sendItem(item) {
    const t = S.tasks.find((x) => x.id === item.id);
    if (!t) return { skipped: true };
    const { url, body } = payload(item, t);
    const r = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body), keepalive: true,
    });
    let j = {};
    try { j = await r.json(); } catch (_) { /* no body */ }
    return { status: r.status, body: j };
  }

  function onResult(item, res, err) {
    if (err) { restoreItem(item); note('Could not save (network error). The card is back as it was.', true); return load(true); }
    if (res.skipped) return;
    if (res.status === 200 && res.body.ok) {
      const t = S.tasks.find((x) => x.id === item.id);
      if (t && !Q.has(t.id)) {
        t.text = res.body.text || t.text;
        if (item.op === 'due') t.due_text = res.body.due_text || null;
        if (item.op === 'owner' && res.body.owners) t.owners = res.body.owners;
      }
      return;
    }
    restoreItem(item);
    if (res.status === 409) note('Not saved: the task was changed in Joplin. Refreshed.', true);
    else if (res.status === 403) { S.access = false; note('Not saved: read-only. Log in to edit.', true); }
    else note('Not saved: ' + ((res.body && res.body.error) || 'HTTP ' + res.status), true);
    return load(true);
  }

  // Undo of a change that was already written: the server puts the old line back (by change id).
  async function revertItem(item) {
    for (let i = 0; ; i++) {
      const r = await fetch('/api/task/revert', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ change_id: item.cid }),
      });
      let j = {};
      try { j = await r.json(); } catch (_) { /* no body */ }
      if (r.status === 404 && i < 2) { await new Promise((res) => setTimeout(res, 1500)); continue; }   // a beacon still on its way
      return { status: r.status, body: j };
    }
  }
  function onRevert(item, res, err) {
    const t = S.tasks.find((x) => x.id === item.id);
    if (!err && res.status === 200 && res.body.ok) {
      if (t && !Q.has(t.id) && typeof res.body.text === 'string') {
        Object.assign(t, { text: res.body.text, due: res.body.due, due_text: res.body.due_text || null, done: !!res.body.done });
        if (res.body.owners) t.owners = res.body.owners;
      }
      note('Undone');
      render();
      if (typeof res.body.text !== 'string') load(true);
      return;
    }
    const why = err ? 'network error' : res.status === 409 ? 'the task was changed in Joplin since'
      : res.status === 403 ? 'read-only' : (res.body && res.body.error) || 'HTTP ' + res.status;
    if (res && res.status === 403) S.access = false;
    note(`Undo failed: ${why}. The change is still saved.`, true);
    load(true);
  }

  const Q = L.createQueue({ windowMs: UNDO_MS, send: sendItem, onResult, revert: revertItem, onRevert });

  // Show a change at once, hold the write for the undo window.
  function change(entries, label) {
    if (!canWrite()) { note(readOnly() ? 'Read-only: log in to edit' : 'Still loading: try again in a moment', true); return; }
    // An owner change and a date change on one task are different writes: never let one swallow the other.
    const clash = entries.find(({ task, op }) => { const q = Q.items().find((i) => i.id === task.id); return q && (q.op === 'owner') !== (op === 'owner'); });
    if (clash) return note('Wait a moment: the last change to that task is still saving');
    const items = entries.map(({ task, op, due, owner, mode, old }) => {
      const queued = Q.items().find((i) => i.id === task.id);
      if (queued) Object.assign(task, queued.prev); // a second change replaces the first
      const prev = { due: task.due, due_text: task.due_text, done: task.done, owners: task.owners };
      if (op === 'done') task.done = true;
      else if (op === 'owner') task.owners = L.applyOwnerChange(task.owners, mode || 'set', old, owner);
      else { task.due = due; task.due_text = null; }
      return { id: task.id, cid: newCid(), op, owner, mode, old, prev, after: { due: task.due, due_text: task.due_text, done: task.done, owners: task.owners } };
    });
    Q.push(items);
    render();
    showUndo(label);
  }

  // After a reload the server data is older than our pending changes: lay them back on top.
  function overlayPending() {
    Q.items().forEach((it) => {
      const t = S.tasks.find((x) => x.id === it.id);
      if (t) Object.assign(t, it.after);
    });
  }

  // Closing or hiding the tab ends the undo window now: nothing may be lost.
  function flushPending() {
    const sent = Q.flushNow((item) => {
      const t = S.tasks.find((x) => x.id === item.id);
      if (!t) return;
      const { url, body } = payload(item, t);
      navigator.sendBeacon(url, new Blob([JSON.stringify(body)], { type: 'application/json' }));
    });
    return sent;   // the Undo button stays: a beaconed change is undone on the server by its change id
  }
  addEventListener('pagehide', flushPending);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flushPending();
    else { AR.onVisible(); pollSync(); fetchStatus(); }
  });

  // ── Undo button and note ───────────────────────────────────────────────────
  // The button stays UNDO_AFTER_MS past the write, so a change that was already saved can still be undone.
  let undoTimer = 0;
  function showUndo(label) {
    $('tmsg').textContent = label;
    $('undo').setAttribute('aria-label', 'Undo: ' + label);
    $('toast').style.display = 'flex';
    clearTimeout(undoTimer);
    undoTimer = setTimeout(hideUndo, UNDO_MS + UNDO_AFTER_MS);
  }
  function hideUndo() { clearTimeout(undoTimer); $('toast').style.display = 'none'; Q.expireUndo(); }
  $('undo').onclick = () => {
    const items = Q.undoLast();
    hideUndo();
    if (!items.length) return note('Nothing to undo');
    items.forEach((it) => {
      const t = S.tasks.find((x) => x.id === it.id);
      if (t && !it.failed) Object.assign(t, it.prev);
    });
    render();
    const sent = items.filter((it) => it.committed && !it.failed);
    if (sent.length) { note('Undoing…'); sent.forEach((it) => Q.revert(it)); }
  };

  let noteTimer = 0;
  // err: an error the user must see (longer, announced). Sits above the bottom nav on the phone.
  function note(msg, err) {
    const el = $('note');
    el.textContent = msg;
    el.classList.toggle('err', !!err);
    el.setAttribute('role', err ? 'alert' : 'status');
    el.style.display = 'block';
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { el.style.display = 'none'; }, err ? 8000 : 4000);
  }

  // ── Loading ────────────────────────────────────────────────────────────────
  // Resolves true (loaded), false (failed; the screen keeps the last good data) or null (a load is already running).
  // ── Reaching our own server (Cloudflare Access) ───────────────────────────
  // linkFetch: fetch() for the status polls and the data read. It throws an Error with .link = {kind, reason} when the
  // server cannot be reached or the Access login has ended (redirect, CORS failure, HTML instead of JSON), never hangs
  // past 15 s, and clears S.link when the server answers properly. Logic.classifyFetch holds the rules.
  const LINK_TIMEOUT_MS = 15000;
  async function probeAccess() {
    try {
      const r = await fetch('/api/version?probe=1', { redirect: 'manual', cache: 'no-store' });
      if (r.type === 'opaqueredirect') return 'redirect';
      return /json/i.test(r.headers.get('content-type') || '') ? 'ok' : 'redirect';
    } catch (_) { return 'network'; }
  }
  function linkError(c) { const e = new Error(c.reason); e.link = { kind: c.kind, reason: c.reason }; return e; }
  async function linkFetch(url, opts) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), LINK_TIMEOUT_MS);
    let r;
    try { r = await fetch(url, { ...(opts || {}), signal: ctl.signal }); } catch (e) {
      clearTimeout(timer);
      const aborted = e && e.name === 'AbortError';
      throw linkError(L.classifyFetch({ threw: true, aborted, probe: aborted ? null : await probeAccess() }));
    }
    clearTimeout(timer);
    const c = L.classifyFetch({ status: r.status, redirected: r.redirected, type: r.type, contentType: r.headers.get('content-type') || '' });
    if (c.kind === 'signed-out' || c.kind === 'unreachable') throw linkError(c);
    S.link = null;
    return r;
  }
  // A full navigation to this page: Access sends a signed-out browser to its Google login and back.
  function signIn() { location.assign(location.origin + location.pathname + location.search); }
  function retryLink() {
    S.t0 = Date.now();
    hideStatusPop();
    load(true); pollSync(); fetchStatus(); checkVersion();
  }

  async function load(refresh) {
    if (S.loading) { if (refresh) S.again = true; return null; }
    S.loading = true;
    const syncAt = S.sync && S.sync.available ? S.sync.finished_at : null;   // the server sync this read includes
    $('refresh').classList.add('spin');
    try {
      const r = await linkFetch(refresh ? '/api/data?refresh=1' : '/api/data', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const d = await r.json();
      S.access = L.accessFrom(S.access, d);
      const res = L.loadResult(S.data, d);
      S.data = res.data;
      S.error = res.error;
      if (d.connected) {
        S.tasks = d.tasks || [];
        S.tz = d.tz || S.tz;
        setToday(d.today);
        if (syncAt && (S.syncSeen == null || Date.parse(syncAt) > Date.parse(S.syncSeen))) S.syncSeen = syncAt;
      }
    } catch (e) {
      S.error = (e.link ? '' : 'Network error: ') + e.message;
      if (e.link) S.link = e.link;
      else if (!S.data) S.link = { kind: 'unreachable', reason: e.message };   // nothing on screen yet: do not sit on Checking
    } finally {
      S.loading = false;
      S.lastLoad = Date.now();
      $('refresh').classList.remove('spin');
    }
    if (S.dragging && !document.querySelector('.sortable-chosen')) S.dragging = false;
    overlayPending();
    render();
    AR.note(!S.error);
    if (S.again) { S.again = false; load(true); }
    return !S.error;
  }

  // ── Auto-refresh ───────────────────────────────────────────────────────────
  // Every settings.json "refresh_seconds" (default 300, 0 = off; the server sends it with the data). Only the
  // data changes: filters, tab, folded sections and the Board week live in S and P, which a load never touches.
  const anySheetOpen = () => !!document.querySelector('.sheetwrap:not([hidden])') || $('menu').style.display === 'block' || $('set').style.display === 'block';
  const AR = L.createAutoRefresh({
    // While the server reports its syncs (it does at least every 5 minutes), re-reads follow them instead; see pollSync.
    intervalMs: () => L.autoRefreshMs(S.data && S.data.refresh_seconds, !!(S.sync && S.sync.available)),
    // Wait for: a load under way, the undo countdown (a held change or the Undo button), a drag, Select mode, any sheet, menu or dialog.
    busy: () => S.loading || Q.size() > 0 || $('toast').style.display === 'flex' || S.dragging || S.selecting || anySheetOpen(),
    hidden: () => document.hidden,
    run: () => load(true),
    now: () => Date.now(),
  });

  // ── Server sync ────────────────────────────────────────────────────────────
  // The headless Joplin writes last-sync.json after every sync (a change in Joplin, Sync now, or every 5 minutes).
  // Polled every 15 s (one small file); the data is re-read only when a sync finished after the one on screen,
  // waiting like auto-refresh while you are busy. Sync now asks the server to sync and waits up to 60 s.
  S.sync = null; S.syncSeen = null; S.syncNow = null;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  async function pollSync() {
    if (document.hidden && !S.syncNow) return;
    let st;
    try {
      const r = await linkFetch('/api/sync-status', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      st = await r.json();
    } catch (e) { if (e.link) { S.link = e.link; renderHeader(); } return; }
    S.sync = st;
    if (st.available && S.syncSeen == null && S.lastLoad && !S.loading) S.syncSeen = st.finished_at;
    if (!S.syncNow && L.syncAdvanced(S.syncSeen, st)) AR.check(true);
    renderSync();
  }
  function statusState() {
    return L.statusModel({ data: S.data, error: S.error, sync: S.sync, nowMs: Date.now(), syncing: !!S.syncNow, link: S.link, waitedMs: Date.now() - S.t0, fmtClock, fmtClockSec });
  }
  function renderSync() {
    const btn = $('syncnow');
    btn.hidden = !(canWrite() && S.sync && S.sync.available);
    btn.disabled = !!S.syncNow;
    btn.classList.toggle('busy', !!S.syncNow);
    const m = statusState();
    // Phone tiles: glyph over label, tinted by state.
    const tile = (el, t) => {
      el.hidden = !t;
      if (!t) return;
      el.className = 'stile ' + t.state;
      el.querySelector('.g').textContent = t.glyph;
      el.querySelector('.l').textContent = t.label;
      el.setAttribute('aria-label', `${el === $('tJoplin') ? 'Joplin' : 'Server sync'}: ${t.label}`);
    };
    tile($('tJoplin'), m.tiles.joplin);
    tile($('tSync'), m.tiles.sync);
    // Desktop line: one pill per part (Joplin, Server sync, Lists), same words and glyphs.
    const parts = [];
    m.line.forEach((p) => {
      const last = parts[parts.length - 1];
      if (last && last.part === p.part) { last.texts.push(p.text); last.state = p.state === 'ok' ? last.state : p.state; } else parts.push({ part: p.part, state: p.state, texts: [p.text] });
    });
    const html = parts.map((p) => `<span class="sp ${p.state}">${esc(p.texts.join(' \u00b7 '))}</span>`).join('');
    if ($('sline')._h !== html) { $('sline')._h = html; $('sline').innerHTML = html; }
    if ($('spop').style.display === 'block') fillStatusPop(m);
  }

  // Status popover: tap a tile (phone) or the line (desktop). Joplin host and last fetch, server sync time and reason,
  // Lists (Task Sync) time and notes written, any error. A popup like the others: the ghost-tap guard covers it.
  let spopFrom = null;
  function fillStatusPop(m) {
    $('spop').innerHTML = m.popover.map((sec) => `<section><h3><span class="sp ${sec.state}">${esc(sec.glyph)} ${esc(sec.title)}</span></h3>${sec.lines.map((l) => `<p>${esc(l)}</p>`).join('')}${sec.retry ? '<button class="chip" type="button" data-retry>Retry</button>' : ''}</section>`).join('');
  }
  function hideStatusPop() {
    $('spop').style.display = 'none';
    ['sline', 'tJoplin', 'tSync'].forEach((id) => $(id).setAttribute('aria-expanded', 'false'));
    spopFrom = null;
  }
  function showStatusPop(btn) {
    if (spopFrom === btn) return hideStatusPop();
    hideStatusPop();
    const pop = $('spop');
    fillStatusPop(statusState());
    pop.style.maxHeight = '';
    pop.style.display = 'block';
    const vv = window.visualViewport;
    const nav = isPhone() ? $('bnav').getBoundingClientRect().height : 0;
    const p = L.menuPlace(btn.getBoundingClientRect(), { width: pop.offsetWidth, height: pop.offsetHeight }, { w: innerWidth, h: vv ? vv.height : innerHeight, top: 8, bottom: nav + 8 });
    pop.style.left = p.left + 'px';
    pop.style.top = p.top + 'px';
    pop.style.maxHeight = p.maxHeight == null ? '' : p.maxHeight + 'px';
    btn.setAttribute('aria-expanded', 'true');
    spopFrom = btn;
  }
  ['sline', 'tJoplin', 'tSync'].forEach((id) => { $(id).onclick = () => { const a = statusState().action; if (a === 'signin') signIn(); else showStatusPop($(id)); }; });
  $('sLinkBtn').onclick = () => { if ($('sLinkBtn').dataset.act === 'signin') signIn(); else retryLink(); };
  $('spop').addEventListener('click', (e) => { if (e.target.closest('[data-retry]')) retryLink(); });
  document.addEventListener('click', (e) => { if (spopFrom && !e.target.closest('#spop,#sline,#tJoplin,#tSync')) hideStatusPop(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && spopFrom) { const b = spopFrom; hideStatusPop(); b.focus(); } });
  addEventListener('scroll', () => { if (spopFrom) hideStatusPop(); }, { passive: true });
  async function syncNow() {
    if (S.syncNow) return;
    let req;
    try { req = await apiJson('/api/sync-now', { method: 'POST' }); } catch (e) { note(e.message); return; }
    S.syncNow = { requestedAt: req.requested_at, startMs: Date.now() };
    renderSync();
    let step = 'waiting';
    while (step === 'waiting') {
      await wait(L.SYNC_NOW_POLL_MS);
      await pollSync();
      step = L.syncNowStep({ ...S.syncNow, nowMs: Date.now(), status: S.sync });
    }
    S.syncNow = null;
    renderSync();
    if (step === 'done') await load(true);
    note(L.syncNowMessage(step, S.sync));
  }
  $('syncnow').onclick = syncNow;

  // ── Cards ──────────────────────────────────────────────────────────────────
  function whenHTML(t, full) {
    if (!t.due) return t.due_text ? `<span class="mi ft" title="Due text in the note">"${esc(t.due_text)}"</span>` : '';
    const n = diffDays(S.today, parse(t.due));
    if (full) return `<span class="mi">${fmt(parse(t.due), SHORT_DATE)}</span>`;   // Later: always the full date
    if (n === 0 || n === 1) return '';
    if (n < 0) return `<span class="mi age">${-n}d overdue</span>`;
    return `<span class="mi">${fmt(parse(t.due), n <= 6 ? { weekday: 'short' } : SHORT_DATE)}</span>`;
  }

  // Tasks tab: the date is always shown, red when overdue.
  function dueChipHTML(t) {
    if (!t.due) return t.due_text ? `<span class="mi ft" title="Due text in the note">"${esc(t.due_text)}"</span>` : '';
    const n = diffDays(S.today, parse(t.due));
    if (n < 0) return `<span class="mi age">${fmt(parse(t.due), SHORT_DATE)} · ${-n}d overdue</span>`;
    return `<span class="mi">${n === 0 ? 'Today' : fmt(parse(t.due), SHORT_DATE)}</span>`;
  }

  function cardHTML(t, hideDue, allOwners, fullDate, tasksTab) {
    const others = t.owners.includes(ME) && !allOwners ? '' : `<span class="mi">${esc(t.owners.join(', '))}</span>`;
    const picked = S.selecting && S.sel.has(t.id);
    const oa = L.ownerAction(t);
    const dis = canWrite() ? '' : ' disabled';
    const ck = S.selecting
      ? `<button class="ck cbx" aria-label="Select task" aria-pressed="${picked}"${t.done ? ' disabled' : ''}></button>`
      : `<button class="ck" aria-label="Mark done" data-act="done"${t.done ? ' disabled' : dis}></button>`;
    const ownerLbl = oa === 'assign' ? 'Assign' : 'Reassign';
    // Phone and narrow columns: a row of icon buttons (44px), each with a label and a long-press tooltip.
    const cacts = `<div class="cacts">
        <button class="ca" data-act="d1" aria-label="+1 day" data-tip="+1 day"${dis}><span aria-hidden="true">+1</span></button>
        <button class="ca" data-act="date" aria-label="Set date" data-tip="Set date"${dis}>${IC_CAL}</button>
        ${oa ? `<button class="ca" data-act="owner" aria-label="${ownerLbl}" data-tip="${ownerLbl}"${dis}>${IC_PEOPLE}</button>` : ''}
        <button class="ca dots" data-act="dots" aria-label="More actions" data-tip="More">⋯</button>
        ${canWrite() ? '' : `<span class="rohint">${readOnly() ? 'Log in to edit' : 'Loading…'}</span>`}
      </div>`;
    return `<article class="card${t.done ? ' done' : ''}${picked ? ' picked' : ''}" data-id="${esc(t.id)}">
      ${ck}
      <div class="tx" data-act="open" title="Open in Joplin">${mdInline(t.title)}<button class="opn" data-act="open" aria-label="Open in Joplin" title="Open in Joplin">↗</button></div>
      <div class="meta"><span class="mi tag"><span class="dot" style="background:${esc(t.notebook_color)}"></span>${esc(t.notebook_path)}</span>${others}${tasksTab ? dueChipHTML(t) : hideDue && t.due ? '' : whenHTML(t, fullDate)}</div>
      <div class="acts"><button data-act="d1"${dis}>+1 day</button><button data-act="mon"${dis}>Mon</button><button data-act="more"${dis}>Defer…</button>${oa ? `<button data-act="owner"${dis}>${oa === 'assign' ? 'Assign…' : 'Reassign…'}</button>` : ''}${canWrite() ? '' : '<span class="rohint">Log in to edit</span>'}</div>
      ${cacts}
    </article>`;
  }

  // Today pills: short names only when a full one would be cut.
  function fitPills(row) {
    row.classList.remove('short');
    if (!isPhone()) return;
    if ([...row.children].some((b) => b.scrollWidth > b.clientWidth + 1)) row.classList.add('short');
  }

  // ── Pill rows (phone) ──────────────────────────────────────────────────────
  // Rebuilt in place, never reset to the start; the selected pill is kept centered.
  function setPills(row, html, key) {
    const keep = row.scrollLeft;
    row.innerHTML = html;
    row.scrollLeft = keep;
    if (!row._fade) {
      row._fade = () => {
        row.classList.toggle('fl', row.scrollLeft > 4);
        row.classList.toggle('fr', row.scrollLeft + row.clientWidth < row.scrollWidth - 4);
      };
      row.addEventListener('scroll', row._fade, { passive: true });
    }
    row._fade();
    const el = row.querySelector('[aria-pressed=true]');
    if (!el || row._key === key) return;
    row._key = key;
    // Scroll only as far as needed to show the selected pill, so the first pills (Overdue) are not pushed out of view.
    const pad = 24, left = el.offsetLeft - pad, right = el.offsetLeft + el.offsetWidth + pad - row.clientWidth;
    const to = left < row.scrollLeft ? Math.max(0, left) : right > row.scrollLeft ? right : null;
    if (to != null) row.scrollTo({ left: to, behavior: row._seen ? 'smooth' : 'auto' });
    row._seen = true;
    requestAnimationFrame(row._fade);
  }

  // ── Sortable ───────────────────────────────────────────────────────────────
  function makeSortable(el, group, onDrop, onMove) {
    if (!el.children.length && !el.closest('.rail')) el.innerHTML = `<div class="empty">${el.dataset.empty || 'Nothing here'}</div>`;
    new Sortable(el, {
      group, animation: 150, delay: 180, delayOnTouchOnly: true,
      disabled: isPhone() || !canWrite() || S.selecting,
      filter: '.empty,button,.done', preventOnFilter: false, ghostClass: 'dragging',
      onStart: () => { S.dragging = true; document.body.classList.add('dragging-card'); },
      onMove: onMove ? (e) => { onMove(e); } : undefined,
      onEnd: (e) => {
        S.dragging = false; S.over = null; document.body.classList.remove('dragging-card');
        const t = S.tasks.find((x) => x.id === e.item.dataset.id);
        if (!t || e.from === e.to || !onDrop(t, e.to)) render();
        else if (S.dirty) render();
      },
    });
  }

  // ── Views ──────────────────────────────────────────────────────────────────
  function colHeaderHint(k) {
    const t = S.today;
    if (k === 'today') return fmt(t, SHORT_DATE);
    if (k === 'tomorrow') return fmt(add(t, 1), SHORT_DATE);
    if (k === 'week') return `${fmt(add(t, 2), { month: 'short', day: 'numeric' })} – ${fmt(add(t, 6), { day: 'numeric' })}`;
    return '';
  }
  const COL_NOTE = { overdue: 'Drag right to reschedule' };
  const SEC_NAME = { later: 'After this week', nodate: 'No date', before: 'Before this week' };
  const SEC_EMPTY = { later: 'Nothing later', nodate: 'Drop here to clear the date', before: 'Nothing here' };

  // Board toggles, per device (localStorage dashPrefs), the same on every week.
  const bdOn = (k) => L.boardPref(P, k);
  const weekOf = () => L.clampWeek(S.wk, S.today);
  const onCurrentWeek = () => iso(weekOf()) === iso(monday(S.today));
  const weekTitle = () => {
    const a = weekOf(), b = add(a, 6);
    return `Week of ${weekRange()}`;
  };
  // "Dec 7 – 13", used alone on the phone so the title never truncates.
  const weekRange = () => {
    const a = weekOf(), b = add(a, 6);
    return `${fmt(a, { month: 'short', day: 'numeric' })} – ${fmt(b, { month: a.getMonth() === b.getMonth() ? undefined : 'short', day: 'numeric' })}`;
  };

  // Board columns for the viewed week, with the toggles applied. Weekend days show when
  // "Show weekend" is on or that day has tasks in the current filter.
  function boardCols(v) {
    const dues = new Set((v || filtered()).filter((t) => t.due).map((t) => t.due));
    return L.boardColumns(S.today, weekOf(), { dues, weekend: bdOn('weekend'), showLater: bdOn('bdLater'), showOverdue: bdOn('bdOverdue') });
  }
  // Open tasks in Overdue; every task in its day or Later section.
  const boardItems = (v, key) => v.filter((t) => L.boardKey(t.due, S.today, weekOf()) === key && !(key === 'overdue' && t.done));
  const colName = (c) => c.kind === 'overdue' ? 'Overdue' : c.kind === 'later' ? 'Later'
    : c.key === 'today' ? 'Today' : c.key === 'tomorrow' ? 'Tomorrow' : fmt(parse(c.date), { weekday: 'long' });
  const colHint = (c) => c.kind === 'later' ? 'After ' + fmt(add(parse(c.from), -1), SHORT_DATE)
    : c.kind === 'day' ? fmt(parse(c.date), { month: 'short', day: 'numeric' }) : '';
  const colShort = (c) => c.kind === 'day' && c.key !== 'today' && c.key !== 'tomorrow' ? fmt(parse(c.date), { weekday: 'short' })
    : c.key === 'tomorrow' ? 'Tmrw' : colName(c);
  const colCount = (v, c) => (c.kind === 'later' ? c.sections : [c.key]).reduce((n, k) => n + boardItems(v, k).length, 0);

  const boardNarrow = () => matchMedia(`(max-width:${L.BOARD_NARROW_BELOW - 1}px)`).matches;
  S.expanded = new Set();   // empty day columns the user opened
  S.over = null;            // a rail a card is being dragged over
  S.layKey = '';

  // Layout for the columns, from the grid's real inner width.
  function boardLayout(cols, counts) {
    const grid = $('bgrid'), cs = getComputedStyle(grid);
    const width = grid.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    return L.boardTracks(cols, counts, { width, gap: parseFloat(cs.columnGap) || 0, expandWeek: bdOn('expand'), expanded: S.expanded });
  }
  const layKey = (lay) => lay.tracks.filter((t) => t.collapsed).map((t) => t.key).join(',');

  function renderBoardTools() {
    const tgl = (k, label) => `<button class="chip tgl" data-bpref="${k}" aria-pressed="${bdOn(k)}">${label}</button>`;
    const cur = onCurrentWeek();
    const html =
      `<span class="wknav"><button class="chip" data-wk="-1" aria-label="Previous week"${cur ? ' disabled' : ''}>‹</button><button class="chip" data-wk="0"${cur ? ' aria-current="date"' : ''}>This week</button><button class="chip" data-wk="1" aria-label="Next week">›</button></span>` +
      tgl('bdOverdue', 'Overdue') +
      `<h2 class="wktitle wtd">${esc(weekTitle())}</h2>` +
      `<label class="bjump chip">Jump to date <input type="date" id="bjump" min="${todayIso()}"></label>` +
      tgl('expand', 'Expand week') + tgl('weekend', 'Show weekend') + tgl('bdLater', 'Later') +
      // Phone: one row, week arrows around the title, and a filter button that opens the Board filter sheet
      `<span class="pwk"><button class="chip" data-wk="-1" aria-label="Previous week"${cur ? ' disabled' : ''}>‹</button><button class="wktitle wtp" data-wk="0" aria-label="${esc(weekTitle())}, back to this week">${esc(weekRange())}</button><button class="chip" data-wk="1" aria-label="Next week">›</button></span>` +
      `<button class="chip pfilt" id="pfilt" aria-label="Board filters" aria-haspopup="dialog"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 5h18l-7 8v6l-4-2v-4z"/></svg></button>`;
    const el = $('btool');
    if (el._h !== html) { el._h = html; el.innerHTML = html; }
  }

  // Board filter sheet (phone): the same four toggles and Jump to date. The toggles reuse data-bpref.
  function paintFSheet() {
    const tgl = (k, label) => `<button class="chip tgl" data-bpref="${k}" aria-pressed="${bdOn(k)}">${label}</button>`;
    $('ftoggles').innerHTML = tgl('bdOverdue', 'Overdue') + tgl('weekend', 'Show weekend') + tgl('bdLater', 'Later');
    $('fjump').min = todayIso();
  }
  const openFSheet = () => { paintFSheet(); $('fsheet').hidden = false; };
  const closeFSheet = () => { $('fsheet').hidden = true; };
  $('fdone').onclick = closeFSheet;
  $('fsheet').addEventListener('click', (e) => { if (e.target === $('fsheet')) closeFSheet(); });
  $('fjump').onchange = (e) => {
    if (!e.target.value) return;
    S.wk = L.clampWeek(parse(e.target.value), S.today); S.mbucket = null; e.target.value = '';
    closeFSheet(); render();
  };

  function renderBoard() {
    const v = filtered();
    const allCols = boardCols(v);
    const wk = weekOf();
    const cnt0 = {};
    allCols.forEach((c) => { cnt0[c.key] = colCount(v, c); });
    // Phone: Overdue is a pill (and a column) only when it is on and has tasks.
    const cols = boardNarrow() ? L.phoneColumns(allCols, cnt0) : allCols;
    if (!cols.some((c) => c.key === S.mbucket)) S.mbucket = (cols.find((c) => c.kind === 'day') || cols[0] || {}).key;
    renderBoardTools();
    if (!$('fsheet').hidden) paintFSheet();
    setPills($('bpick'),
      cols.map((c) => `<button data-bk="${c.key}"${c.kind === 'overdue' ? ' class="od"' : ''} aria-pressed="${c.key === S.mbucket}">${esc(colShort(c))}<b class="num">${colCount(v, c)}</b></button>`).join(''), 'b:' + S.mbucket + ':' + cols.length + ':' + iso(wk));
    const grid = $('bgrid');
    const keep = grid.scrollLeft;
    const narrow = boardNarrow();
    const counts = {};
    cols.forEach((c) => { counts[c.key] = colCount(v, c); });
    const lay = narrow ? { tracks: cols.map((c) => ({ key: c.key, collapsed: false })), min: L.COL_MIN_PX } : boardLayout(cols, counts);
    S.layKey = layKey(lay);
    const rail = new Set(lay.tracks.filter((t) => t.collapsed).map((t) => t.key));
    grid.style.gridTemplateColumns = narrow ? '' : L.trackTemplate(lay);
    const sect = (c, k) => {
      const items = boardItems(v, k);
      if (k === 'before') {   // collapsed by default; the choice is kept per device
        const openB = !!P.bdBefore;
        return `<h3 class="sub"><button class="subtgl" data-before aria-expanded="${openB}">${openB ? '▾' : '▸'} ${SEC_NAME[k]} <span class="num">(${items.length})</span></button></h3>` +
          (openB ? `<div class="list" data-col="${c.key}" data-sec="${k}" data-empty="${SEC_EMPTY[k]}">${items.map((t) => cardHTML(t, false, false, true)).join('')}</div>` : '');
      }
      return `<h3 class="sub">${SEC_NAME[k]} <span class="num">(${items.length})</span></h3><div class="list" data-col="${c.key}" data-sec="${k}" data-empty="${SEC_EMPTY[k]}">${items.map((t) => cardHTML(t, false, false, true)).join('')}</div>`;
    };
    grid.innerHTML = cols.map((c) => {
      const items = c.kind === 'later' ? [] : boardItems(v, c.key);
      const n = colCount(v, c);
      const hint = colHint(c);
      if (rail.has(c.key)) {
        const d = parse(c.date);
        return `<section class="col day rail" data-key="${c.key}">
          <button class="railbtn" data-rail="${c.key}" aria-expanded="false" aria-label="Open ${esc(colName(c))}, no tasks"><span class="rw">${esc(fmt(d, { weekday: 'short' }))}</span><span class="rd">${esc(fmt(d, { month: 'short', day: 'numeric' }))}</span><span class="rn num">0</span></button>
          <div class="list" data-col="${c.key}"></div>
        </section>`;
      }
      return `<section class="col ${c.kind} ${c.key === 'today' || c.key === 'tomorrow' ? c.key : ''}${c.key === S.mbucket ? ' active' : ''}" data-key="${c.key}">
        <header><h2>${esc(colName(c))}${hint ? `<small>${esc(hint)}</small>` : ''}</h2><span class="n num">${n}</span></header>
        ${COL_NOTE[c.kind] ? `<div class="hint">${COL_NOTE[c.kind]}</div>` : ''}
        ${c.kind === 'later' ? c.sections.map((k) => sect(c, k)).join('')
          : `<div class="list" data-col="${c.key}">${items.map((t) => cardHTML(t, c.kind === 'day')).join('')}</div>`}
        ${c.kind === 'overdue' && open(items).length > 1 ? `<button class="bulk" data-bulk>Move all ${open(items).length} to tomorrow</button>` : ''}
      </section>`;
    }).join('');
    grid.scrollLeft = keep;
    markNarrowCols();
    grid.querySelectorAll('.list[data-col]').forEach((el) => makeSortable(el, 'b', (t, to) => {
      const col = cols.find((c) => c.key === to.dataset.col);
      const sec = to.dataset.sec;
      const due = col && L.dueForColumn(col, sec);
      const from = L.boardKey(t.due, S.today, wk);
      if (due === undefined || (due || null) === (t.due || null) || (sec ? sec === from : to.dataset.col === from)) return false;
      change([{ task: t, op: 'due', due }], due ? 'Moved to ' + fmt(parse(due), SHORT_DATE) : 'Date cleared');
      return true;
    }, (evt) => {
      // A rail a card is dragged over opens so the drop target is plain to see.
      const key = evt.to && evt.to.dataset.col;
      if (!key || S.over === key) return;
      S.over = rail.has(key) ? key : null;
      grid.style.gridTemplateColumns = L.trackTemplate(lay, S.over);
    }));
  }
  // Columns under 240px show a ... menu instead of the action row (Done stays on the card).
  function markNarrowCols() {
    document.querySelectorAll('#bgrid .col').forEach((c) => c.classList.toggle('narrow', !boardNarrow() && L.actionsCollapsed(c.clientWidth)));
  }
  // On resize: widths follow the window; rails change only when the fit changes.
  if (window.ResizeObserver) new ResizeObserver(() => {
    if (S.view !== 'board' || S.dragging || boardNarrow()) return;
    const v = filtered(), cols = boardCols(v), counts = {};
    cols.forEach((c) => { counts[c.key] = colCount(v, c); });
    const lay = boardLayout(cols, counts);
    if (layKey(lay) !== S.layKey) return render();
    $('bgrid').style.gridTemplateColumns = L.trackTemplate(lay);
    markNarrowCols();
  }).observe($('bgrid'));

  function clock12(h) {
    const hh = Math.floor(h), mm = Math.round((h - hh) * 60);
    const h12 = hh % 12 || 12;
    return { t: `${h12}:${String(mm).padStart(2, '0')}`, ap: hh < 12 || hh === 24 ? 'AM' : 'PM' };
  }

  function nowHour() {
    try {
      const p = new Intl.DateTimeFormat('en-US', { timeZone: S.tz, hour: 'numeric', minute: 'numeric', hour12: false }).formatToParts(new Date());
      const g = (type) => Number(p.find((x) => x.type === type).value);
      return (g('hour') % 24) + g('minute') / 60;
    } catch (_) { const n = new Date(); return n.getHours() + n.getMinutes() / 60; }
  }

  // Schedule: past events muted, current filled with a Now badge, the next one outlined, and a thin Now line.
  // Repainted every minute (see the tick below), so it never needs a refresh.
  function renderSchedule() {
    const cal = (S.data && S.data.calendar) || {};
    const nowH = nowHour();
    const m = L.scheduleModel(cal.today || [], nowH);
    const nowT = clock12(nowH);
    const nowLabel = `${nowT.t} ${nowT.ap}`;
    const rows = m.items.map((e, i) => {
      const s = clock12(e.start_h), en = clock12(e.end_h);
      const cls = ['ev', e.past && 'past', e.current && 'current', e.next && 'next', e.badge && 'long'].filter(Boolean).join(' ');
      const badges = (e.current ? `<span class="st">Now</span>` : '') + (e.next ? `<span class="st">Next · in ${L.fmtMins(e.startsIn)}</span>` : '')
        + (e.badge ? `<span class="st lng">${e.badge}</span>` : '');
      const across = m.line && m.line.kind === 'across' && m.line.index === i
        ? `<i class="nowacross" style="top:${(m.line.frac * 100).toFixed(1)}%" aria-hidden="true"><span>${nowLabel}</span></i>` : '';
      const li = `<li class="${cls}" data-ev="${i}"${e.current ? ' aria-current="time"' : ''}><time>${e.all_day ? 'All day' : `${s.t}<small>${s.ap}</small>`}</time>
        <div class="m" style="border-color:${esc(e.color || '')}"><b>${esc(e.title)}</b>${badges ? `<div class="sts">${badges}</div>` : ''}${e.all_day ? '' : `<span>until ${en.t} ${en.ap}${e.current ? ` · ends in ${L.fmtMins(e.endsIn)}` : ''}</span>`}</div>${across}</li>`;
      return m.line && m.line.kind === 'between' && m.line.index === i ? `<li class="nowline" aria-hidden="true"><span>${nowLabel}</span></li>` + li : li;
    });
    if (m.line && m.line.kind === 'between' && m.line.index === m.items.length) rows.push(`<li class="nowline" aria-hidden="true"><span>${nowLabel}</span></li>`);
    const html = rows.join('');
    if ($('agenda')._h !== html) { $('agenda')._h = html; $('agenda').innerHTML = html; }
    // Phone: bring the current or next event into view once per visit to the Schedule section.
    const focus = m.items.findIndex((e) => e.current) >= 0 ? m.items.findIndex((e) => e.current) : m.items.findIndex((e) => e.next);
    if (S.view !== 'today' || S.tsec !== 'schedule' || !isPhone()) { if (S.tsec !== 'schedule') S.schedFocus = false; return; }
    if (!S.schedFocus && focus >= 0) {
      S.schedFocus = true;
      requestAnimationFrame(() => { const el = $('agenda').querySelector(`[data-ev="${focus}"]`); if (el) el.scrollIntoView({ block: 'center' }); });
    }
  }
  // Every minute, without a refresh. Quiet while the tab is hidden; visibilitychange catches up.
  let lastMinute = -1;
  const schedTick = (force) => {
    if (document.hidden || S.view !== 'today' || !S.data) return;
    const m = Math.floor(nowHour() * 60);
    if (m === lastMinute && !force) return;
    lastMinute = m;
    renderSchedule();
  };
  setInterval(schedTick, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) schedTick(true); });

  // [key, name, short name used when a pill would be cut (narrow phone, large font)]
  const TSECS = [['schedule', 'Schedule'], ['today', 'Due today'], ['overdue', 'Overdue'], ['coming', 'Coming up', 'Next']];
  S.tsec = 'today';
  function renderToday() {
    const v = filtered();
    const m = L.todayModel(v, S.today, filtered(true));
    $('nToday').textContent = m.dueToday.count;
    $('nOver').textContent = m.overdue.count;
    // The highest-impact task stays in its own column, first, with a Start here badge and why.
    const card = (t) => m.start && m.start.task.id === t.id
      ? `<div class="start"><p class="why"><span class="stag">Start here</span> ${esc(m.start.reason)}</p>${cardHTML(t, m.start.tier === 'today')}</div>` : cardHTML(t, true);
    $('todayList').innerHTML = m.dueToday.items.map(card).join('') || '<div class="empty">Nothing due today.</div>';
    $('overList').innerHTML = m.overdue.items.map((t) => (m.start && m.start.task.id === t.id ? card(t) : cardHTML(t))).join('') || '<div class="empty">Nothing overdue.</div>';

    const cal = (S.data && S.data.calendar) || {};
    const evs = cal.today || [];
    renderSchedule();
    const grp = (items, name, hint) => items.length ? `<h3 class="sub">${name} <small>${hint}</small></h3><div class="list">${items.map((t) => cardHTML(t)).join('')}</div>` : '';
    $('comingList').innerHTML = grp(m.coming.tomorrow, 'Tomorrow', fmt(add(S.today, 1), SHORT_DATE)) + grp(m.coming.week, 'This week', colHeaderHint('week')) || '<div class="empty">Nothing coming up.</div>';
    let msg = '';
    const calSet = S.session ? S.session.calendar_configured : S.data ? S.data.calendar_configured : undefined;
    if (calSet === false) msg = 'No calendar set. Add a link in Settings > Calendar.';
    else if (!(S.data && S.data.connected) && !cal.error) msg = S.error ? '' : 'Loading…';
    else if (cal.error) msg = cal.error;
    else if (!evs.length) msg = 'No meetings today.';
    $('agendaNote').textContent = msg;
    // Phone: one section at a time with a pill row.
    const cnt = { schedule: evs.length, today: m.dueToday.count, overdue: m.overdue.count, coming: m.coming.tomorrow.length + m.coming.week.length };
    setPills($('tpick'), TSECS.map(([k, n, sn]) => `<button data-tsec="${k}" aria-pressed="${k === S.tsec}" title="${n}">${sn ? `<span class="tl">${n}</span><span class="ts">${sn}</span>` : n}<b class="num">${cnt[k]}</b></button>`).join(''), 't:' + S.tsec);
    fitPills($('tpick'));
    document.querySelectorAll('#v-today .tcol').forEach((c) => c.classList.toggle('active', c.dataset.tsec === S.tsec));
  }

  // ── Tasks ──────────────────────────────────────────────────────────────────
  // Every open task for the current filters, in sections. Group by and which sections are folded are kept per device.
  const tkGroup = () => L.taskGroup(P);
  const tkClosed = (id) => L.closedList(P.tkClosed).includes(id);
  const tkCards = (tasks) => `<div class="list tkl">${tasks.map((t) => cardHTML(t, false, true, false, true)).join('')}</div>`;
  const tkOverdue = (n) => (n ? ` <span class="od">(${n} overdue)</span>` : '');
  // Tasks > Notebook: subgroups inside a root section; a root with one subgroup lists its cards directly.
  function tkSubs(sec) {
    if (!sec.subs || sec.subs.length < 2) return tkCards(sec.tasks);
    return sec.subs.map((g) => {
      const id = L.subSectionId(sec.key, g.key), shut = tkClosed(id);
      return `<div class="tksub${shut ? '' : ' open'}">
        <h3 class="tkh"><button class="tkt tkst" data-tk="${esc(id)}" aria-expanded="${!shut}"><span class="tkn1">${esc(g.name)}</span><span class="tkc num">${g.count}${tkOverdue(g.overdue)}</span></button></h3>
        ${shut ? '' : tkCards(g.tasks)}
      </div>`;
    }).join('');
  }
  function renderTasks() {
    const group = tkGroup();
    document.querySelectorAll('#tkGroup button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.tkg === group));
    const m = L.tasksModel(S.tasks, S.today, { group, owner: S.owner, nb: S.nb, sub: S.sub, q: S.q, me: ME, hideDone: P.hide });
    $('tkCount').textContent = plural(m.total, 'open task');
    $('tkList').innerHTML = m.sections.map((sec) => {
      const id = L.sectionId(group, sec.key), shut = tkClosed(id);
      const dot = group === 'notebook' ? `<span class="dot" style="background:${esc(sec.color || NB_DEFAULT_COLOR)}"></span>` : group === 'person' ? avatar(sec.name) : '';
      const od = !(group === 'due' && sec.key === 'overdue') ? tkOverdue(sec.overdue) : '';
      return `<section class="tk${shut ? '' : ' open'}${sec.key === 'overdue' && group === 'due' ? ' over' : ''}">
        <h2 class="tkh"><button class="tkt" data-tk="${esc(id)}" aria-expanded="${!shut}">${dot}<span class="tkn1">${esc(sec.name)}</span><span class="tkc num">${sec.count}${od}</span></button></h2>
        ${shut ? '' : group === 'notebook' ? tkSubs(sec) : tkCards(sec.tasks)}
      </section>`;
    }).join('') || `<div class="empty">${S.q.trim() ? 'No task matches that search.' : 'No open tasks for these filters.'}</div>`;
  }
  $('tkSearch').oninput = (e) => { S.q = e.target.value; render(); };
  $('tkGroup').onclick = (e) => { const b = e.target.closest('[data-tkg]'); if (b) { P.tkGroup = b.dataset.tkg; saveP(); render(); } };

  // ── Header, filters, settings status ───────────────────────────────────────
  function fmtClockSec(isoStr) {
    try {
      return new Intl.DateTimeFormat('en-GB', { timeZone: S.tz, hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(isoStr));
    } catch (_) { return ''; }
  }
  function fmtClock(isoStr) {
    try {
      return new Intl.DateTimeFormat('en-GB', { timeZone: S.tz, hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(isoStr));
    } catch (_) { return ''; }
  }

  function renderHeader() {
    const v = filtered();
    $('sub').textContent = fmt(S.today, { weekday: 'long', month: 'long', day: 'numeric' });
    const k = L.kpis(v, S.today, filtered(true));
    const tile = (id, n, label, cls) => `<button class="kpi${cls || ''}" data-kpi="${id}"><b class="num">${n}</b><span>${label}</span></button>`;
    const h = tile('today', k.today, 'Due today') + tile('overdue', k.overdue, 'Overdue', ' r') + tile('week', k.week, 'This week') + tile('unassigned', k.unassigned, 'Unassigned');
    if ($('hkpi')._h !== h) { $('hkpi')._h = h; $('hkpi').innerHTML = h; }
    const d = S.data;
    const connMsg = L.connStatus({ data: d, error: S.error, fmtClock }).text;
    $('refresh').title = 'Refresh · ' + connMsg;
    $('ro').innerHTML = readOnly() ? ' <span class="rotag">READ-ONLY</span>' : '';
    document.body.classList.toggle('ro', readOnly());
    renderSync();
    const b = $('banner');
    b.hidden = !S.error;
    b.textContent = S.error ? `Tasks may be out of date: ${S.error}` : '';

    // Unknown reads "Checking…": nothing here turns negative while the first load is still on its way.
    const rows = L.settingsRows({ data: d, error: S.error, access: S.access, session: S.session, link: S.link, waitedMs: Date.now() - S.t0, fmtClock });
    $('sJoplin').textContent = rows.joplin.note;
    $('sJoplinV').textContent = rows.joplin.value;
    $('sAccess').textContent = rows.access.note;
    $('sAccessV').textContent = rows.access.value;
    $('sAccessOut').hidden = !rows.access.signout;
    $('sCal').textContent = rows.calendar.note;
    $('sCalV').textContent = rows.calendar.value;
    // Signed out or unreachable: one row with the way out (Sign in = a full navigation; Retry = ask again).
    $('sLinkRow').hidden = !rows.link;
    if (rows.link) { $('sLinkMsg').textContent = rows.joplin.value === 'Signed out' ? 'Signed out' : "Can't reach server"; $('sLinkBtn').textContent = rows.link.button; $('sLinkBtn').dataset.act = rows.link.kind === 'signed-out' ? 'signin' : 'retry'; }
  }

  // /api/status: write access and the calendar source in milliseconds, without waiting for Joplin or the feed.
  async function fetchStatus() {
    try {
      const r = await linkFetch('/api/status', { cache: 'no-store' });
      if (!r.ok) return;
      const j = await r.json();
      S.session = j;
      S.access = L.accessFrom(S.access, j);
      renderHeader();
      if (S.data) render();
    } catch (e) { if (e.link) { S.link = e.link; renderHeader(); } /* else offline: keep what we knew */ }
  }

  // ── Assign: picker, single assign, bulk assign ─────────────────────────────
  // pickPerson resolves to a name, or null when cancelled. Used by Assign… and Assign all.
  let pickDone = null, pickSel = '';
  const ADD = '\u0001add';
  // Shared by the picker, Merge and Hide: pills, letter headers, A to Z jump bar, order, search.
  const nameSort = () => P.nsort || 'az';
  const IC_CAL = '<svg class="ic" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>';
  const IC_PEOPLE = '<svg class="ic" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18.5 20a6.5 6.5 0 0 0-3-5.5"/></svg>';
  const IC_CHECK = '<svg class="ic ic-check" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7"/></svg>';
  const IC_EYE_OFF = '<svg class="ic ic-eyeoff" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.9 17.9A10 10 0 0 1 12 20C5 20 1 12 1 12a18 18 0 0 1 5.1-5.9M9.9 4.2A9 9 0 0 1 12 4c7 0 11 8 11 8a18 18 0 0 1-2.2 3.2M1 1l22 22"/></svg>';
  // Initials circle: a stable color per person (hash of the normalized name), neutral dashed for Unassigned.
  const avatar = (name) => name === 'Unassigned' ? '<span class="av un" aria-hidden="true"></span>'
    : `<span class="av av-${L.personHue(name)}" aria-hidden="true">${esc(L.initials(name))}</span>`;
  const nameRow = (n, pressed, mark) => `<button class="pbtn" type="button" data-n="${esc(n.name)}" data-l="${L.letterOf(n.name)}" aria-pressed="${pressed}"${n.hidden ? ' data-hidden="true"' : ''} title="${esc(n.name)}">${avatar(n.name)}${IC_CHECK}${n.hidden ? IC_EYE_OFF : ''}<span class="pn">${esc(n.name)}</span>${mark ? `<span class="mk">${esc(mark)}</span>` : ''}${n.noStats ? '' : `<span class="num">${n.open} · ${n.total}</span>`}</button>`;
  // Pills in order; in A-Z mode a letter header before each new letter.
  function nameListHTML(items, pressedOf, rowFn) {
    const sorted = L.sortNames(items, nameSort());
    const row = rowFn || ((n) => nameRow(n, pressedOf(n)));
    if (nameSort() !== 'az') return sorted.map(row).join('');
    let last = '';
    return sorted.map((n) => { const l = L.letterOf(n.name); const h = l !== last ? `<div class="lh" data-l="${l}" aria-hidden="true">${l}</div>` : ''; last = l; return h + row(n); }).join('');
  }
  const filterNames = (items, q) => { const k = String(q || '').trim().toLowerCase(); return k ? items.filter((i) => i.name.toLowerCase().includes(k)) : items; };
  function paintJump(nav, items) {
    nav.innerHTML = L.jumpBar(items).map((j) => `<button type="button" data-j="${j.letter}" aria-label="Jump to ${j.letter}"${j.has ? '' : ' disabled'}>${j.letter}</button>`).join('');
    nav.hidden = nameSort() !== 'az';
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('.jump button[data-j]');
    if (!b || b.disabled) return;
    const sc = b.closest('.nlwrap').querySelector('.nlscroll');
    const el = [...sc.querySelectorAll('[data-l]')].find((x) => x.dataset.l === b.dataset.j && x.offsetParent);
    if (el) sc.scrollTop += el.getBoundingClientRect().top - sc.getBoundingClientRect().top;
  });
  function paintSortTools() { document.querySelectorAll('.nsort button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.v === nameSort())); }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('.nsort button');
    if (!b) return;
    P.nsort = b.dataset.v; saveP(); paintSortTools();
    if (!$('asheet').hidden) pickDraw();
    if (!$('pplsheet').hidden) paintPeople();
  });

  // Owner stats for every name, me included (only used for the "looks like" check and merge lists).
  const ownerStatsRaw = () => (S.data && S.data.owner_stats) || null;
  const ownerStats = () => L.peopleList(S.tasks, [], [], ownerStatsRaw());
  const statsByNb = () => (S.data && S.data.owner_stats_nb) || {};

  let pickLists = { near: [], restCount: 0, nbs: [] }, pickNames = false, pickSim = null, pickMark = '';
  let pickBrowse = { open: false, nb: '' }, pickRoots = [];
  function pickDraw() {
    const q = $('aSearch').value;
    const nearAll = pickLists.near;
    const me = nearAll.filter((i) => i.name === ME), others = nearAll.filter((i) => i.name !== ME);
    const row = (n) => nameRow(n, n.name === pickSel, pickMark);
    const nearItems = filterNames(others, q);
    let html;
    if (pickNames) html = nearAll.map(row).join('');
    else html = filterNames(me, q).map(row).join('') + nameListHTML(nearItems, (n) => n.name === pickSel);
    $('aList').innerHTML = html || (q.trim() ? '<p class="sample">No match here. Try Everyone else, or type a new name below.</p>' : '');
    // Everyone else: browse by notebook. A search with the browser closed also looks across everyone outside.
    const total = pickLists.restCount;
    $('aMore').hidden = pickNames || total === 0;
    $('aMore').textContent = `Everyone else (${total})…`;
    $('aMore').setAttribute('aria-expanded', pickBrowse.open);
    const showBrowse = !pickNames && pickBrowse.open && total > 0;
    $('aBrowse').hidden = !showBrowse;
    let restItems = [];
    if (showBrowse) {
      const nbRow = `<button class="chip" type="button" data-nb="" aria-pressed="${pickBrowse.nb === ''}">All notebooks</button>` +
        pickLists.nbs.map((n) => `<button class="chip" type="button" data-nb="${esc(n.id)}" aria-pressed="${pickBrowse.nb === n.id}"><span class="dot" style="background:${esc(n.color)}"></span>${esc(n.name)}</button>`).join('');
      $('aNbPills').innerHTML = nbRow;
      restItems = filterNames(L.nbOwners(statsByNb(), pickBrowse.nb, hiddenOwners()), q);
    } else if (!pickNames && q.trim()) {
      restItems = filterNames(pickLists.rest, q);
    }
    $('aRest').innerHTML = restItems.length ? nameListHTML(restItems, (n) => n.name === pickSel) : (showBrowse ? '<p class="sample">No names here.</p>' : '');
    $('aRest').hidden = !restItems.length && !showBrowse;
    $('aJump').hidden = pickNames;
    if (!pickNames) paintJump($('aJump'), [...me, ...nearItems, ...restItems]);
  }
  // names: an exact list (no search, no scoping). scope: the tasks being assigned, to put their notebook's people first.
  function pickPerson({ title, sub, names, noNew, scope, focusNew, mark, extra }) {
    $('ah').textContent = title;
    $('asub').textContent = sub || '';
    $('aNew').value = '';
    $('aSearch').value = '';
    $('aErr').textContent = '';
    $('aSim').hidden = true;
    pickSel = '';
    pickBrowse = { open: false, nb: '' };
    pickNames = !!names;
    pickMark = mark || '';
    $('aExtra').hidden = !extra;
    if (extra) { $('aAdd').textContent = extra.label; $('aAddHint').textContent = extra.hint || ''; }
    $('aNew').parentElement.hidden = !!noNew;
    $('aSearch').hidden = pickNames;
    $('aTools').hidden = pickNames;
    if (names) pickLists = { near: names.map((name) => ({ name, noStats: true })), restCount: 0, nbs: [], rest: [] };
    else {
      pickRoots = [...new Set((scope || []).map((t) => t.notebook_id))];
      const g = L.pickerGroups(statsByNb(), pickRoots, ME, hiddenOwners());
      pickLists = { near: g.near, rest: g.rest, restCount: g.restCount, nbs: L.browseNotebooks(statsByNb(), (S.data && S.data.notebooks) || {}, pickRoots, hiddenOwners()) };
    }
    paintSortTools();
    pickDraw();
    $('adone').disabled = true;
    $('asheet').hidden = false;
    $('aNew').blur();
    if (focusNew) $('aNew').focus();
    else if (!names && isPhone()) $('aSearch').focus();
    return new Promise((resolve) => { pickDone = resolve; });
  }
  function closePick(v) { $('asheet').hidden = true; const r = pickDone; pickDone = null; if (r) r(v); }
  const pickChoice = () => ($('aNew').value.trim() ? $('aNew').value : pickSel);
  // Typing a new name: say what is wrong only when it is wrong, and warn about look-alikes as it is typed.
  function pickRefresh() {
    $('asheet').querySelectorAll('.pbtn').forEach((b) => b.setAttribute('aria-pressed', !$('aNew').value.trim() && b.dataset.n === pickSel));
    const typed = $('aNew').value.trim();
    $('adone').disabled = !pickChoice().trim();
    $('aErr').textContent = '';
    $('aSim').hidden = true;
    if (!typed) return;
    const c = L.checkOwnerName(typed);
    if (!c.ok) { $('aErr').textContent = c.error; $('adone').disabled = true; return; }
    if (!pickNames) { const sims = L.similarOwners(c.name, ownerStats()); if (sims.length) showSimilar(c.name, sims); }
  }
  $('asheet').addEventListener('click', (e) => {
    const b = e.target.closest('#aList .pbtn, #aRest .pbtn');
    if (b) {
      pickSel = b.dataset.n; $('aNew').value = ''; pickRefresh();
      $('asheet').querySelectorAll('.pbtn').forEach((x) => x.setAttribute('aria-pressed', x.dataset.n === pickSel));
    }
    const nb = e.target.closest('#aNbPills [data-nb]');
    if (nb) { pickBrowse.nb = nb.dataset.nb; pickDraw(); }
    if (e.target === $('asheet')) closePick(null);
  });
  $('aAdd').onclick = () => closePick(ADD);
  $('aMore').onclick = () => { pickBrowse.open = !pickBrowse.open; pickDraw(); };
  $('aSearch').oninput = pickDraw;
  $('aNew').oninput = pickRefresh;
  $('aNew').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); if (!$('adone').disabled) $('adone').click(); } });
  $('acancel').onclick = () => closePick(null);

  // A typed name that looks like someone we already have: a warning with choices, never a block.
  function showSimilar(name, sims) {
    const tasks = (n) => plural(n.total, 'task');
    pickSim = { name, sims };
    $('aSim').innerHTML = `<p><b>${esc(name)}</b> looks like ${sims.slice(0, 3).map((x) => `<b>${esc(x.name)}</b> (${tasks(x)})`).join(', ')}.</p>
      ${sims.slice(0, 3).map((x, i) => `<button class="chip" type="button" data-sim="use" data-i="${i}">Use ${esc(x.name)}</button>`).join('')}
      <button class="chip" type="button" data-sim="anyway">Use ${esc(name)} anyway</button>
      ${canWrite() ? '<button class="chip" type="button" data-sim="merge">Merge…</button>' : ''}`;
    $('aSim').hidden = false;
  }
  $('aSim').onclick = (e) => {
    const b = e.target.closest('[data-sim]');
    if (!b || !pickSim) return;
    const { name, sims } = pickSim;
    if (b.dataset.sim === 'use') closePick(sims[+b.dataset.i].name);
    else if (b.dataset.sim === 'anyway') closePick(name);
    else { closePick(null); openMergeFlow({ ticked: [name, ...sims.map((x) => x.name)], scopeNb: S.nb }); }
  };
  $('adone').onclick = () => {
    const c = L.checkOwnerName(pickChoice());
    if (!c.ok) { $('aErr').textContent = c.error; return; }
    closePick(c.name);
  };

  // Assign… on an unassigned task, Reassign… on an owned one. A shared owner asks which name to replace.
  async function ownerOne(t) {
    const kind = L.ownerAction(t);
    if (!kind) return;
    let mode = 'set', old;
    if (kind === 'reassign' && t.owners.length > 1) {
      const c = await pickPerson({ ...L.reassignStep1(t), sub: t.title, noNew: true });
      if (!c) return;
      if (c === ADD) mode = 'add'; else { mode = 'replace'; old = c; }
    }
    const title = L.reassignTitle(t, mode, old);
    const name = await pickPerson({ title, sub: t.title, scope: [t], focusNew: mode === 'add' });
    if (!name) return;
    change([{ task: t, op: 'owner', owner: name, mode, old }], mode === 'add' ? 'Added ' + name : (kind === 'assign' ? 'Assigned to ' : 'Reassigned to ') + name);
  }

  // A confirm sheet that runs in three steps: confirm, progress, result. With keepOpen the sheet stays
  // up after Confirm so progress and the result can be seen; Done (or Cancel before) closes it.
  let confirmResolve = null, confirmKeep = false, confirmPhase = 'ask';
  function openConfirm({ title, bodyHTML, okLabel, keepOpen }) {
    $('ch').textContent = title;
    $('cbody').innerHTML = bodyHTML;
    $('cok').textContent = okLabel;
    $('cok').disabled = false; $('ccancel').hidden = false;
    confirmKeep = !!keepOpen; confirmPhase = 'ask';
    $('csheet').hidden = false;
    return new Promise((resolve) => { confirmResolve = resolve; });
  }
  const confirmProgress = (html) => { $('cbody').innerHTML = html; $('cok').disabled = true; $('ccancel').hidden = true; confirmPhase = 'busy'; };
  const confirmResult = (html) => { $('cbody').innerHTML = html; $('cok').textContent = 'Done'; $('cok').disabled = false; $('ccancel').hidden = true; confirmPhase = 'done'; };
  function closeConfirm(v) { $('csheet').hidden = true; $('cbody').onchange = null; const r = confirmResolve; confirmResolve = null; if (r) r(v); }
  $('cok').onclick = () => {
    if (confirmKeep && confirmPhase === 'ask') {
      confirmPhase = 'busy'; $('cok').disabled = true; $('ccancel').hidden = true;
      const r = confirmResolve; confirmResolve = null; if (r) r(true);
    } else closeConfirm(true);
  };
  $('ccancel').onclick = () => closeConfirm(false);

  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

  // One path for "Assign all shown" and for a selection: pick, preview, confirm, write one note at a time.
  async function runBulkOwner({ tasks, reassign, native, pickTitle, verb }) {
    if (Q.size()) return note('Wait a few seconds: changes are still saving');
    if (!tasks.length) return;
    const name = await pickPerson({ title: pickTitle, sub: plural(tasks.length, 'task'), scope: tasks });
    if (!name) return;
    let plan;
    try { plan = await apiJson('/api/owners/plan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(L.bulkPayload(tasks, name)) }); }
    catch (e) { return note('Could not prepare: ' + e.message); }
    const notes = plan.notes.map((n) => `<li>${esc(n.title)} <span class="num">× ${n.count}</span></li>`).join('');
    const ex = plan.examples.map((x) => `<div class="exl"><del>${esc(x.old)}</del><ins>${esc(x.new)}</ins></div>`).join('');
    const swaps = reassign.slice(0, 5).map((r) => `<li>${esc(r.task.title)}<br><span class="sample">${esc(r.from.join(' & '))} → ${esc(name)}</span></li>`).join('');
    // Lines that count as Unassigned but carry some other text ("Speaker 2", "Not identified"): shown as
    // written, grouped, each with a tick. An unticked line is left exactly as it is.
    const phHTML = (plan.placeholders || []).map((g, gi) => `<div class="phg">
        <label class="phh"><input type="checkbox" data-xg="${gi}" checked> <b>${esc(g.label)}</b> <span class="num">${plural(g.lines.length, 'line')}</span></label>
        <details><summary>Show lines</summary><ul class="phl">${g.lines.map((l) => `<li><label><input type="checkbox" data-xk="${esc(l.key)}" data-g="${gi}" checked> <span>${esc(l.text)}<br><span class="sample">${esc(l.note)}</span></span></label></li>`).join('')}</ul></details>
      </div>`).join('');
    const okText = (n) => `${verb === 'Assign all shown' ? 'Assign' : verb} ${plural(n, 'task')}`;
    const asked = openConfirm({
      keepOpen: true,
      title: verb + (verb === 'Assign all shown' ? '' : ' ' + plural(plan.lines, 'task')),
      okLabel: okText(plan.lines),
      bodyHTML: `<p><b class="num" id="bxLines">${plan.lines}</b> task${plan.lines === 1 ? '' : 's'} in <b class="num" id="bxNotes">${plan.notes.length}</b> note${plan.notes.length === 1 ? '' : 's'} will get <b>Owner: ${esc(plan.owner)}</b>. Nothing is written until you confirm.</p>
        ${plan.reassigned ? `<p><b class="num">${plan.assigned}</b> assigned, <b class="num">${plan.reassigned}</b> reassigned. A reassigned task loses its current owner.</p>` : ''}
        ${phHTML ? `<h3 class="sub">Owner text that will be overwritten</h3><p class="sample">These lines count as Unassigned. Untick a line to leave its owner as it is.</p>${phHTML}` : ''}
        ${swaps ? `<h3 class="sub">Owners that will be replaced</h3><ul class="nlist">${swaps}</ul>${reassign.length > 5 ? `<p class="sample">and ${reassign.length - 5} more</p>` : ''}` : ''}
        <h3 class="sub">Notes that will change</h3><ul class="nlist">${notes}</ul>
        ${ex ? `<h3 class="sub">Examples</h3>${ex}` : ''}
        ${plan.skipped.length || native ? `<p class="sample">${plan.skipped.length + native} to-do note${plan.skipped.length + native === 1 ? '' : 's'} cannot take an owner and will not change.</p>` : ''}`,
    });
    // Unticked lines, kept up to date as boxes change: the counts and the button follow.
    let left = new Set();
    const body = $('cbody');
    const sync = () => {
      left = new Set([...body.querySelectorAll('[data-xk]')].filter((x) => !x.checked).map((x) => x.dataset.xk));
      body.querySelectorAll('[data-xg]').forEach((g) => {
        const boxes = [...body.querySelectorAll(`[data-xk][data-g="${g.dataset.xg}"]`)];
        g.checked = boxes.every((x) => x.checked);
        g.indeterminate = !g.checked && boxes.some((x) => x.checked);
      });
      const r = L.bulkRemaining(plan, left);
      $('bxLines').textContent = r.lines;
      $('bxNotes').textContent = r.notes.length;
      $('cok').textContent = okText(r.lines);
      $('cok').disabled = r.lines === 0;
    };
    body.onchange = (e) => {
      if (e.target.dataset.xg != null) body.querySelectorAll(`[data-xk][data-g="${e.target.dataset.xg}"]`).forEach((x) => { x.checked = e.target.checked; });
      sync();
    };
    const ok = await asked;
    body.onchange = null;
    if (!ok) return;
    const writing = L.bulkRemaining(plan, left).notes;
    const written = tasks.filter((t) => !left.has(L.lineKey(t)));
    let changed = 0;
    const skipped = [], doneNotes = new Set();
    let failed = '';
    for (let i = 0; i < writing.length; i++) {
      const n = writing[i];
      confirmProgress(`<p>Updating note ${i + 1} of ${writing.length}: ${esc(n.title)}</p><progress max="${writing.length}" value="${i}"></progress>`);
      try {
        const r = await apiJson('/api/owners/apply', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ plan_id: plan.plan_id, note_id: n.note_id, exclude: [...left] }) });
        changed += r.changed;
        doneNotes.add(n.note_id);
        r.skipped.forEach((x) => skipped.push({ note: n.title, ...x }));
      } catch (e) { failed = `Stopped at "${n.title}": ${e.message}`; break; }
    }
    confirmResult(`<p><b class="num">${changed}</b> task${changed === 1 ? '' : 's'} now owned by <b>${esc(plan.owner)}</b>.${left.size ? ` ${plural(left.size, 'line')} left as they were.` : ''}</p>
      ${failed ? `<div class="apwarn">${esc(failed)}</div>` : ''}
      ${skipped.length ? `<h3 class="sub">Skipped (${skipped.length})</h3><ul class="nlist">${skipped.map((x) => `<li>${esc(x.note)}: ${esc(x.text)}<br><span class="sample">${esc(x.reason)}</span></li>`).join('')}</ul>` : ''}`);
    L.applyBulkLocal(S.tasks, written, doneNotes, new Set(skipped.map((x) => x.text)), plan.owner);
    await new Promise((resolve) => { confirmResolve = resolve; });
    exitSelect();
    load(true);
  }
  function bulkAssign() {
    const { tasks, native } = L.bulkTargets(visible());
    return runBulkOwner({ tasks, reassign: [], native, pickTitle: 'Assign all shown to…', verb: 'Assign all shown' });
  }
  $('bulkAssign').onclick = () => bulkAssign().catch((e) => note('Could not start: ' + e.message));

  const hiddenOwners = () => (S.data && S.data.hidden_owners) || [];

  function renderFilters() {
    const chips = L.ownerChips(open(filtered(true)), { me: ME, hidden: hiddenOwners(), selected: S.owner });
    const cnt = (n) => ` <span class="num" style="opacity:.7">${n}</span>`;
    const chip = (name, n, cls) => `<button class="chip${cls || ''}" data-owner="${esc(name)}" aria-pressed="${S.owner === name}">${avatar(name)}${esc(name)}${cnt(n)}</button>`;
    // Order: Everyone, Jason, Unassigned, top 8 others, More…
    $('owners').innerHTML =
      `<button class="chip" data-owner="*" aria-pressed="${!S.owner}">Everyone${cnt(chips.everyone)}</button>` +
      chip(ME, chips.me, ' me') +
      chip('Unassigned', chips.unassigned) +
      chips.shown.map((x) => chip(x.name, x.count)).join('') +
      (chips.more.length ? `<select class="osel" id="moreOwner" aria-label="More people"><option value="">More…</option>${chips.more.map((x) => `<option value="${esc(x.name)}">${esc(x.name)} (${x.count})</option>`).join('')}</select>` : '');
    const nbs = Object.entries((S.data && S.data.notebooks) || {}).filter(([, n]) => n.enabled).sort((a, b) => a[1].name.localeCompare(b[1].name));
    $('clients').innerHTML = `<button class="chip" data-nb="" aria-pressed="${!S.nb}">All</button>` +
      nbs.map(([id, n]) => `<button class="chip" data-nb="${esc(id)}" aria-pressed="${S.nb === id}"><span class="dot" style="background:${esc(n.color)}"></span>${esc(n.name)}</button>`).join('');
    const opt = (v, label, n) => `<option value="${esc(v)}" ${(v === '*' ? !S.owner : S.owner === v) ? 'selected' : ''}>${esc(label)} (${n})</option>`;
    $('mOwner').innerHTML = opt('*', 'Everyone', chips.everyone) + opt(ME, ME, chips.me) + opt('Unassigned', 'Unassigned', chips.unassigned) +
      chips.shown.concat(chips.more).map((x) => opt(x.name, x.name, x.count)).join('');
    renderOwnerLine();
    $('mNb').innerHTML = `<option value="">All notebooks</option>` +
      nbs.map(([id, n]) => `<option value="${esc(id)}" ${S.nb === id ? 'selected' : ''}>${esc(n.name)}</option>`).join('');
    const cur = S.nb && S.data.notebooks[S.nb];
    $('mNb').style.boxShadow = cur ? `inset 4px 0 0 ${cur.color}` : '';
    // Second row: the picked root's sub-notebooks with open tasks for the person filter.
    const subs = L.subChips(S.tasks, S.nb, S.owner, S.sub);
    $('subnbs').hidden = !subs.length;
    $('subnbs').setAttribute('aria-label', cur ? `Sub-notebooks of ${cur.name}` : 'Sub-notebooks');
    $('subnbs').innerHTML = subs.length ? `<button class="chip" data-sub="" aria-pressed="${!S.sub}">All of ${esc(cur ? cur.name : 'this notebook')}</button>` +
      subs.map((c) => `<button class="chip" data-sub="${esc(c.id)}" aria-pressed="${S.sub === c.id}">${esc(c.label)}${cnt(c.count)}</button>`).join('') : '';
  }

  // "Katie Pitz · 8 open, 2 overdue" above Today and Board when a person is selected.
  function renderOwnerLine() {
    const el = $('ohdr');
    const person = S.owner && S.owner !== 'Unassigned';
    const cleanup = S.owner === 'Unassigned';
    const today = S.view === 'today';
    el.hidden = !(person || cleanup || today);
    const all = filtered(true);
    const sum = S.owner ? L.ownerSummary(all, S.owner, S.today)
      : { open: open(all).length, overdue: open(all).filter((t) => bucketOf(t) === 'overdue').length };
    const hr = Math.floor(nowHour());
    const greeting = hr < 12 ? 'Good morning' : hr < 18 ? 'Good afternoon' : 'Good evening';
    $('ohtxt').textContent = today ? L.summaryLine(greeting, ME, S.owner, sum) + (cleanup ? ' · need an owner' : '')
      : S.owner ? L.ownerLine(S.owner, sum) + (cleanup ? ' · need an owner' : '') : '';
    const bb = L.bulkButton(visible());
    $('bulkAssign').hidden = !(cleanup && canWrite());
    $('bulkAssign').disabled = bb.disabled;
    $('bulkAssign').textContent = bb.label;
  }

  // Never scrolls the page: the scroll position is put back after every redraw.
  function render() {
    // Never redraw under a finger: a card swipe (S.touching) or a drag waits, and draws on release.
    if (S.dragging || cardGesture()) { S.dirty = true; return; }
    S.dirty = false;
    if (S.sub && !(S.nb && S.tasks.some((t) => t.notebook_id === S.nb && (t.notebook_path_ids || []).includes(S.sub)))) S.sub = null;
    const y = window.scrollY;
    renderHeader();
    renderFilters();
    renderSelect();
    if (S.view === 'today') renderToday();
    else if (S.view === 'board') renderBoard();
    else renderTasks();
    if (window.scrollY !== y) window.scrollTo(0, y);
  }

  // ⋯ on the phone filter row holds Select
  $('barMore').onclick = (e) => {
    e.stopPropagation();
    menu.innerHTML = `<button data-k="sel" role="menuitem">${S.selecting ? 'Done selecting' : 'Select tasks'}</button>`;
    menu.style.display = 'block';
    placeMenu($('barMore'));
    menu.onclick = () => { menu.style.display = 'none'; toggleSelect(); };
  };
  // Keyboard: the sheet follows the visible height, and a focused input is scrolled into view.
  if (window.visualViewport) {
    const vv = () => document.documentElement.style.setProperty('--vvh', Math.round(window.visualViewport.height) + 'px');
    window.visualViewport.addEventListener('resize', vv); vv();
  }
  document.addEventListener('focusin', (e) => {
    if (e.target.closest('.sheet') && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) setTimeout(() => e.target.scrollIntoView({ block: 'center', behavior: 'smooth' }), 250);
  });

  // ── Tabs ───────────────────────────────────────────────────────────────────
  function showView(v) {
    S.view = v;
    document.body.dataset.view = v;
    document.title = `${BR.title} · ${VIEW_NAME[v]}`;
    VIEWS.forEach((x) => {
      $('v-' + x).style.display = x === v ? 'block' : 'none';
      $('t-' + x).setAttribute('aria-selected', x === v);
      $('s-' + x).setAttribute('aria-selected', x === v);
      $('b-' + x).setAttribute('aria-selected', x === v);
    });
    try { if (location.hash.slice(1) !== v) history.replaceState(null, '', '#' + v); } catch (_) { /* file: URLs */ }
    render();
  }
  function openTab(v) {
    if (v === 'board' && S.view !== 'board') { S.wk = monday(S.today); S.mbucket = null; }
    showView(v);
  }
  VIEWS.forEach((x) => { $('t-' + x).onclick = () => openTab(x); $('s-' + x).onclick = () => openTab(x); $('b-' + x).onclick = () => openTab(x); });
  const fromHash = () => L.viewFromHash(location.hash);  // #plan was merged into Board, #people became Tasks
  addEventListener('hashchange', () => {
  const v = fromHash();
  if (v !== S.view) openTab(v);
  else if (location.hash.slice(1) !== v) history.replaceState(null, '', '#' + v);   // #people to #tasks
});

  // ── Select mode ────────────────────────────────────────────────────────────
  const selected = () => S.tasks.filter((t) => S.sel.has(t.id) && !t.done);
  function exitSelect() { S.selecting = false; S.sel = new Set(); render(); }
  function toggleSelect() { if (S.selecting) exitSelect(); else if (canWrite()) { S.selecting = true; S.sel = new Set(); hideMenu(); render(); } }
  function renderSelect() {
    const on = S.selecting;
    if (on) S.sel = new Set(L.pruneSelection(S.sel, visible()));
    document.body.classList.toggle('selecting', on);
    $('selBtn').hidden = !canWrite();
    $('barMore').hidden = !canWrite();
    $('selBtn').setAttribute('aria-pressed', on);
    $('selBtn').textContent = on ? 'Done selecting' : 'Select';
    $('selbar').hidden = !on;
    if (!on) return;
    const plan = L.selectionPlan(selected());
    const n = S.sel.size;
    $('selN').textContent = `${n} selected`;
    $('selOwner').textContent = plan.action === 'reassign' ? 'Reassign to…' : 'Assign to…';
    $('selOwner').disabled = !plan.action;
    $('selDefer').disabled = !n; $('selDone').disabled = !n; $('selClear').disabled = false;
  }
  async function selOwner() {
    const plan = L.selectionPlan(selected());
    if (!plan.action) return;
    const tasks = plan.assign.concat(plan.reassign.map((r) => r.task));
    runBulkOwner({ tasks, reassign: plan.reassign, native: plan.native, pickTitle: plan.action === 'reassign' ? 'Reassign to…' : 'Assign to…', verb: plan.action === 'reassign' ? 'Reassign' : 'Assign' });
  }
  async function deferTasks(list, due, label) {
    if (list.length > 1) {
      const q = due ? `Move ${plural(list.length, 'task')} to ${fmt(parse(due), SHORT_DATE)}?` : `Clear the date on ${plural(list.length, 'task')}?`;
      if (!(await openConfirm({ title: 'Defer', okLabel: due ? 'Move' : 'Clear date', bodyHTML: `<p>${q}</p>` }))) return;
    }
    change(list.map((task) => ({ task, op: 'due', due })), list.length > 1 ? `${plural(list.length, 'task')} moved` : label);
    if (S.selecting) exitSelect();
  }
  async function selDone() {
    const list = selected();
    if (!list.length) return;
    if (!(await openConfirm({ title: 'Done', okLabel: 'Mark done', bodyHTML: `<p>Mark ${plural(list.length, 'task')} done?</p>` }))) return;
    change(list.map((task) => ({ task, op: 'done' })), `${plural(list.length, 'task')} done`);
    exitSelect();
  }
  $('selBtn').onclick = toggleSelect;
  $('selOwner').onclick = selOwner;
  $('selDefer').onclick = (e) => { e.stopPropagation(); openMenu(selected(), e.currentTarget, true); };
  $('selDone').onclick = selDone;
  $('selClear').onclick = () => { if (S.sel.size) { S.sel = new Set(); render(); } else exitSelect(); };
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !S.selecting) return;
    if (!$('csheet').hidden || !$('asheet').hidden || menu.style.display === 'block') return;
    exitSelect();
  });

  // ── Open in Joplin ─────────────────────────────────────────────────────────
  // Desktop: hand the joplin:// link to the OS. Phone: a read-only look at the note, task line marked.
  const joplinLink = (id) => `joplin://x-callback-url/openNote?id=${encodeURIComponent(id)}`;
  let nsLink = '';
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* needs https: fall back */ }
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_) { /* blocked */ }
    ta.remove();
    return ok;
  }
  async function openInJoplin(t) {
    if (!t.note_id) return;
    nsLink = joplinLink(t.note_id);
    if (!isPhone()) {
      const a = document.createElement('a');
      a.href = nsLink; a.rel = 'noopener';
      document.body.appendChild(a); a.click(); a.remove();
      return;
    }
    $('nsTitle').textContent = t.notebook_name ? `${t.notebook_name}` : 'Note';
    $('nsBody').textContent = 'Loading…';
    $('nsheet').hidden = false;
    try {
      const r = await fetch(`/api/note/${encodeURIComponent(t.note_id)}?tid=${encodeURIComponent(t.id)}&text=${encodeURIComponent(t.text || '')}`, { cache: 'no-store' });
      const j = await r.json();
      if (!r.ok || !j.ok) throw new Error(j.error || 'HTTP ' + r.status);
      nsLink = j.link;
      $('nsTitle').textContent = j.title || 'Untitled';
      const body = $('nsBody');
      body.textContent = '';
      j.body.split('\n').forEach((ln, i) => {
        const row = document.createElement('div');
        row.className = 'nl' + (j.line === i + 1 ? ' hl' : '');
        row.textContent = ln || ' ';
        body.appendChild(row);
      });
      if (j.truncated) { const m = document.createElement('p'); m.className = 'sample'; m.textContent = 'Note is long: showing the first part.'; body.appendChild(m); }
      const hl = body.querySelector('.hl');
      if (hl) hl.scrollIntoView({ block: 'center' });
    } catch (e) {
      $('nsBody').textContent = 'Could not load the note: ' + e.message;
    }
  }
  $('nsClose').onclick = () => { $('nsheet').hidden = true; };
  $('nsheet').addEventListener('click', (e) => { if (e.target === $('nsheet')) $('nsheet').hidden = true; });
  $('nsCopy').onclick = async () => note((await copyText(nsLink)) ? 'Joplin link copied' : 'Could not copy the link');

  // ── Defer menu ─────────────────────────────────────────────────────────────
  const menu = $('menu');
  const hideMenu = () => { menu.style.display = 'none'; };
  function openMenu(list, btn, up) {
    const opts = [['+1 day', add(S.today, 1)], ['+2 days', add(S.today, 2)], ['Next Monday', L.nextMonday(S.today)],
      ['1st of next month', L.firstOfNextMonth(S.today)], ['Someday (no date)', null]];
    menu.innerHTML = opts.map(([l], i) => `<button data-i="${i}" role="menuitem">${l}</button>`).join('') +
      '<label class="sample" style="display:block;padding:6px 12px">Pick a date<input type="date" id="pick"></label>';
    menu.style.display = 'block';
    placeMenu(btn);
    menu.onclick = (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      const d = opts[b.dataset.i][1];
      menu.style.display = 'none';
      deferTasks(list, d ? iso(d) : null, b.textContent);
    };
    $('pick').onchange = (e) => {
      if (!e.target.value) return;
      menu.style.display = 'none';
      deferTasks(list, e.target.value, e.target.value);
    };
  }

  // Menus open beside their button, never over it (Logic.menuPlace), clear of the bottom nav and the Undo button.
  function placeMenu(btn) {
    menu.style.maxHeight = '';
    const vv = window.visualViewport;
    const nav = isPhone() ? $('bnav').getBoundingClientRect().height : 0;
    const undo = $('toast').style.display === 'flex' ? 64 : 0;
    const p = L.menuPlace(btn.getBoundingClientRect(), { width: menu.offsetWidth, height: menu.offsetHeight },
      { w: innerWidth, h: vv ? vv.height : innerHeight, top: 8, bottom: nav + undo + 8 });
    menu.style.left = p.left + 'px';
    menu.style.top = p.top + 'px';
    menu.style.maxHeight = p.maxHeight == null ? '' : p.maxHeight + 'px';
  }

  // The ⋯ menu. Where the card shows its icon row (+1, date, person) the menu holds the rest; on a narrow
  // desktop column it holds every action. Read-only: only Open in Joplin.
  function openActions(t, btn) {
    const kind = L.ownerAction(t);
    const row = btn.closest('.cacts'), rowShown = !!(row && row.querySelector('[data-act=d1]').offsetParent);
    const ownerItem = kind ? [['owner', kind === 'assign' ? 'Assign…' : 'Reassign…']] : [];
    const items = !canWrite() ? [['open', 'Open in Joplin']]
      : rowShown ? [['mon', 'Next Monday'], ['more', 'Defer…'], ['open', 'Open in Joplin']]
        : [['d1', '+1 day'], ['mon', 'Next Monday'], ['more', 'Defer…']].concat(ownerItem, [['open', 'Open in Joplin']]);
    menu.innerHTML = items.map(([k, l]) => `<button data-k="${k}" role="menuitem">${l}</button>`).join('');
    menu.style.display = 'block';
    placeMenu(btn);
    menu.onclick = (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      menu.style.display = 'none';
      const k = b.dataset.k;
      if (k === 'd1') { const from = t.due && diffDays(S.today, parse(t.due)) > 0 ? parse(t.due) : S.today; change([{ task: t, op: 'due', due: iso(add(from, 1)) }], '+1 day'); }
      else if (k === 'mon') change([{ task: t, op: 'due', due: iso(L.nextMonday(S.today)) }], 'Monday');
      else if (k === 'more') openMenu([t], btn);
      else if (k === 'owner') ownerOne(t);
      else openInJoplin(t);
    };
  }

  // ── Date sheet: quick picks and the phone's own date picker ────────────────
  let dTask = null;
  function openDateSheet(t) {
    if (!canWrite()) return note('Read-only: log in to edit', true);
    dTask = t;
    $('dtask').textContent = t.title.replace(/[*_`]/g, '');
    $('dcur').textContent = t.due ? 'Due ' + fmt(parse(t.due), SHORT_DATE) : 'No date now';
    $('dquick').innerHTML = L.quickDates(S.today).map((q) => `<button class="chip" type="button" data-dq="${q.iso || ''}" data-label="${esc(q.label)}">${esc(q.label)}${q.iso ? ` <small>${esc(fmt(parse(q.iso), SHORT_DATE))}</small>` : ''}</button>`).join('');
    $('dpick').value = t.due || '';
    $('dsheet').hidden = false;
  }
  const closeDate = () => { $('dsheet').hidden = true; };
  function setDue(due, label) {
    const t = dTask;
    closeDate();
    if (!t) return;
    if ((t.due || null) === due) return note(due ? `Already due ${fmt(parse(due), SHORT_DATE)}` : 'Already no date');
    change([{ task: t, op: 'due', due }], label);
  }
  $('dquick').onclick = (e) => { const b = e.target.closest('[data-dq]'); if (b) setDue(b.dataset.dq || null, b.dataset.label); };
  $('dpick').onchange = (e) => { if (e.target.value) setDue(e.target.value, fmt(parse(e.target.value), SHORT_DATE)); };
  $('dcancel').onclick = closeDate;
  $('dsheet').addEventListener('click', (e) => { if (e.target === $('dsheet')) closeDate(); });

  // ── Ghost-tap guard for every popup (menu, Settings, every sheet) ──────────
  // A popup opened by a tap ignores the rest of that touch: a click inside it counts only when its press
  // started Logic.TAP_GUARD_MS after the popup opened. Also locks the page behind Settings and sheets.
  let lastDown = null;
  document.addEventListener('pointerdown', () => { lastDown = performance.now(); }, true);
  const popupOpen = (el) => (el.classList.contains('sheetwrap') ? !el.hidden : el.style.display === 'block');
  const POPUPS = [menu, $('spop'), $('set'), ...document.querySelectorAll('.sheetwrap')];
  const watchPopups = new MutationObserver(() => {
    POPUPS.forEach((el) => {
      const o = popupOpen(el);
      if (o && !el._open) el._openedAt = performance.now();
      el._open = o;
    });
    const lock = POPUPS.some((el) => el !== menu && el !== $('spop') && el._open) && isPhone();
    document.documentElement.classList.toggle('locked', lock);
  });
  POPUPS.forEach((el) => watchPopups.observe(el, { attributes: true, attributeFilter: ['hidden', 'style'] }));
  document.addEventListener('click', (e) => {
    const p = e.target.closest && e.target.closest('#menu,#spop,#set,.sheetwrap');
    if (!p || !p._open) return;
    if (!L.tapAllowed({ openedAt: p._openedAt, downAt: lastDown, keyboard: e.detail === 0 })) { e.stopImmediatePropagation(); e.preventDefault(); }
  }, true);

  // ── Long press on a card icon: show its label, and the press does nothing else ──
  let tipTimer = 0, tipShownFor = null;
  document.addEventListener('pointerdown', (e) => {
    const b = e.target.closest && e.target.closest('[data-tip]');
    clearTimeout(tipTimer); tipShownFor = null;
    if (!b || e.pointerType !== 'touch') return;
    tipTimer = setTimeout(() => { tipShownFor = b; showTip(b); }, 500);
  }, true);
  ['pointerup', 'pointercancel'].forEach((type) => document.addEventListener(type, () => clearTimeout(tipTimer), true));
  document.addEventListener('click', (e) => {
    if (tipShownFor && e.target.closest && e.target.closest('[data-tip]') === tipShownFor) { e.stopImmediatePropagation(); e.preventDefault(); }
    tipShownFor = null;
  }, true);
  document.addEventListener('contextmenu', (e) => { if (e.target.closest && e.target.closest('[data-tip]')) e.preventDefault(); });
  let tipHide = 0;
  function showTip(b) {
    const tip = $('tip'), r = b.getBoundingClientRect();
    tip.textContent = b.dataset.tip;
    tip.hidden = false;
    tip.style.left = Math.max(8, Math.min(r.left + r.width / 2 - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 8)) + 'px';
    tip.style.top = Math.max(8, r.top - tip.offsetHeight - 8) + 'px';
    clearTimeout(tipHide);
    tipHide = setTimeout(() => { tip.hidden = true; }, 1500);
  }

  // ── Clicks ─────────────────────────────────────────────────────────────────
  document.addEventListener('click', (e) => {
    if (!menu.contains(e.target) && !e.target.closest('[data-act=more],[data-act=dots],#selDefer')) menu.style.display = 'none';
    if (S.selecting) {
      const c = e.target.closest('.card');
      if (c && !e.target.closest('a') && c.closest('#v-' + S.view)) {
        const id = c.dataset.id, t = S.tasks.find((x) => x.id === id);
        if (t && !t.done) { if (S.sel.has(id)) S.sel.delete(id); else S.sel.add(id); render(); }
        return;
      }
    }
    if (!e.target.closest('#set,#gear')) { $('set').style.display = 'none'; $('gear').setAttribute('aria-expanded', 'false'); }
    const tk = e.target.closest('[data-tk]');
    if (tk) { P.tkClosed = L.toggleClosed(P.tkClosed, tk.dataset.tk); saveP(); return render(); }
    const rl = e.target.closest('[data-rail]');
    if (rl) { S.expanded.add(rl.dataset.rail); return render(); }
    const bk = e.target.closest('[data-bk]');
    if (bk) { S.mbucket = bk.dataset.bk; return render(); }
    const gt = e.target.closest('[data-goto]');
    if (gt) return openTab(gt.dataset.goto);
    const bp = e.target.closest('[data-bpref]');
    if (bp) {
      const k = bp.dataset.bpref;
      Object.assign(P, L.toggleBoardPref(P, k));
      saveP();
      return render();
    }
    if (e.target.closest('#pfilt')) return openFSheet();
    const kp = e.target.closest('[data-kpi]');
    if (kp) {
      const id = kp.dataset.kpi, tg = L.kpiTarget(S.view, id);
      if (tg.kind === 'scroll') {   // Today: go to that column, no tab change
        S.tsec = tg.section; render();
        const el = $('sec-' + tg.section);
        el.scrollIntoView({ behavior: 'smooth', block: 'start', inline: 'nearest' });
        el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1200);
        return;
      }
      if (tg.owner) S.owner = tg.owner;
      if (tg.overdueOn) { P.bdOverdue = true; saveP(); }
      openTab('board');
      S.mbucket = tg.bucket;
      return render();
    }
    const ts = e.target.closest('[data-tsec]');
    if (ts && ts.closest('#tpick')) { S.tsec = ts.dataset.tsec; return render(); }
    if (e.target.closest('[data-before]')) { P.bdBefore = !P.bdBefore; saveP(); return render(); }
    const cf = e.target.closest('[data-cfix]');
    if (cf) { P.contrast = { key: window.Theme.colorKey(), choice: cf.dataset.cfix }; saveP(); return refreshAppearance(); }
    const wkb = e.target.closest('[data-wk]');
    if (wkb) {
      if (wkb.disabled) return;
      const n = Number(wkb.dataset.wk);
      S.wk = n === 0 ? monday(S.today) : L.clampWeek(add(weekOf(), 7 * n), S.today);
      S.mbucket = null;
      return render();
    }
    const ow = e.target.closest('[data-owner]');
    if (ow) { S.owner = ow.dataset.owner === '*' ? null : ow.dataset.owner; return render(); }
    const nb = e.target.closest('[data-nb]');
    if (nb) { const v = nb.dataset.nb || null; if (v !== S.nb) S.sub = null; S.nb = v; return render(); }
    const sb = e.target.closest('[data-sub]');
    if (sb) { S.sub = sb.dataset.sub || null; return render(); }
    if (e.target.closest('[data-bulk]')) {
      const list = open(filtered().filter((t) => bucketOf(t) === 'overdue'));
      return change(list.map((task) => ({ task, op: 'due', due: iso(add(S.today, 1)) })), 'Overdue moved to tomorrow');
    }
    const a = e.target.closest('[data-act]');
    if (!a || (a.dataset.act === 'open' && e.target.closest('a'))) return;
    const t = S.tasks.find((x) => x.id === a.closest('.card').dataset.id);
    if (!t) return;
    const act = a.dataset.act;
    if (act === 'done') change([{ task: t, op: 'done' }], 'Marked done');
    if (act === 'd1') {
      const from = t.due && diffDays(S.today, parse(t.due)) > 0 ? parse(t.due) : S.today;
      change([{ task: t, op: 'due', due: iso(add(from, 1)) }], '+1 day');
    }
    if (act === 'mon') change([{ task: t, op: 'due', due: iso(L.nextMonday(S.today)) }], 'Monday');
    if (act === 'more') openMenu([t], a);
    if (act === 'dots') openActions(t, a);
    if (act === 'date') openDateSheet(t);
    if (act === 'owner') ownerOne(t);
    if (act === 'open') openInJoplin(t);
  });

  $('owners').addEventListener('change', (e) => { if (e.target.id === 'moreOwner' && e.target.value) { S.owner = e.target.value; render(); } });
  $('mOwner').onchange = (e) => { S.owner = e.target.value === '*' ? null : e.target.value; render(); };
  $('mNb').onchange = (e) => { const v = e.target.value || null; if (v !== S.nb) S.sub = null; S.nb = v; render(); };

  // Board: jump to a date's week (never before the current week)
  $('btool').addEventListener('change', (e) => {
    if (e.target.id !== 'bjump' || !e.target.value) return;
    S.wk = L.clampWeek(parse(e.target.value), S.today);
    S.mbucket = null;
    render();
  });

  // ── Settings panel ─────────────────────────────────────────────────────────
  function applyPrefs() {
    const z = P.z || 1;
    document.documentElement.style.setProperty('--z', z);
    $('zl').textContent = Math.round(z * 100) + '%';
    $('hidedone').setAttribute('aria-pressed', !!P.hide);
    window.Theme.use(P.th || '');
  }
  const setZ = (z) => { P.z = Math.min(1.3, Math.max(0.8, Math.round(z * 100) / 100)); saveP(); applyPrefs(); };
  $('zminus').onclick = () => setZ((P.z || 1) - 0.1);
  $('zplus').onclick = () => setZ((P.z || 1) + 0.1);
  $('zreset').onclick = () => setZ(1);
  $('hidedone').onclick = () => { P.hide = !P.hide; saveP(); applyPrefs(); render(); };
  $('gear').onclick = (e) => {
    e.stopPropagation();
    const s = $('set'), o = s.style.display !== 'block';
    if (o) s.style.setProperty('--set-top', Math.round($('gear').getBoundingClientRect().bottom + 8) + 'px');
    s.style.display = o ? 'block' : 'none';
    $('gear').setAttribute('aria-expanded', o);
    if (o) refreshTlLine();
  };
  $('refresh').onclick = () => load(true);

  // ── Dashboard: notebooks and colors (settings.json) ────────────────────────
  let draft = null;
  const splitList = (s) => s.split(',').map((x) => x.trim()).filter(Boolean);
  const nbOpen = () => L.nbOpenState(P.nbOpen);

  function nbSubRow(r) {
    return `
      <div class="nbsub" data-id="${esc(r.id)}" style="--d:${r.depth}">
        <button class="tg" data-f="enabled" aria-pressed="${r.enabled}" aria-label="Show ${esc(r.path || r.label)}"></button>
        <span class="nm">${esc(r.label)}</span>
      </div>`;
  }

  function nbRootRow(r, subs, kw, dom, open) {
    const gid = `nbsubs-${r.id}`;
    const disc = r.subCount
      ? `<button class="disc" type="button" aria-expanded="${open}" aria-controls="${esc(gid)}" aria-label="Sub-notebooks of ${esc(r.label)}"></button>`
      : '<span class="disc" aria-hidden="true"></span>';
    const count = r.subCount ? `<small class="nbcount"${open ? ' hidden' : ''}>${esc(L.subSummary(r.subCount, r.subOff))}</small>` : '';
    const group = r.subCount
      ? `<div class="nbsubs" id="${esc(gid)}" role="group" aria-label="Sub-notebooks of ${esc(r.label)}"${open ? '' : ' hidden'}>${subs.map(nbSubRow).join('')}</div>`
      : '';
    return `
      <div class="nbrow" data-id="${esc(r.id)}">
        ${disc}
        <button class="tg" data-f="enabled" aria-pressed="${r.enabled}" aria-label="Show ${esc(r.label)}"></button>
        <span class="nm">${esc(r.label)}${count}</span>
        <input type="color" data-f="color" value="${esc(r.color || NB_DEFAULT_COLOR)}" aria-label="Color for ${esc(r.label)}">
        <div class="match">
          <input type="text" data-f="kw" placeholder="Calendar title keywords" value="${esc((kw[r.id] || []).join(', '))}">
          <input type="text" data-f="dom" placeholder="Calendar email domains" value="${esc((dom[r.id] || []).join(', '))}">
        </div>
      </div>${group}`;
  }

  async function openNotebooks() {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    $('nbmsg').textContent = canWrite() ? '' : 'Read-only: you can look, but changes will not save.';
    try {
      const r = await fetch('/api/settings', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      draft = await r.json();
    } catch (e) { return note('Could not load settings: ' + e.message); }
    const live = draft._live;
    delete draft._live;
    const kw = draft.calendar_keywords || {}, dom = draft.calendar_domains || {}, open = nbOpen();
    const rows = L.notebookRows(draft.notebooks, draft.subnotebooks, live);
    const html = rows.filter((r) => r.kind === 'root')
      .map((r) => nbRootRow(r, rows.filter((x) => x.kind === 'sub' && x.root === r.id), kw, dom, !!open[r.id])).join('');
    $('nblist').innerHTML = html || (live
      ? '<p class="sample">No notebooks yet.</p>'
      : '<p class="sample">Can\'t reach Joplin to list notebooks. Try again in a minute.</p>');
    $('nbsheet').hidden = false;
    $('nbdone').focus();
  }

  // Collapsed row count, kept current as sub-notebook switches change.
  function nbRecount(group) {
    const count = group && group.previousElementSibling && group.previousElementSibling.querySelector('.nbcount');
    if (!count) return;
    const tgs = group.querySelectorAll('.tg');
    const off = [...tgs].filter((t) => t.getAttribute('aria-pressed') !== 'true').length;
    count.textContent = L.subSummary(tgs.length, off);
  }

  $('nblist').addEventListener('click', (e) => {
    const d = e.target.closest('button.disc');
    if (d) {
      const open = d.getAttribute('aria-expanded') !== 'true', row = d.closest('.nbrow');
      d.setAttribute('aria-expanded', open);
      $(d.getAttribute('aria-controls')).hidden = !open;
      const count = row.querySelector('.nbcount');
      if (count) count.hidden = open;
      P.nbOpen = L.setNbOpen(P.nbOpen, row.dataset.id, open);
      saveP();
      return;
    }
    const t = e.target.closest('.tg');
    if (!t) return;
    t.setAttribute('aria-pressed', t.getAttribute('aria-pressed') !== 'true');
    nbRecount(t.closest('.nbsubs'));
  });
  const closeNotebooks = () => { $('nbsheet').hidden = true; draft = null; };
  $('nbedit').onclick = openNotebooks;
  $('nbcancel').onclick = closeNotebooks;
  $('nbsheet').addEventListener('click', (e) => { if (e.target === $('nbsheet')) closeNotebooks(); });
  addEventListener('keydown', (e) => { if (e.key === 'Escape') { closeNotebooks(); closeAppearance(); if ($('csheet').hidden && $('asheet').hidden) { if (!$('mgsheet').hidden) closeMerge(); else closePeople(); } if (!$('asheet').hidden) closePick(null); if (!$('csheet').hidden && !$('ccancel').hidden) closeConfirm(false); menu.style.display = 'none'; } });

  $('nbdone').onclick = async () => {
    if (!draft) return;
    // Every row is read, collapsed or not (collapsed sub-notebooks are hidden, not removed).
    const kw = {}, dom = {}, shown = [];
    document.querySelectorAll('#nblist .nbrow').forEach((row) => {
      const id = row.dataset.id, c = draft.notebooks[id];
      if (!c) return;
      shown.push(id);
      c.enabled = row.querySelector('.tg[data-f=enabled]').getAttribute('aria-pressed') === 'true';
      c.color = row.querySelector('[data-f=color]').value;
      kw[id] = splitList(row.querySelector('[data-f=kw]').value);
      dom[id] = splitList(row.querySelector('[data-f=dom]').value);
    });
    document.querySelectorAll('#nblist .nbsub').forEach((row) => {
      const c = (draft.subnotebooks || {})[row.dataset.id];
      if (c) c.enabled = row.querySelector('[data-f=enabled]').getAttribute('aria-pressed') === 'true';
    });
    draft.calendar_keywords = L.mergeCalendarLists(draft.calendar_keywords, shown, kw);
    draft.calendar_domains = L.mergeCalendarLists(draft.calendar_domains, shown, dom);
    try {
      const r = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft) });
      if (!r.ok) throw new Error(r.status === 403 ? 'Read-only: not saved' : 'HTTP ' + r.status);
    } catch (e) { $('nbmsg').textContent = 'Could not save. ' + e.message; return; }
    closeNotebooks();
    flushPending();
    load();
  };

  // ── Settings > Joplin: 00 notes (Kanban) (Task Sync's views config in /shared)
  let kv = null;   // {notebooks, saved: views as loaded, views: views being edited}
  const kvTitle = (id) => ((kv && kv.notebooks.find((n) => n.id === id)) || { title: '?' }).title;

  function paintKanbanRoutes() {
    const routes = L.kanbanRouting(kv.notebooks, kv.views);
    document.querySelectorAll('#kvlist .kvrow').forEach((row) => {
      const r = routes[row.dataset.id];
      const el = row.querySelector('small');
      el.textContent = L.kanbanRouteText(r, kvTitle);
      el.classList.toggle('on', !!(r && r.home));
    });
    const gone = L.kanbanRemovals(kv.saved, kv.views);
    $('kvwarn').textContent = gone.length
      ? 'Saving deletes these 00 notes on the next pass: ' + gone.map((g) => `${kvTitle(g.id)} (${g.views.join(', ')})`).join('; ') + '.'
      : '';
  }

  // "Task Sync last ran HH:MM" over "Changes apply at the next pass, about HH:MM" (or "hasn't reported recently").
  function paintKvStatus(status) {
    const p = L.kanbanPassLines(status, Date.now(), fmtClock);
    $('kvstatus').innerHTML = [p.last, p.next].filter(Boolean).map((t) => `<span class="kvline">${esc(t)}</span>`).join('');
  }

  async function openKanban() {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    let d;
    try {
      const r = await fetch('/api/task-sync/views', { cache: 'no-store' });
      d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.error || 'HTTP ' + r.status);
    } catch (e) { return note('Could not load the 00 notes settings: ' + e.message, true); }
    kv = { notebooks: d.notebooks || [], saved: d.views || {}, views: JSON.parse(JSON.stringify(d.views || {})), status: d.status || null };
    paintKvStatus(kv.status);
    const blocked = !d.shared ? 'The shared folder is not set up on this server, so nothing can be saved.'
      : !d.exists ? 'Task Sync has not written its configuration yet. It does on its first pass; saving is off until then.'
        : d.error ? `The saved configuration cannot be read (${d.error}). Task Sync is paused until it is fixed; saving here replaces it.`
          : !canWrite() ? 'Read-only: changes will not save.' : '';
    $('kvmsg').textContent = blocked;
    $('kvsave').disabled = !d.shared || !d.exists || !canWrite();
    const box = (id, k, label) => `<label><input type="checkbox" data-k="${k}"${(kv.views[id] || {})[k] === true ? ' checked' : ''} aria-label="${esc(label)}"></label>`;
    $('kvlist').innerHTML = kv.notebooks.map((n) => `
      <div class="kvrow" data-id="${esc(n.id)}" style="--d:${Number(n.depth) || 0}">
        <span class="nm"><b>${esc(n.title)}</b><small></small></span>
        ${box(n.id, 'task_list', `Task List in ${n.path}`)}${box(n.id, 'kanban', `Kanban in ${n.path}`)}${box(n.id, 'weekly', `Weekly in ${n.path}`)}${box(n.id, 'include_subnotebooks', `Include sub-notebooks of ${n.path}`)}
      </div>`).join('') || '<p class="sample">No notebooks.</p>';
    paintKanbanRoutes();
    $('kvsheet').hidden = false;
    $('kvcancel').focus();
  }

  $('kvlist').addEventListener('change', (e) => {
    const cb = e.target.closest('input[type=checkbox]');
    const row = e.target.closest('.kvrow');
    if (!cb || !row || !kv) return;
    const id = row.dataset.id;
    const c = kv.views[id] || (kv.views[id] = { task_list: false, kanban: false, weekly: false, include_subnotebooks: false });
    c[cb.dataset.k] = cb.checked;
    paintKanbanRoutes();
  });
  const closeKanban = () => { $('kvsheet').hidden = true; kv = null; };
  $('kvEdit').onclick = openKanban;
  $('kvcancel').onclick = closeKanban;
  $('kvsheet').addEventListener('click', (e) => { if (e.target === $('kvsheet')) closeKanban(); });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('kvsheet').hidden) closeKanban(); });
  $('kvsave').onclick = async () => {
    if (!kv) return;
    $('kvsave').disabled = true;
    try {
      await postJson('/api/task-sync/views', { views: kv.views });
    } catch (e) {
      $('kvmsg').textContent = 'Could not save. ' + e.message;
      $('kvsave').disabled = false;
      return;
    }
    const status = kv.status;
    closeKanban();
    note(L.kanbanPassLines(status, Date.now(), fmtClock).saved);
  };

  // ── Settings > Task lists: when Task Sync rebuilds the 00 notes ────────────
  let tl = null;   // { settings, bounds } while the sheet is open
  async function loadTaskLists() {
    const r = await fetch('/api/task-sync/lists', { cache: 'no-store' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || 'HTTP ' + r.status);
    return d;
  }
  const paintTlLine = (d) => { $('tlLine').textContent = d ? L.taskListsLine(d.last, fmtClockSec) : 'Update timing for 00 Task List, Weekly Board and Kanban'; };
  async function refreshTlLine() {
    if (!canWrite()) return paintTlLine(null);
    try { paintTlLine(await loadTaskLists()); } catch (_) { paintTlLine(null); }
  }
  function tlForm() {
    return { interval_minutes: $('tlint').value, nudge_enabled: $('tlnudge').checked, min_gap_seconds: $('tlgap').value, quiet_minutes: $('tlquiet').value };
  }
  function tlButtons() {
    $('tlsave').disabled = !tl || !canWrite() || !tl.shared;
    $('tlnow').disabled = !tl || !canWrite() || !tl.shared;
    $('tlgap').disabled = !$('tlnudge').checked;
  }
  async function openTaskLists() {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    tl = null;
    $('tlstat').textContent = 'Checking…';
    $('tlmsg').textContent = '';
    $('tlsheet').hidden = false;
    $('tlcancel').focus();
    tlButtons();
    if (!canWrite()) { $('tlstat').textContent = ''; $('tlmsg').textContent = 'Open your key link on this device to see or change these.'; return; }
    let d;
    try { d = await loadTaskLists(); } catch (e) { $('tlstat').textContent = ''; $('tlmsg').textContent = 'Could not load: ' + e.message; return; }
    tl = d;
    $('tlstat').textContent = L.taskListsLine(d.last, fmtClockSec);
    $('tlint').value = d.settings.interval_minutes;
    $('tlnudge').checked = d.settings.nudge_enabled;
    $('tlgap').value = d.settings.min_gap_seconds;
    $('tlquiet').value = d.settings.quiet_minutes;
    $('tlinth').textContent = `${d.bounds.interval_minutes[0]} to ${d.bounds.interval_minutes[1]}`;
    $('tlgaph').textContent = `${d.bounds.min_gap_seconds[0]} to ${d.bounds.min_gap_seconds[1]}`;
    $('tlquieth').textContent = `${d.bounds.quiet_minutes[0]} to ${d.bounds.quiet_minutes[1]}`;
    $('tlmsg').textContent = d.shared ? (d.problems.length ? 'Some saved values were not valid; Task Sync is using the defaults for them: ' + d.problems.join('; ') : '')
      : 'The shared folder is not set up on this server, so nothing can be saved.';
    tlButtons();
  }
  const closeTaskLists = () => { $('tlsheet').hidden = true; tl = null; };
  $('tlEdit').onclick = openTaskLists;
  $('tlcancel').onclick = closeTaskLists;
  $('tlsheet').addEventListener('click', (e) => { if (e.target === $('tlsheet')) closeTaskLists(); });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('tlsheet').hidden) closeTaskLists(); });
  $('tlnudge').addEventListener('change', tlButtons);
  $('tlsave').onclick = async () => {
    if (!tl) return;
    const c = L.taskListsCheck(tlForm(), tl.bounds);
    if (!c.ok) { $('tlmsg').textContent = c.error; return; }
    $('tlsave').disabled = true;
    try { await postJson('/api/task-sync/lists', c.settings); } catch (e) { $('tlmsg').textContent = 'Could not save. ' + e.message; tlButtons(); return; }
    closeTaskLists();
    note('Saved. Task Sync uses it within seconds.');
    refreshTlLine();
  };
  $('tlnow').onclick = async () => {
    $('tlnow').disabled = true;
    try { await postJson('/api/task-sync/update-now', {}); $('tlmsg').textContent = 'Asked Task Sync to update the lists. It runs within about a minute.'; } catch (e) { $('tlmsg').textContent = 'Could not ask: ' + e.message; }
    tlButtons();
  };

  // ── Settings > Calendar (the link is write-only: the server never sends it back) ──
  let calBusy = false, calArmed = 0;
  const fmtWhen = (iso) => {
    try {
      return new Intl.DateTimeFormat('en-US', { timeZone: S.tz, month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(iso));
    } catch (_) { return ''; }
  };
  function calButtons() {
    const has = $('calurl').value.trim() !== '';
    $('caltest').disabled = calBusy || !has || !canWrite();
    $('calsave').disabled = calBusy || !has || !canWrite();
    $('calremove').disabled = calBusy || !canWrite();
  }
  function calDisarm() {
    calArmed = 0;
    $('calremove').textContent = 'Remove link';
  }
  function paintCalendar(st) {
    const m = L.calendarSheetModel(st, fmtWhen);
    $('calstat').innerHTML = m.rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
    $('calnote').textContent = m.note;
    $('calremove').hidden = !m.canRemove;
    calDisarm();
    calButtons();
  }
  async function calCall(label, url, opts, done) {
    calBusy = true;
    calButtons();
    $('calmsg').textContent = label;
    try {
      done(await apiJson(url, opts));
    } catch (e) {
      $('calmsg').textContent = e.message;
    } finally {
      calBusy = false;
      calButtons();
    }
  }
  async function openCalendar() {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    $('calurl').value = '';
    $('calstat').innerHTML = '<dt>Status</dt><dd>Checking…</dd>';
    $('calnote').textContent = '';
    $('calremove').hidden = true;
    $('calmsg').textContent = '';
    $('calsheet').hidden = false;
    $('caldone').focus();
    if (!canWrite()) {
      $('calstat').innerHTML = '';
      $('calmsg').textContent = 'Open your key link on this device to see or change the calendar.';
      return calButtons();
    }
    await calCall('', '/api/calendar', { cache: 'no-store' }, paintCalendar);
  }
  const closeCalendar = () => { $('calsheet').hidden = true; $('calurl').value = ''; calDisarm(); };
  $('calEdit').onclick = openCalendar;
  $('caldone').onclick = closeCalendar;
  $('calsheet').addEventListener('click', (e) => { if (e.target === $('calsheet')) closeCalendar(); });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('calsheet').hidden) closeCalendar(); });
  $('calurl').addEventListener('input', () => { $('calmsg').textContent = ''; calButtons(); });
  $('caltest').onclick = () => calCall('Testing…', '/api/calendar/test', jsonPost({ url: $('calurl').value }), (r) => {
    $('calmsg').textContent = `Works: ${r.name ? `"${r.name}", ` : ''}${plural(r.events, 'event')} in the next ${r.window_days} days. Not saved yet.`;
  });
  $('calsave').onclick = () => calCall('Saving…', '/api/calendar/link', jsonPost({ url: $('calurl').value }), (st) => {
    $('calurl').value = '';
    paintCalendar(st);
    $('calmsg').textContent = st.error ? `Saved, but the calendar did not load: ${st.error}` : 'Saved. The dashboard uses this link from now on.';
    load();
  });
  $('calremove').onclick = () => {
    if (!calArmed) {
      $('calremove').textContent = 'Tap again to remove';
      calArmed = setTimeout(calDisarm, 4000);
      return;
    }
    clearTimeout(calArmed);
    calCall('Removing…', '/api/calendar/link', { method: 'DELETE' }, (st) => {
      paintCalendar(st);
      $('calmsg').textContent = st.set ? 'Removed. Using the link from the server env file.' : 'Removed. The calendar is off.';
      load();
    });
  };

  // ── Settings > People: Merge tab, Hide tab, merge dialog, results ──────────
  let pplTicked = [], pplTab = 'merge';
  const postJson = (url, body) => apiJson(url, jsonPost(body));
  const closePeople = () => { $('pplsheet').hidden = true; };
  const joplinHref = (id) => joplinLink(id);

  function paintPeople() {
    const ex = pplTicked;
    const merge = L.peopleList(S.tasks, [], ex, ownerStatsRaw());
    const byName = new Map(merge.map((p) => [p.name, p]));
    const sorted = filterNames(L.sortNames(merge, nameSort()), $('pplSearch').value);
    $('pplMerge').innerHTML = nameListHTML(sorted, (p) => pplTicked.includes(p.name)) || '<p class="sample">No names to show.</p>';
    paintJump($('pplMergeJ'), sorted);
    $('pplTicked').innerHTML = pplTicked.map((n) => { const p = byName.get(n) || { open: 0, total: 0 }; return `<button class="chip" data-n="${esc(n)}" aria-label="Untick ${esc(n)}">${esc(n)} <span class="num">${p.open} · ${p.total}</span> ×</button>`; }).join('');
    const n = pplTicked.length;
    $('pplGo').textContent = n >= 2 ? `Merge ${n} names…` : 'Merge names…';
    $('pplGo').disabled = n < 2 || !canWrite();
    const hid = filterNames(L.sortNames(L.peopleList(S.tasks, hiddenOwners(), [], ownerStatsRaw()), nameSort()), $('pplHideSearch').value);
    $('pplHide').innerHTML = nameListHTML(hid, () => false) || '<p class="sample">No names to show.</p>';
    paintJump($('pplHideJ'), hid);
    paintSortTools();
  }
  function showPplTab(v) {
    pplTab = v;
    $('pplPaneMerge').hidden = v !== 'merge';
    $('pplPaneHide').hidden = v !== 'hide';
    document.querySelectorAll('#pplTabs button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.v === v));
  }
  $('pplTabs').onclick = (e) => { const b = e.target.closest('button'); if (b) showPplTab(b.dataset.v); };

  async function paintLastMerge() {
    let m = null;
    try { m = (await apiJson('/api/owners/last-merge', { cache: 'no-store' })).merge; } catch (_) { /* leave hidden */ }
    $('pplUndo').hidden = !m;
    if (!m) return;
    const when = new Date(m.ts).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
    $('pplUndoTxt').textContent = `${m.label.replace(' -> ', ' became ')}: ${plural(m.lines, 'task')} in ${plural(m.notes.length, 'note')}, ${when}.`;
    $('pplUndoBtn').disabled = !canWrite();
    $('pplUndoBtn').onclick = () => undoMerge(m).catch((e) => note('Could not undo: ' + e.message));
  }

  function openPeople(tab) {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    $('pplmsg').textContent = canWrite() ? '' : 'Read-only: you can look, but changes will not save.';
    pplTicked = [];
    $('pplSearch').value = ''; $('pplHideSearch').value = '';
    showPplTab(tab || 'merge');
    paintPeople();
    $('pplsheet').hidden = false;
    paintLastMerge();
  }
  $('pplEdit').onclick = () => openPeople();
  $('ppldone').onclick = closePeople;
  $('pplsheet').addEventListener('click', (e) => { if (e.target === $('pplsheet')) closePeople(); });
  $('pplSearch').oninput = paintPeople;
  $('pplHideSearch').oninput = paintPeople;
  const untick = (n) => { pplTicked = pplTicked.filter((x) => x !== n); };
  $('pplMerge').onclick = (e) => {
    const b = e.target.closest('.pbtn');
    if (!b) return;
    const n = b.dataset.n;
    if (pplTicked.includes(n)) untick(n); else pplTicked = [...pplTicked, n];
    paintPeople();
  };
  $('pplTicked').onclick = (e) => { const b = e.target.closest('[data-n]'); if (b) { untick(b.dataset.n); paintPeople(); } };
  $('pplHide').onclick = async (e) => {
    const b = e.target.closest('.pbtn');
    if (!b || !canWrite()) return;
    const name = b.dataset.n, on = b.dataset.hidden !== 'true';
    try {
      const cur = await apiJson('/api/settings', { cache: 'no-store' });
      cur.hidden_owners = L.toggleHidden(cur.hidden_owners, name, on);
      await postJson('/api/settings', cur);
      S.data = { ...S.data, hidden_owners: cur.hidden_owners };
    } catch (err) { return note('Could not save: ' + err.message); }
    paintPeople();
    render();
  };
  $('pplGo').onclick = () => openMergeFlow({ ticked: pplTicked, scopeNb: S.nb });

  // ── Merge dialog: final name, scope ──
  const OTHER = '\u0001other';
  const mg = { ticked: [], to: '', other: '', scope: 'all', nbs: new Set() };
  const notebooksSeen = () => { const m = new Map(); S.tasks.forEach((t) => { if (t.notebook_id && !m.has(t.notebook_id)) m.set(t.notebook_id, t.notebook_name || t.notebook_id); }); return [...m].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name)); };
  function openMergeFlow({ ticked, scopeNb }) {
    if (!canWrite()) return note('Read-only: open your key link to edit');
    mg.ticked = ticked.slice();
    mg.to = L.mergeTargets(mg.ticked)[0];
    mg.other = '';
    mg.scope = scopeNb ? 'nb' : 'all';
    mg.nbs = new Set(scopeNb ? [scopeNb] : []);
    $('mgErr').textContent = '';
    paintMergeDialog();
    $('mgsheet').hidden = false;
  }
  const closeMerge = () => { $('mgsheet').hidden = true; };
  const mgTarget = () => (mg.to === OTHER ? mg.other : mg.to);
  function paintMergeDialog() {
    const st = new Map(L.peopleList(S.tasks, [], mg.ticked, ownerStatsRaw()).map((p) => [p.name, p]));
    const tpill = (n) => { const p = st.get(n) || { open: 0, total: 0 }; return `<button class="pbtn" type="button" role="radio" aria-checked="${mg.to === n}" aria-pressed="${mg.to === n}" data-to="${esc(n)}" title="${esc(n)}">${avatar(n)}${IC_CHECK}<span class="pn">${esc(n)}</span><span class="num">${p.open} · ${p.total}</span></button>`; };
    $('mgTargets').innerHTML = L.mergeTargets(mg.ticked).map(tpill).join('') +
      `<span class="pbtn other" role="radio" aria-checked="${mg.to === OTHER}" aria-pressed="${mg.to === OTHER}" data-to="${OTHER}">${IC_CHECK}<span>Other:</span><input type="text" id="mgOther" maxlength="60" autocomplete="off" aria-label="Other name" placeholder="Type a name" value="${esc(mg.other)}"></span>`;
    document.querySelectorAll('#mgScope button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.v === mg.scope));
    $('mgNbs').hidden = mg.scope !== 'nb';
    const nbInfo = (S.data && S.data.notebooks) || {};
    $('mgNbs').innerHTML = notebooksSeen().map((n) => `<button class="chip" type="button" data-id="${esc(n.id)}" aria-pressed="${mg.nbs.has(n.id)}"><span class="dot" style="background:${esc((nbInfo[n.id] || {}).color || NB_DEFAULT_COLOR)}"></span>${esc(n.name)}</button>`).join('');
    mgReady();
  }
  function mgReady() {
    const r = L.mergeReady(mg.ticked, mgTarget());
    const scopeOk = mg.scope === 'all' || mg.nbs.size > 0;
    $('mgpreview').disabled = !r.ok || !scopeOk;
    $('mgErr').textContent = r.error || (!scopeOk ? 'Pick at least one notebook' : '');
  }
  $('mgTargets').addEventListener('click', (e) => {
    const b = e.target.closest('[data-to]');
    if (!b) return;
    mg.to = b.dataset.to;
    $('mgTargets').querySelectorAll('[data-to]').forEach((x) => { const on = x.dataset.to === mg.to; x.setAttribute('aria-pressed', on); x.setAttribute('aria-checked', on); });
    if (mg.to === OTHER) $('mgOther').focus();
    mgReady();
  });
  $('mgTargets').addEventListener('input', (e) => {
    if (e.target.id !== 'mgOther') return;
    mg.other = e.target.value; mg.to = OTHER;
    $('mgTargets').querySelectorAll('[data-to]').forEach((x) => { const on = x.dataset.to === OTHER; x.setAttribute('aria-pressed', on); x.setAttribute('aria-checked', on); });
    mgReady();
  });
  $('mgScope').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; mg.scope = b.dataset.v; paintMergeDialog(); };
  $('mgNbs').onclick = (e) => { const b = e.target.closest('[data-id]'); if (!b) return; if (mg.nbs.has(b.dataset.id)) mg.nbs.delete(b.dataset.id); else mg.nbs.add(b.dataset.id); b.setAttribute('aria-pressed', mg.nbs.has(b.dataset.id)); mgReady(); };
  $('mgcancel').onclick = closeMerge;
  $('mgsheet').addEventListener('click', (e) => { if (e.target === $('mgsheet')) closeMerge(); });
  $('mgpreview').onclick = () => runMerge().catch((e) => note('Could not start: ' + e.message));

  // Writes go one note at a time: one request per note, progress in between, skipped lines kept with their note.
  async function runLoop(url, notes, body, step) {
    const out = { changed: 0, total: 0, skipped: [], failed: '' };
    for (let i = 0; i < notes.length; i++) {
      const n = notes[i];
      out.total += n.count || 0;
      confirmProgress(`<p>${step} note ${i + 1} of ${notes.length}: ${esc(n.title)}</p><progress max="${notes.length}" value="${i}"></progress>`);
      try {
        const r = await postJson(url, body(n));
        out.changed += r.changed || r.restored || 0;
        (r.skipped || []).forEach((x) => out.skipped.push({ note: n.title, note_id: n.note_id, ...x }));
      } catch (e) { out.failed = `Stopped at "${n.title}": ${e.message}`; break; }
    }
    return out;
  }
  const skippedHTML = (list) => list.length ? `<ul class="nlist">${list.map((x) => `<li>${esc(x.note)}: ${esc(x.text)}<br><a class="sample" href="${esc(joplinHref(x.note_id))}" rel="noopener">Open in Joplin</a></li>`).join('')}</ul>` : '';
  // The panel after a merge or an undo: always shown, always says how many were done and how many skipped.
  function resultPanel(res, verb, who, why) {
    confirmResult(`<p><b class="num">${verb} ${res.changed} of ${res.total}</b> task${res.total === 1 ? '' : 's'}${who}.${res.skipped.length ? ` Skipped ${res.skipped.length} (${esc(why)}):` : ''}</p>
      ${res.failed ? `<div class="apwarn">${esc(res.failed)}</div>` : ''}${skippedHTML(res.skipped)}`);
  }

  async function runMerge() {
    if (Q.size()) return note('Wait a few seconds: changes are still saving');
    const r = L.mergeReady(mg.ticked, mgTarget());
    if (!r.ok) return;
    const body = { from: r.from, to: r.to };
    if (mg.scope === 'nb') body.notebooks = [...mg.nbs];
    let plan;
    try { plan = await postJson('/api/owners/merge/plan', body); }
    catch (e) { return note('Could not prepare: ' + e.message); }
    closeMerge();
    const groups = new Map();
    plan.notes.forEach((n) => { if (!groups.has(n.notebook_id)) groups.set(n.notebook_id, { name: n.notebook_name, notes: [] }); groups.get(n.notebook_id).notes.push(n); });
    const ex = plan.examples.map((x) => `<div class="exl"><del>${esc(x.old)}</del><ins>${esc(x.new)}</ins></div>`).join('');
    const sum = (list) => list.reduce((a, n) => ({ open: a.open + n.open, done: a.done + n.done, k: a.k + 1 }), { open: 0, done: 0, k: 0 });
    const head = (c) => `<b class="num">${c.open} open + ${c.done} done</b> task${c.open + c.done === 1 ? '' : 's'} in <b class="num">${c.k}</b> note${c.k === 1 ? '' : 's'}`;
    const ok0 = plan.notes;
    const pending = openConfirm({
      keepOpen: true,
      title: 'Merge names',
      okLabel: `Merge ${plural(plan.lines, 'task')}`,
      bodyHTML: `<p><b>${esc(plan.from.join(', '))}</b> will become <b>${esc(plan.owner)}</b>: <span id="mgCount">${head(sum(ok0))}</span>. Untick a note to leave it out. Nothing is written until you confirm.</p>
        ${[...groups.values()].map((g) => `<h3 class="sub">${esc(g.name)}</h3><ul class="nlist chk">${g.notes.map((n) => `<li><label><input type="checkbox" data-note="${esc(n.note_id)}" checked> <span>${esc(n.title)} <span class="num">${n.open} open · ${n.done} done</span></span></label></li>`).join('')}</ul>`).join('')}
        ${ex ? `<h3 class="sub">Examples</h3>${ex}` : ''}
        ${plan.prefix_only ? `<p class="sample">${plural(plan.prefix_only, 'task')} name${plan.prefix_only === 1 ? 's' : ''} them only as a **Name:** prefix. A rewrite cannot change those. Use the alias map in settings.json for them.</p>` : ''}`,
    });
    const chosen = () => { const on = new Set([...document.querySelectorAll('#cbody [data-note]')].filter((c) => c.checked).map((c) => c.dataset.note)); return plan.notes.filter((n) => on.has(n.note_id)); };
    $('cbody').onchange = () => {
      const c = chosen(), t = sum(c);
      $('mgCount').innerHTML = head(t);
      $('cok').textContent = `Merge ${plural(t.open + t.done, 'task')}`;
      $('cok').disabled = !c.length;
    };
    if (!(await pending)) return;
    const notes = chosen();
    const res = await runLoop('/api/owners/apply', notes, (n) => ({ plan_id: plan.plan_id, note_id: n.note_id }), 'Updating');
    resultPanel(res, 'Merged', ` into <b>${esc(plan.owner)}</b>`, 'changed in Joplin since the preview');
    await new Promise((resolve) => { confirmResolve = resolve; });
    pplTicked = [];
    if (!$('pplsheet').hidden) paintLastMerge();
    await load(true);
    if (!$('pplsheet').hidden) paintPeople();
  }

  async function undoMerge(m) {
    if (Q.size()) return note('Wait a few seconds: changes are still saving');
    const ok = await openConfirm({
      keepOpen: true,
      title: 'Undo last merge',
      okLabel: 'Undo merge',
      bodyHTML: `<p>Put the old names back on <b class="num">${m.lines}</b> task${m.lines === 1 ? '' : 's'} in <b class="num">${m.notes.length}</b> note${m.notes.length === 1 ? '' : 's'} (${esc(m.label.replace(' -> ', ' became '))}). A task edited in Joplin since the merge is left as it is and listed.</p>`,
    });
    if (!ok) return;
    const res = await runLoop('/api/owners/undo', m.notes, (n) => ({ merge_id: m.merge_id, note_id: n.note_id }), 'Restoring');
    resultPanel(res, 'Restored', '', 'changed in Joplin since the merge');
    await new Promise((resolve) => { confirmResolve = resolve; });
    if (!$('pplsheet').hidden) paintLastMerge();
    await load(true);
    if (!$('pplsheet').hidden) paintPeople();
  }

  // ── Appearance sheet ───────────────────────────────────────────────────────
  // Theme, accent, glass, density and background are per device (localStorage) and apply at
  // once. Images and custom themes live on the server. Branding is server-side, same everywhere.
  const BLACK = '#000000'; // allow-color: a color input needs some hex value before a theme loads
  const THEME_SWATCH = ['bg', 'card', 'accent', 'ink'];
  const curTheme = () => window.Theme.current() || { tokens: {}, name: '' };
  const tokenOr = (k, fb) => (curTheme().tokens[k] || fb);
  let gallery = [];

  async function apiJson(url, opts) {
    const r = await fetch(url, opts);
    let j = {};
    try { j = await r.json(); } catch (_) { /* no body */ }
    if (!r.ok) throw new Error(r.status === 403 ? 'Read-only: not saved' : (j.error || 'HTTP ' + r.status));
    return j;
  }
  function jsonPost(body) {
    return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  }
  const seg = (id, val) => document.querySelectorAll(`#${id} button`).forEach((b) => b.setAttribute('aria-pressed', b.dataset.v === val));
  const effGlass = () => P.glass || (isPhone() ? 'off' : 'low');

  function refreshAppearance() { window.Theme.refresh(); paintAppearance(); }

  function paintAppearance() {
    const th = window.Theme.list(), cur = P.th || '';
    const auto = { id: '', name: 'Auto', sw: window.Theme.list().filter((t) => t.id === 'brand-light' || t.id === 'brand-dark') };
    const card = (id, name, toks) => `<button class="thm" data-th="${esc(id)}" aria-pressed="${cur === id}"><span class="sw">${THEME_SWATCH.map((k) => `<i style="background:${esc(toks[k])}"></i>`).join('')}</span><b>${esc(name)}</b></button>`;
    $('apThemes').innerHTML = (auto.sw.length === 2 ? card('', 'Auto', { bg: auto.sw[0].tokens.bg, card: auto.sw[1].tokens.bg, accent: auto.sw[0].tokens.accent, ink: auto.sw[1].tokens.ink }) : '') +
      th.map((t) => card(t.id, t.name + (t.custom ? ' (custom)' : ''), t.tokens)).join('');
    const issues = window.Theme.issues();
    const warn = window.Theme.warnings().map((w) => `Skipped ${w.file}: ${w.problem}`).concat(window.Theme.appWarnings().filter((w) => !issues.some((i) => i.text === w)));
    $('apWarn').innerHTML = warn.map((w) => `<div>${esc(w)}</div>`).join('') +
      issues.map((i) => `<div class="apissue"><span>${esc(i.text)}</span><span class="apfix"><button class="chip primary" data-cfix="fix">Fix it</button><button class="chip" data-cfix="keep">Keep my colors</button></span></div>`).join('');

    $('apAccent').value = P.accent || tokenOr('accent', BLACK);
    seg('apGlass', effGlass());
    seg('apNav', P.nav === 'sidebar' ? 'sidebar' : 'tabs');
    seg('apDens', P.density === 'compact' ? 'compact' : 'comfortable');
    const mode = P.bgMode || tokenOr('bg-mode', 'solid');
    seg('apBgMode', mode);
    $('apGlow').hidden = mode !== 'glow';
    $('apGlowBase').value = P.glowBase || tokenOr('glow-base', tokenOr('bg-solid', BLACK));
    ['1', '2', '3'].forEach((n) => { $('apGlow' + n).value = P['glow' + n] || tokenOr('glow-' + n, tokenOr('accent', BLACK)); });
    $('apSolid').hidden = mode !== 'solid';
    $('apGrad').hidden = mode !== 'gradient';
    $('apImg').hidden = mode !== 'image';
    $('apSolidC').value = P.bgSolid || tokenOr('bg-solid', BLACK);
    $('apGradA').value = P.bgGradA || tokenOr('bg-grad-a', BLACK);
    $('apGradB').value = P.bgGradB || tokenOr('bg-grad-b', BLACK);
    const tint = P.tint == null ? 70 : P.tint;
    $('apTint').value = tint;
    $('apTintV').textContent = tint + '%';
    $('apBlur').setAttribute('aria-pressed', !!P.blurImg);
    $('apGallery').innerHTML = gallery.map((g) => `<div class="g"><button data-img="${esc(g.name)}" aria-pressed="${P.bgImage === g.name}" aria-label="Use this image" style="background-image:url('${esc(g.url)}')"></button><button class="x" data-del="${esc(g.name)}" aria-label="Delete this image"><span>×</span></button></div>`).join('') || '<p class="sample">No images yet.</p>';
  }

  async function loadGallery() {
    try { gallery = (await apiJson('/api/themes/backgrounds', { cache: 'no-store' })).backgrounds || []; } catch (_) { gallery = []; }
    paintAppearance();
  }

  function showBrandPreview() {
    $('brPrev').hidden = !BR.logo;
    if (BR.logo) $('brPrev').src = BR.logo;
    $('brRemove').hidden = !BR.logo;
  }
  function openAppearance() {
    $('set').style.display = 'none';
    $('gear').setAttribute('aria-expanded', 'false');
    $('brTitle').value = BR.title === 'Joplin tasks' ? '' : BR.title;
    $('brSub').value = BR.subtitle || '';
    $('apmsg').textContent = canWrite() ? '' : 'Read-only: appearance works on this device, but branding and uploads will not save.';
    $('brFile').value = '';
    showBrandPreview();
    paintAppearance();
    $('apsheet').hidden = false;
    $('apdone').focus();
    loadGallery();
  }
  const closeAppearance = () => { $('apsheet').hidden = true; };
  const setP = (patch) => { Object.assign(P, patch); Object.keys(patch).forEach((k) => { if (patch[k] === undefined) delete P[k]; }); saveP(); refreshAppearance(); };

  $('apEdit').onclick = openAppearance;
  $('apsheet').addEventListener('click', (e) => { if (e.target === $('apsheet')) closeAppearance(); });
  $('apThemes').onclick = (e) => { const b = e.target.closest('[data-th]'); if (b) { P.th = b.dataset.th || undefined; if (!P.th) delete P.th; saveP(); window.Theme.use(P.th || ''); paintAppearance(); } };
  $('apAccent').oninput = (e) => setP({ accent: e.target.value });
  $('apAccentReset').onclick = () => setP({ accent: undefined });
  $('apGlass').onclick = (e) => { const b = e.target.closest('[data-v]'); if (b) setP({ glass: b.dataset.v }); };
  $('apNav').onclick = (e) => { const b = e.target.closest('[data-v]'); if (b) setP({ nav: b.dataset.v }); };
  $('apDens').onclick = (e) => { const b = e.target.closest('[data-v]'); if (b) setP({ density: b.dataset.v }); };
  $('apBgMode').onclick = (e) => { const b = e.target.closest('[data-v]'); if (b) setP({ bgMode: b.dataset.v }); };
  $('apSolidC').oninput = (e) => setP({ bgSolid: e.target.value });
  $('apSolidReset').onclick = () => setP({ bgSolid: undefined });
  $('apGlowBase').oninput = (e) => setP({ glowBase: e.target.value });
  ['1', '2', '3'].forEach((n) => { $('apGlow' + n).oninput = (e) => setP({ ['glow' + n]: e.target.value }); });
  $('apGlowReset').onclick = () => setP({ glowBase: undefined, glow1: undefined, glow2: undefined, glow3: undefined });
  $('apGradA').oninput = (e) => setP({ bgGradA: e.target.value });
  $('apGradB').oninput = (e) => setP({ bgGradB: e.target.value });
  $('apGradReset').onclick = () => setP({ bgGradA: undefined, bgGradB: undefined });
  $('apTint').oninput = (e) => setP({ tint: Number(e.target.value) });
  $('apBlur').onclick = () => setP({ blurImg: !P.blurImg });
  $('apFile').onchange = async () => {
    const f = $('apFile').files[0];
    if (!f) return;
    $('apmsg').textContent = '';
    if (f.size > 3 * 1024 * 1024) { $('apmsg').textContent = 'That image is over 3 MB. Pick a smaller one.'; $('apFile').value = ''; return; }
    const fd = new FormData();
    fd.append('file', f);
    try {
      const j = await apiJson('/api/themes/background', { method: 'POST', body: fd });
      P.bgImage = j.name; P.bgMode = 'image'; saveP();
      await loadGallery();
      refreshAppearance();
    } catch (e) { $('apmsg').textContent = 'Could not save the image. ' + e.message; }
    $('apFile').value = '';
  };
  $('apGallery').onclick = async (e) => {
    const pick = e.target.closest('[data-img]'), del = e.target.closest('[data-del]');
    if (pick) return setP({ bgImage: pick.dataset.img, bgMode: 'image' });
    if (del) {
      try {
        await apiJson('/api/themes/background/' + encodeURIComponent(del.dataset.del), { method: 'DELETE' });
        if (P.bgImage === del.dataset.del) { delete P.bgImage; saveP(); }
        await loadGallery();
        refreshAppearance();
      } catch (err) { $('apmsg').textContent = 'Could not delete. ' + err.message; }
    }
  };

  $('brFile').onchange = async () => {
    const f = $('brFile').files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('file', f);
    try { applyBrand({ ...BR, ...(await apiJson('/api/branding/logo', { method: 'POST', body: fd })) }); $('apmsg').textContent = 'Logo saved.'; showBrandPreview(); }
    catch (e) { $('apmsg').textContent = 'Could not save the logo. ' + e.message; }
    $('brFile').value = '';
  };
  $('brRemove').onclick = async () => {
    try { applyBrand({ ...BR, ...(await apiJson('/api/branding/logo', { method: 'DELETE' })) }); $('apmsg').textContent = 'Logo removed.'; showBrandPreview(); }
    catch (e) { $('apmsg').textContent = 'Could not remove the logo. ' + e.message; }
  };
  $('apdone').onclick = async () => {
    const title = $('brTitle').value.trim(), sub = $('brSub').value.trim();
    const changed = (title || 'Joplin tasks') !== BR.title || sub !== (BR.subtitle || '');
    if (changed) {
      try {
        const j = await apiJson('/api/branding', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, subtitle: sub }) });
        applyBrand({ ...BR, ...j });
      } catch (e) { $('apmsg').textContent = 'Could not save branding. ' + e.message; return; }
    }
    closeAppearance();
  };

  // ── Card swipe (phone): right = Done, left = Defer sheet. Done has the amber undo; Defer opens the date menu. ──
  // Swipes that start on a card belong to the card; columns change with the pills, the tabs or a swipe elsewhere.
  // While a finger is on a card, render() waits (see cardGesture): a redraw would replace the card under the finger,
  // and touch events stay on the removed node, so the swipe would never finish. A reload that lands mid-swipe (the
  // server synced) draws when the finger lifts. The cap keeps a lost touchend from ever blocking drawing for good.
  let cs = null;
  function endGesture() {
    if (cs) { cs.card.style.transform = ''; delete cs.card.dataset.sw; }
    cs = null;
    S.touching = false;
  }
  document.addEventListener('touchstart', (e) => {
    const card = e.target.closest('.card');
    endGesture();
    if (!card || card.classList.contains('done') || S.selecting || !isPhone() || e.touches.length !== 1 || e.target.closest('button,a,input')) return;
    cs = { card, x: e.touches[0].clientX, y: e.touches[0].clientY, on: false };
    S.touching = true; S.touchAt = Date.now();
  }, { passive: true });
  document.addEventListener('touchmove', (e) => {
    if (!cs) return;
    const dx = e.touches[0].clientX - cs.x, dy = e.touches[0].clientY - cs.y;
    if (!cs.on && Math.abs(dy) > 12 && Math.abs(dy) > Math.abs(dx)) { endGesture(); if (S.dirty) render(); return; }   // a scroll, not a swipe
    if (Math.abs(dx) > 14) { cs.on = true; cs.card.style.transform = `translateX(${Math.max(-90, Math.min(90, dx * 0.6))}px)`; cs.card.dataset.sw = dx > 0 ? 'done' : 'defer'; }
  }, { passive: true });
  document.addEventListener('touchend', (e) => {
    if (!cs) return;
    const { card } = cs, dx = e.changedTouches[0].clientX - cs.x, was = cs.on;
    endGesture();
    const t = was && Math.abs(dx) >= 90 ? S.tasks.find((x) => x.id === card.dataset.id) : null;
    if (!t) { if (S.dirty) render(); return; }
    if (!canWrite()) { if (S.dirty) render(); return note('Read-only: log in to edit', true); }
    if (dx > 0) change([{ task: t, op: 'done' }], 'Marked done');   // change() draws, the deferred reload included
    else { if (S.dirty) render(); openMenu([t], document.querySelector(`.card[data-id="${CSS.escape(t.id)}"]`) || card); }
  }, { passive: true });
  document.addEventListener('touchcancel', () => { if (!cs) return; endGesture(); if (S.dirty) render(); }, { passive: true });

  // ── Swipe (phone) ──────────────────────────────────────────────────────────
  function swipe(dir) { // dir > 0: finger moved left, go forward
    if (S.view === 'tasks') { if (dir < 0) openTab('board'); return; }
    if (S.view === 'today') {
      const order = TSECS.map((x) => x[0]), i = order.indexOf(S.tsec) + dir;
      if (i >= order.length) openTab('board'); else if (i >= 0) { S.tsec = order[i]; render(); }
      return;
    }
    const all = boardCols(), counts = {};
    all.forEach((c) => { counts[c.key] = colCount(filtered(), c); });
    const order = L.phoneColumns(all, counts).map((c) => c.key);
    const i = order.indexOf(S.mbucket) + dir;
    if (i < 0) return openTab('today');
    if (i < order.length) { S.mbucket = order[i]; render(); } else openTab('tasks');
  }
  let sx = 0, sy = 0, st = 0, swipeOk = false;
  const NO_SWIPE = '.pick,.menu,.bar,.msel,.set,.sheetwrap,.btool,.card,.hkpi,input,select';
  document.addEventListener('touchstart', (e) => {
    const t = e.touches[0];
    swipeOk = e.touches.length === 1 && isPhone() && !e.target.closest(NO_SWIPE);
    sx = t.clientX; sy = t.clientY; st = Date.now();
  }, { passive: true });
  document.addEventListener('touchend', (e) => {
    if (!swipeOk || S.dragging || document.querySelector('.sortable-chosen')) return;
    swipeOk = false;
    const t = e.changedTouches[0], dx = t.clientX - sx, dy = t.clientY - sy;
    if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.6 && Date.now() - st < 600) swipe(dx < 0 ? 1 : -1);
  }, { passive: true });

  // ── Start ──────────────────────────────────────────────────────────────────
  let wasPhone = isPhone(), wasNarrow = boardNarrow();
  addEventListener('resize', () => { if (wasPhone !== isPhone() || wasNarrow !== boardNarrow()) { wasPhone = isPhone(); wasNarrow = boardNarrow(); render(); } else { fitPills($('tpick')); } });
  if (document.fonts) document.fonts.ready.then(() => { fitPills($('tpick')); });
  applyPrefs();
  window.Theme.load();
  applyBrand(BR);
  showView(fromHash());
  fetchStatus();
  load();
  AR.start();
  pollSync();
  setInterval(pollSync, L.SYNC_POLL_MS);
  // Version (baked into the image at build): Settings footer and the title's tooltip.
  // The page remembers the build it loaded with (meta app-build). When /api/version names another commit, a deploy
  // happened: a tap-to-reload bar appears. Checked at start, when the tab comes back, and every 5 minutes.
  const loadedBuild = (document.querySelector('meta[name=app-build]') || {}).content || '';
  function checkVersion(first) {
    return linkFetch('/api/version', { cache: 'no-store' }).then((r) => r.json()).then((v) => {
      if (first) { $('verfoot').textContent = v.label || ''; $('ttl').title = v.label || ''; }
      if (L.newVersionAvailable(loadedBuild, v)) $('upd').hidden = false;
    }).catch((e) => { if (e.link) { S.link = e.link; renderHeader(); } });
  }
  $('upd').onclick = () => location.reload();
  checkVersion(true);
  setInterval(() => { if (!document.hidden) checkVersion(); }, L.VERSION_CHECK_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkVersion(); });
  setTimeout(() => renderHeader(), L.CHECKING_MAX_MS + 100);   // still Checking after 10 s: say it cannot reach the server
  setInterval(() => { if (!document.hidden) renderHeader(); }, 5000);   // keeps "12 s ago" current between polls
})();
