// Pure logic for the dashboard: dates, buckets, markdown, and the pending-write
// queue. No DOM, no fetch, so node --test can run it. Loaded as a plain script
// (window.Logic) and as a CommonJS module.
(function (root) {
  'use strict';

  const pad = (n) => String(n).padStart(2, '0');
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = (s) => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const add = (d, n) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() + n); return x; };
  const utc = (d) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  const diffDays = (from, to) => Math.round((utc(to) - utc(from)) / 864e5);
  const monday = (d) => add(d, -((d.getDay() + 6) % 7));
  const nextMonday = (d) => add(d, (8 - d.getDay()) % 7 || 7);
  const firstOfNextMonth = (d) => new Date(d.getFullYear(), d.getMonth() + 1, 1);

  // Board column for a due date (ISO string or null). Mirrors task_edit.bucket_for.
  function bucket(dueIso, today) {
    if (!dueIso) return 'nodate';
    const n = diffDays(today, parse(dueIso));
    if (n < 0) return 'overdue';
    if (n === 0) return 'today';
    if (n === 1) return 'tomorrow';
    if (n <= 6) return 'week';
    return 'later';
  }

  // Due date (ISO or null) a drop on a Board column sets.
  function dueForBucket(key, today) {
    switch (key) {
      case 'today': return iso(today);
      case 'tomorrow': return iso(add(today, 1));
      case 'week': return iso(add(today, 3));
      case 'later': return iso(add(today, 14));
      default: return null;
    }
  }

  // ── Board (one view: Overdue | days of the viewed week | Later) ────────────
  const firstWeek = (today) => monday(today);
  // The viewed week's Monday; never earlier than the current week.
  const clampWeek = (wk, today) => (diffDays(monday(today), monday(wk)) < 0 ? monday(today) : monday(wk));
  const dayKey = (d, today) => { const n = diffDays(today, d); return n === 0 ? 'today' : n === 1 ? 'tomorrow' : 'd:' + iso(d); };

  // Columns for the week starting wk. Overdue is pinned on every week. Days before today are
  // left out. Sat/Sun show when o.weekend is on or they have tasks (o.dues: Set of ISO dates
  // with tasks); today always shows. Later holds sections: 'later' (after the viewed week),
  // 'nodate', and 'before' (due between today and the viewed week, only when a later week is shown).
  function boardColumns(today, wk, o) {
    o = o || {};
    wk = clampWeek(wk || today, today);
    const dues = o.dues || new Set();
    const cols = o.showOverdue === false ? [] : [{ key: 'overdue', kind: 'overdue' }];
    for (let i = 0; i < 7; i++) {
      const d = add(wk, i), n = diffDays(today, d), dow = d.getDay();
      if (n < 0) continue;
      if (n > 0 && (dow === 0 || dow === 6) && !o.weekend && !dues.has(iso(d))) continue;
      cols.push({ key: dayKey(d, today), kind: 'day', date: iso(d), n });
    }
    if (o.showLater !== false) {
      const sections = ['later', 'nodate'];
      if (diffDays(monday(today), wk) > 0) sections.push('before');
      cols.push({ key: 'later', kind: 'later', from: iso(add(wk, 7)), sections });
    }
    return cols;
  }

  // Board toggles, per device. Overdue, Expand week and Later default ON when unset; Show weekend defaults OFF.
  const BOARD_PREFS = { bdOverdue: true, expand: true, bdLater: true, weekend: false };
  const boardPref = (prefs, key) => (prefs && prefs[key] != null ? !!prefs[key] : BOARD_PREFS[key]);
  const toggleBoardPref = (prefs, key) => ({ ...prefs, [key]: !boardPref(prefs, key) });
  // Phone pill row: one pill per column, but Overdue only when it is on (it is in cols) and has tasks.
  const phoneColumns = (cols, counts) => cols.filter((c) => c.kind !== 'overdue' || counts[c.key] > 0);

  // Which Board section a task's due date belongs to when week wk is viewed. Every open task has
  // exactly one: 'overdue' | a day key | 'later' | 'nodate' | 'before'.
  function boardKey(dueIso, today, wk) {
    if (!dueIso) return 'nodate';
    wk = clampWeek(wk || today, today);
    const due = parse(dueIso);
    if (diffDays(today, due) < 0) return 'overdue';
    if (diffDays(wk, due) < 0) return 'before';
    if (diffDays(wk, due) > 6) return 'later';
    return dayKey(due, today);
  }
  // The column (key) a section key lives in.
  const columnOf = (key) => (key === 'nodate' || key === 'before' ? 'later' : key);

  // Due date a drop sets, or undefined if the target takes no drops. section: 'later' | 'nodate' | 'before'.
  function dueForColumn(col, section) {
    if (col.kind === 'day') return col.date;
    if (col.kind === 'later') return section === 'nodate' ? null : section === 'before' ? undefined : col.from;
    return undefined;
  }

  // Layout. Expanded columns are minmax(COL_MIN_PX, WEEK_MAX_PX), leftover width stays on the right.
  // Expand week on: every day is a full column; the board scrolls sideways if they do not fit.
  // Off: empty days (not today, not opened by the user) collapse to rails only when needed, furthest
  // day first; if full columns still do not fit they narrow down to COL_FLOOR_PX so nothing scrolls.
  const RAIL_PX = 56, COL_MIN_PX = 168, COL_FLOOR_PX = 100, COL_MAX_PX = 560, NARROW_COL_PX = 240, BOARD_NARROW_BELOW = 900;
  function boardTracks(cols, counts, o) {
    o = o || {};
    const width = o.width > 0 ? o.width : Infinity, gap = o.gap || 0, n = cols.length;
    const collapsed = new Set();
    if (o.expandWeek === false) {
      const empty = cols.filter((c) => c.kind === 'day' && c.key !== 'today' && !(counts[c.key] > 0) && !(o.expanded && o.expanded.has(c.key)));
      const need = (k) => (n - k) * COL_MIN_PX + k * RAIL_PX + (n - 1) * gap;
      for (const c of empty.reverse()) { if (need(collapsed.size) <= width) break; collapsed.add(c.key); }
    }
    const full = n - collapsed.size;
    let min = COL_MIN_PX;
    if (o.expandWeek === false && full) {
      const avail = width - collapsed.size * RAIL_PX - (n - 1) * gap;
      min = Math.max(COL_FLOOR_PX, Math.min(COL_MIN_PX, Math.floor(avail / full)));
    }
    const scroll = full * min + collapsed.size * RAIL_PX + (n - 1) * gap > width;
    return { tracks: cols.map((c) => ({ key: c.key, collapsed: collapsed.has(c.key) })), min, scroll };
  }
  // grid-template-columns. overKey: a rail a card is dragged over opens for the drop.
  function trackTemplate(layout, overKey) {
    return layout.tracks.map((t) => (t.collapsed && t.key !== overKey ? RAIL_PX + 'px' : `minmax(${layout.min}px,${COL_MAX_PX}px)`)).join(' ');
  }
  // 'narrow' (phone layout: one column at a time) below 900px, else 'wide'.
  const boardMode = (width) => (width < BOARD_NARROW_BELOW ? 'narrow' : 'wide');
  // Card actions move into a ... menu when a column is this narrow.
  const actionsCollapsed = (colWidth) => colWidth < NARROW_COL_PX;

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // Task title to safe HTML: escape first, then allow bold, italic and code.
  // Links keep their text only.
  function mdInline(s) {
    let h = esc(s);
    h = h.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '$1');
    h = h.replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, (m, a, b) => `<strong>${a || b}</strong>`);
    h = h.replace(/(^|[^*])\*([^*\s][^*]*)\*(?!\*)/g, '$1<em>$2</em>');
    h = h.replace(/`([^`]+)`/g, '<code>$1</code>');
    return h;
  }

  const byDue = (a, b) => (a.due || '9999').localeCompare(b.due || '9999') || a.title.localeCompare(b.title);

  // The one filter every view and every chip count uses. f: {owner, nb, sub, hideDone}.
  // owner null or '' means Everyone. A task with several owners matches each of them. nb is a root notebook;
  // sub is a sub-notebook below it and matches its whole subtree (the ID is anywhere on the task's path).
  function filterTasks(tasks, f) {
    f = f || {};
    return tasks.filter((t) =>
      (!f.owner || (t.owners || ['Unassigned']).includes(f.owner)) &&
      (!f.nb || t.notebook_id === f.nb) &&
      (!f.sub || (t.notebook_path_ids || []).includes(f.sub)) &&
      !(f.hideDone && t.done)).sort(byDue);
  }

  // Notebook paths below the root, compared segment by segment (so "A / B" sorts right after "A").
  function pathCmp(a, b) {
    for (let i = 0; i < Math.min(a.length, b.length); i++) {
      const c = a[i].localeCompare(b[i], undefined, { sensitivity: 'base' });
      if (c) return c;
    }
    return a.length - b.length;
  }
  const pathIds = (t) => (t.notebook_path_ids && t.notebook_path_ids.length ? t.notebook_path_ids : [t.notebook_id || '']);
  const pathTitles = (t) => (t.notebook_path_titles && t.notebook_path_titles.length ? t.notebook_path_titles : [t.notebook_name || 'No notebook']);

  // Second chip row once a root chip is picked: every sub-notebook below the root (any depth) with open tasks in
  // its subtree for the owner filter, labelled with the path below the root, in path order. The selected one
  // stays with a count of 0 when the owner filter empties it. Only notebooks seen on tasks appear, and hidden
  // notebooks never send tasks, so they never get a chip. [{id, label, count}]
  function subChips(tasks, rootId, owner, selected) {
    if (!rootId) return [];
    const under = (tasks || []).filter((t) => t.notebook_id === rootId);
    const info = new Map();
    for (const t of under) {
      const ids = pathIds(t), titles = pathTitles(t);
      ids.forEach((id, i) => { if (i > 0 && !info.has(id)) info.set(id, { id, titles: titles.slice(1, i + 1), count: 0 }); });
    }
    for (const t of filterTasks(under, { owner })) {
      if (t.done) continue;
      pathIds(t).forEach((id, i) => { if (i > 0) info.get(id).count++; });
    }
    return [...info.values()].filter((c) => c.count > 0 || c.id === selected)
      .sort((a, b) => pathCmp(a.titles, b.titles))
      .map((c) => ({ id: c.id, label: c.titles.join(' / '), count: c.count }));
  }

  // Tasks > Notebook subgroups for one root section: tasks directly in the root first (labelled with the root),
  // then one per notebook a task sits in, labelled with its path below the root, in path order.
  function nbSubgroups(tasks, rootName, todayIso) {
    const subs = new Map();
    for (const t of tasks) {
      const ids = pathIds(t), titles = pathTitles(t), direct = ids.length < 2;
      const key = direct ? ids[0] : ids[ids.length - 1];
      if (!subs.has(key)) subs.set(key, { key, name: direct ? rootName : titles.slice(1).join(' / '), titles: direct ? [] : titles.slice(1), direct, tasks: [] });
      subs.get(key).tasks.push(t);
    }
    return [...subs.values()]
      .sort((a, b) => (b.direct - a.direct) || pathCmp(a.titles, b.titles))
      .map((g) => ({ key: g.key, name: g.name, direct: g.direct, tasks: g.tasks.slice().sort(byDue), count: g.tasks.length, overdue: g.tasks.filter((t) => t.due && t.due < todayIso).length }));
  }

  // Open tasks by Board column key. Every open task is in exactly one.
  function partition(tasks, today, wk) {
    const out = {};
    for (const t of tasks) {
      if (t.done) continue;
      const k = boardKey(t.due, today, wk);
      (out[k] = out[k] || []).push(t);
    }
    return out;
  }

  // Initials circle: one of AV_COUNT palette colors per person, from a hash of the normalized name
  // (case and spacing do not matter), so a person keeps their color everywhere. Colors are the
  // --av-1..--av-8 tokens (light-dark pairs in app.css, AA-checked per theme).
  const AV_COUNT = 8;
  const normName = (n) => String(n || '').trim().replace(/\s+/g, ' ').toLowerCase();
  function personHue(name) {
    let h = 5381;
    for (const ch of normName(name)) h = ((h * 33) ^ ch.codePointAt(0)) >>> 0;
    return (h % AV_COUNT) + 1;
  }
  function initials(name) {
    const w = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!w.length) return '?';
    const first = [...w[0]][0], last = w.length > 1 ? [...w[w.length - 1]][0] : '';
    return (first + last).toUpperCase();
  }

  // ── Today: KPI strip and the Highest-impact card ──────────────────────────
  // KPI counts are open tasks. view: tasks after the owner and notebook filters (what the Board
  // shows). ownerFree: tasks after the notebook filter only, for Unassigned (it is a person, so
  // the owner chip must not hide it). Due this week = due today through Sunday, i.e. the Board's
  // day columns for the current week.
  function kpis(view, today, ownerFree) {
    const sunday = add(monday(today), 6);
    const openTasks = view.filter((t) => !t.done && t.due);
    const n = (t) => diffDays(today, parse(t.due));
    return {
      today: openTasks.filter((t) => n(t) === 0).length,
      overdue: openTasks.filter((t) => n(t) < 0).length,
      week: openTasks.filter((t) => n(t) >= 0 && diffDays(sunday, parse(t.due)) <= 0).length,
      unassigned: (ownerFree || view).filter((t) => !t.done && (t.owners || ['Unassigned']).includes('Unassigned')).length,
    };
  }

  // Highest-impact rule (tune it here, documented in docs/HANDOFF.md). Open tasks only, ranked by:
  //   1. tier: overdue, then due today, then due later this week, then dated later, then no date
  //   2. within overdue: older first (more days overdue)
  //   3. shared tasks first (more owners = more people waiting on it)
  //   4. earlier due date, then title (stable)
  const IMPACT_TIERS = ['overdue', 'today', 'week', 'later', 'nodate'];
  function impactTier(t, today) {
    if (!t.due) return 4;
    const d = diffDays(today, parse(t.due));
    if (d < 0) return 0;
    if (d === 0) return 1;
    return diffDays(add(monday(today), 6), parse(t.due)) <= 0 ? 2 : 3;
  }
  function highestImpact(tasks, today) {
    const open = tasks.filter((t) => !t.done);
    if (!open.length) return null;
    const owners = (t) => (t.owners || []).filter((o) => o !== 'Unassigned').length;
    const age = (t) => (t.due ? -diffDays(today, parse(t.due)) : 0);
    const best = open.slice().sort((a, b) =>
      impactTier(a, today) - impactTier(b, today)
      || (impactTier(a, today) === 0 ? age(b) - age(a) : 0)
      || owners(b) - owners(a)
      || (a.due || '9999').localeCompare(b.due || '9999')
      || a.title.localeCompare(b.title))[0];
    const tier = IMPACT_TIERS[impactTier(best, today)];
    const parts = [];
    if (tier === 'overdue') { const a = age(best); parts.push(`Overdue ${a} day${a === 1 ? '' : 's'}`); }
    else if (tier === 'today') parts.push('Due today');
    else if (tier === 'week') parts.push('Next due this week');
    else if (tier === 'later') parts.push('Nothing due sooner');
    else parts.push('Nothing is dated, so the first by title');
    const o = owners(best);
    if (o > 1) parts.push(`shared by ${o} owners`);
    return { task: best, tier, reason: parts.join(', ') };
  }

  // What Today shows. One meaning per column, a task never appears twice, and every column's count
  // equals the cards in it:
  //   Due today  = open tasks due today (= the Due today tile = the Board's Today column).
  //   Overdue    = open overdue tasks, oldest first (= the Overdue tile = the Board's Overdue column).
  //   Coming up  = tomorrow and the rest of the next 6 days. Schedule is calendar events only.
  // The highest-impact task stays in its own column (Overdue or Due today), sorted to the top, with a
  // "Start here" badge and reason. If it is neither overdue nor due today there is no badge.
  function todayModel(view, today, ownerFree) {
    const k = kpis(view, today, ownerFree);
    const open = view.filter((t) => !t.done && t.due);
    const hi = highestImpact(view, today);
    const start = hi && (hi.tier === 'overdue' || hi.tier === 'today') ? hi : null;
    const first = (list) => (start ? list.slice().sort((a, b) => (b.id === start.task.id) - (a.id === start.task.id)) : list);
    const n = (t) => diffDays(today, parse(t.due));
    const byTitle = (a, b) => a.title.localeCompare(b.title);
    const dueToday = first(open.filter((t) => n(t) === 0).sort(byTitle));
    const overdue = first(open.filter((t) => n(t) < 0).sort((a, b) => a.due.localeCompare(b.due) || byTitle(a, b)));
    return {
      kpis: k, start,
      dueToday: { count: dueToday.length, items: dueToday },
      overdue: { count: overdue.length, items: overdue },
      coming: { tomorrow: open.filter((t) => n(t) === 1).sort(byTitle), week: open.filter((t) => n(t) >= 2 && n(t) <= 6).sort(byDue) },
    };
  }

  // ── Auto-refresh ───────────────────────────────────────────────────────────
  // Re-fetch every intervalMs() (0 = off). A check runs every pollMs; a refresh is due once the interval has
  // passed since the last attempt, and runs only when nothing is in the way: tab visible and busy() false.
  // A due refresh that is blocked stays due and runs on the first check after the block ends. A failed
  // refresh counts as an attempt, so the retry is one interval later. Coming back to a hidden tab refreshes
  // at once when the last good data is older than the interval.
  //   o: {intervalMs(), busy(), hidden(), run(), now(), setEvery(fn, ms), clearEvery(h), pollMs}
  //   run() resolves true (data loaded), false (failed) or null (did not start, nothing counted).
  function createAutoRefresh(o) {
    const poll = o.pollMs || 5000;
    const setE = o.setEvery || ((fn, ms) => setInterval(fn, ms));
    const clearE = o.clearEvery || ((h) => clearInterval(h));
    let lastTry = o.now(), lastOk = lastTry, handle = null, running = false, owed = false;

    // Returns what happened: 'off' | 'hidden' | 'wait' | 'busy' | 'running' | 'ok' | 'failed' | 'skipped'.
    async function check(due) {
      const every = o.intervalMs();
      if (!(every > 0)) return 'off';
      if (o.hidden()) return 'hidden';
      if (running) return 'running';
      if (!due && !owed && o.now() - lastTry < every) return 'wait';
      if (o.busy()) { owed = true; return 'busy'; }
      owed = false;
      running = true;
      let res;
      try { res = await o.run(); } catch (_) { res = false; } finally { running = false; }
      if (res == null) return 'skipped';
      note(res !== false);
      return res !== false ? 'ok' : 'failed';
    }
    // Every load, manual ones too, restarts the cycle.
    function note(ok) { lastTry = o.now(); if (ok) lastOk = lastTry; }
    return {
      start() { if (handle == null) handle = setE(() => { check(false); }, poll); },
      stop() { if (handle != null) { clearE(handle); handle = null; } },
      check, note,
      onVisible() { const every = o.intervalMs(); return every > 0 && o.now() - lastOk >= every ? check(true) : Promise.resolve('wait'); },
      lastOk: () => lastOk,
    };
  }

  // What a load does to the page. A failed load (Joplin unreachable, network error) never replaces good data:
  // the screen keeps its tasks, notebooks and chips and only the status changes.
  function loadResult(prevData, d) {
    if (d && d.connected) return { data: d, error: null };
    const err = (d && d.error) || 'Cannot reach Joplin.';
    return { data: prevData && prevData.connected ? prevData : d, error: err };
  }
  // Connection dot and text. ok: green. A failed refresh with data still on screen: amber, last good time.
  // fmtClock: ISO time to "HH:MM".
  function connStatus(o) {
    const d = o.data, host = (d && d.joplin_host) || 'joplin';
    if (d && d.connected && !o.error) return { cls: 'ok', text: `Connected · ${host} · fetched ${o.fmtClock(d.fetched_at)}` };
    if (d && d.connected) return { cls: 'warn', text: `Refresh failed · last good ${o.fmtClock(d.fetched_at)}` };
    return d ? { cls: 'bad', text: 'Not connected' } : { cls: 'wait', text: 'Connecting…' };
  }

  // Write access as last reported by the server. Only an answer that states can_write changes it: a failed
  // Joplin read, a network error or a page still loading keeps what we knew (null: not known yet).
  function accessFrom(prev, resp) {
    return resp && typeof resp.can_write === 'boolean' ? resp.can_write : (prev == null ? null : prev);
  }

  // Settings rows: {joplin, access, calendar}, each {value, note}. Unknown reads "Checking…", never a negative,
  // so nothing says "Not connected", "Read-only" or "not set" before the server has said so.
  // o: {data, error, access, session (/api/status body or null), fmtClock}.
  function settingsRows(o) {
    const lp = linkProblem(o.link, !o.data && !o.session && o.access == null, o.waitedMs || 0);
    if (lp) {
      const out = lp.kind === 'signed-out';
      const row = { value: out ? 'Signed out' : "Can't reach", note: out ? 'The sign-in session ended. Tap Sign in.' : lp.reason };
      return { joplin: row, access: { ...row }, calendar: { ...row }, link: { kind: lp.kind, button: out ? 'Sign in' : 'Retry' } };
    }
    const d = o.data, s = o.session || (d && typeof d.calendar_configured === 'boolean' ? d : null);
    const host = (s && s.joplin_host) || (d && d.joplin_host) || 'joplin';
    const loaded = !!(d && d.connected);
    const joplin = loaded && !o.error ? { value: 'Connected', note: host }
      : loaded ? { value: 'Refresh failed', note: `${o.error} Last good ${o.fmtClock(d.fetched_at)}.` }
        : o.error ? { value: 'Not connected', note: o.error }
          : { value: 'Checking…', note: host };
    // A Cloudflare Access login (s.access: {email, allowed, logout}) names the account and offers Sign out.
    const sso = s && s.access && s.access.email ? s.access : null;
    const who = sso ? `Signed in as ${sso.email} (Google via Cloudflare Access)` : '';
    const access = o.access == null ? { value: 'Checking…', note: '' }
      : sso && sso.allowed && o.access ? { value: 'Logged in', note: who, signout: sso.logout }
        : o.access ? { value: 'Logged in', note: s && s.auth_required === false ? 'This server needs no key' : 'Log in once per device with your key link' }
          : sso ? { value: 'Read-only', note: `${who}. This account cannot edit.`, signout: sso.logout }
            : { value: 'Read-only', note: 'Open your key link on this device to edit' };
    const cal = (d && d.calendar) || {};
    const src = (s && s.calendar_source) || 'iCal feed';
    let calendar;
    if (!s) calendar = { value: 'Checking…', note: '' };
    else if (!s.calendar_configured) calendar = { value: 'Not set', note: 'No calendar link. Add one with Edit.' };
    else if (loaded && cal.error) calendar = { value: 'Error', note: cal.error };
    else if (loaded) { const n = (cal.today || []).length; calendar = { value: 'OK', note: `${src} · ${n} ${n === 1 ? 'meeting' : 'meetings'} today` }; }
    else calendar = { value: 'Set', note: src };
    return { joplin, access, calendar };
  }

  // ── Phone tap safety ───────────────────────────────────────────────────────
  // A popup (menu, sheet, Settings) opened by a tap takes a tap only when that touch started at least
  // TAP_GUARD_MS after it opened: the rest of the opening touch (pointerup, click, a finger bounce) never
  // lands on an item. Keyboard clicks (detail 0) always pass. openedAt null: not a tracked popup.
  const TAP_GUARD_MS = 300;
  function tapAllowed(o) {
    if (o.keyboard || o.openedAt == null) return true;
    if (o.downAt == null) return false;
    return o.downAt - o.openedAt >= (o.guardMs == null ? TAP_GUARD_MS : o.guardMs);
  }
  // Where a popup menu goes: below its button when it fits, else above, never over the button (plus MENU_GAP),
  // so no item is under the finger that opened it. a: button rect, m: {width, height}, vp: {w, h, top, bottom}
  // where top and bottom are the bands to keep clear (header edge, bottom nav). maxHeight set when it must scroll.
  const MENU_GAP = 12;
  function menuPlace(a, m, vp) {
    const top0 = vp.top == null ? 8 : vp.top, bot = vp.h - (vp.bottom == null ? 8 : vp.bottom);
    const left = Math.max(8, Math.min(a.left, vp.w - m.width - 8));
    const below = bot - (a.bottom + MENU_GAP), above = a.top - MENU_GAP - top0;
    if (m.height <= below) return { left, top: a.bottom + MENU_GAP, maxHeight: null };
    if (m.height <= above) return { left, top: a.top - MENU_GAP - m.height, maxHeight: null };
    if (below >= above) return { left, top: a.bottom + MENU_GAP, maxHeight: Math.max(0, Math.floor(below)) };
    return { left, top: top0, maxHeight: Math.max(0, Math.floor(above)) };
  }
  // Date sheet quick picks: Tomorrow, Monday (next), Next week (same weekday), No date.
  function quickDates(today) {
    return [
      { k: 'tomorrow', label: 'Tomorrow', iso: iso(add(today, 1)) },
      { k: 'mon', label: 'Mon', iso: iso(nextMonday(today)) },
      { k: 'nextweek', label: 'Next week', iso: iso(add(today, 7)) },
      { k: 'none', label: 'No date', iso: null },
    ];
  }

  // ── Server sync (headless Joplin) ──────────────────────────────────────────
  // st: /api/sync-status. The headless Joplin writes it after every sync, at least every 5 minutes.
  const SYNC_STALE_MS = 10 * 60 * 1000;
  const SYNC_POLL_MS = 15 * 1000;
  const SYNC_NOW_POLL_MS = 2000;
  const SYNC_NOW_TIMEOUT_MS = 60 * 1000;
  const SYNC_REASONS = { change: 'a change in Joplin', timer: 'the 5-minute timer', manual: 'Sync now', startup: 'a server restart', tasksync: 'a Task Sync update' };
  const ms = (isoStr) => { const t = Date.parse(isoStr || ''); return Number.isNaN(t) ? null : t; };

  // "12 s ago" under a minute, then "3 min ago", "2 h ago", "1 d ago". A server clock slightly ahead reads 0 s.
  function syncAge(ageMs) {
    const s = Math.max(0, Math.floor(ageMs / 1000));
    if (s < 60) return `${s} s ago`;
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
  }

  // ── Can the page reach its own server? ─────────────────────────────────────
  // Behind Cloudflare Access an expired or missing login does not give our JSON back: the browser is sent to the
  // Access login page. Seen from fetch() that is a redirect, a CORS failure (a thrown TypeError), HTML where JSON
  // was expected, or a 401/403 HTML page. All of them mean "signed out", not "offline".
  // o: {threw, probe ('redirect' | 'network' | 'ok' | null: what a redirect:manual probe of /api/version saw),
  //     aborted, status, redirected, type, contentType}.
  // Returns {kind: 'ok' | 'signed-out' | 'unreachable' | 'http', reason}. 'http' is our own JSON error: callers handle it.
  function classifyFetch(o) {
    if (o.threw) {
      if (o.probe === 'redirect') return { kind: 'signed-out', reason: 'The sign-in session ended.' };
      if (o.aborted) return { kind: 'unreachable', reason: 'No answer from the server in 15 s.' };
      return { kind: 'unreachable', reason: o.probe === 'ok' ? 'The request failed, the server is answering.' : 'No network, or the server is down.' };
    }
    const json = /json/i.test(o.contentType || '');
    if (o.type === 'opaqueredirect' || o.redirected) return { kind: 'signed-out', reason: 'The sign-in session ended.' };
    if (!json && (o.status === 200 || o.status === 401 || o.status === 403)) return { kind: 'signed-out', reason: 'The sign-in session ended.' };
    if (!json && o.status >= 500) return { kind: 'unreachable', reason: `The server answered HTTP ${o.status}.` };
    if (!json) return { kind: 'http', reason: `HTTP ${o.status}` };
    return { kind: o.status >= 200 && o.status < 300 ? 'ok' : 'http', reason: o.status >= 200 && o.status < 300 ? '' : `HTTP ${o.status}` };
  }

  // Longest a first load may read "Checking\u2026". After that the page says it cannot reach the server.
  const CHECKING_MAX_MS = 10 * 1000;
  // The link problem to show, or null. link: what a failed fetch set ({kind, reason}); unknown: nothing has
  // answered yet; waitedMs: time since the page started.
  function linkProblem(link, unknown, waitedMs) {
    if (link && (link.kind === 'signed-out' || link.kind === 'unreachable')) return { kind: link.kind, reason: link.reason || '', confirmed: true };
    if (unknown && waitedMs >= CHECKING_MAX_MS) return { kind: 'unreachable', reason: 'No answer from the server yet.', confirmed: false };
    return null;
  }

  // ── Header status: the Joplin and Sync tiles (phone), the detailed line (desktop) and the popover ──
  // One state per part: ok (green), warn (amber: stale or retrying), bad (red: failed), wait (grey: not known yet).
  // A state always has its own glyph and words, never only a color. Unknown is wait, never bad.
  const ST_GLYPH = { ok: '\u2713', warn: '!', bad: '\u2715', wait: '\u2026' };

  // Sync tile state from /api/sync-status: null when the server has no sync status (nothing to show),
  // wait before the first answer, bad when the last sync errored, warn when it is over 10 minutes old.
  function syncState(st, nowMs) {
    if (st == null) return 'wait';
    const at = st.available ? ms(st.finished_at) : null;
    if (at == null) return null;
    if (!st.ok) return 'bad';
    return nowMs - at > SYNC_STALE_MS ? 'warn' : 'ok';
  }

  // o: {data, error, sync, nowMs, syncing, fmtClock (HH:MM), fmtClockSec (HH:MM:SS)}. Returns
  //  tiles:   {joplin, sync|null}, each {state, glyph, label, title}: label is the tile's own text (Joplin / Sync 17:53)
  //  line:    [{part (joplin|sync|lists), state, glyph, text}] the desktop line, one pill per part
  //  popover: [{title, state, glyph, lines}] the three parts, any error text last in its part
  function statusModel(o) {
    const d = o.data, st = o.sync, now = o.nowMs;
    const lp = linkProblem(o.link, !d && !(d && d.connected), o.waitedMs || 0);
    if (lp) {
      const out = lp.kind === 'signed-out';
      const state = out || lp.confirmed ? 'bad' : 'warn';
      const label = out ? 'Signed out, tap to sign in' : "Can't reach server";
      const joplin = { state, glyph: ST_GLYPH[state], label, title: out ? 'Signed out. Tap to sign in.' : `Can't reach server. ${lp.reason}` };
      const popover = out ? [] : [{ title: 'Server', state, glyph: ST_GLYPH[state], lines: ["Can't reach server", `Reason: ${lp.reason}`], retry: true }];
      return { tiles: { joplin, sync: null }, line: [{ part: 'joplin', state, glyph: ST_GLYPH[state], text: out ? 'Signed out \u00b7 tap to sign in' : `Can't reach server \u00b7 ${lp.reason}` }], popover, action: out ? 'signin' : 'retry' };
    }
    const host = (d && d.joplin_host) || 'joplin';
    const cs = connStatus({ data: d, error: o.error, fmtClock: o.fmtClock });
    const j = cs.cls;
    const jFetch = d && d.fetched_at ? o.fmtClock(d.fetched_at) : '';
    const joplin = { state: j, glyph: ST_GLYPH[j], label: j === 'wait' ? 'Checking\u2026' : 'Joplin', title: cs.text };

    let ss = o.syncing ? 'wait' : syncState(st, now);
    const at = st && st.available ? ms(st.finished_at) : null;
    let sync = null;
    if (ss) {
      const label = o.syncing ? 'Syncing\u2026' : ss === 'wait' ? 'Checking\u2026' : `Sync ${o.fmtClock(st.finished_at)}`;
      sync = { state: ss, glyph: ST_GLYPH[ss], label, title: o.syncing ? 'Waiting for the server to sync with Joplin' : '' };
    }
    const ts = st && st.tasksync && st.tasksync.finished_at ? st.tasksync : null;
    const tsState = ts ? (ts.ok ? 'ok' : 'bad') : null;

    const line = [{ part: 'joplin', state: j, glyph: ST_GLYPH[j], text: j === 'wait' ? 'Joplin \u2026 checking' : `Joplin ${ST_GLYPH[j]}` }];
    if (j === 'wait') { /* nothing more to say yet */ } else if (d && d.fetched_at && j !== 'bad') {
      line.push({ part: 'joplin', state: j, glyph: '', text: j === 'warn' ? `refresh failed, last good ${jFetch}` : `fetched ${jFetch}` });
    } else if (j === 'bad') line.push({ part: 'joplin', state: j, glyph: '', text: 'not connected' });
    if (o.syncing) line.push({ part: 'sync', state: 'wait', glyph: '', text: 'Syncing\u2026' });
    else if (ss === 'wait') line.push({ part: 'sync', state: 'wait', glyph: '', text: 'Server sync \u2026 checking' });
    else if (ss) {
      const head = st.ok ? 'Server synced' : 'Server sync failed';
      line.push({ part: 'sync', state: ss, glyph: ST_GLYPH[ss], text: `${head} ${o.fmtClockSec(st.finished_at)}${ss === 'ok' ? '' : ' ' + ST_GLYPH[ss]}` });
      line.push({ part: 'sync', state: ss, glyph: '', text: syncAge(now - at) });
    }
    if (ts) line.push({ part: 'lists', state: tsState, glyph: ST_GLYPH[tsState], text: `Lists ${o.fmtClock(ts.finished_at)}${ts.ok ? '' : ' ' + ST_GLYPH.bad}` });

    const jLines = [`Host ${host}`];
    if (jFetch) jLines.push(`Last fetch ${o.fmtClockSec(d.fetched_at)}`);
    jLines.push(j === 'ok' ? 'Connected' : j === 'warn' ? 'Retrying: the last good data is on screen' : j === 'bad' ? 'Not connected' : 'Checking\u2026');
    if (o.error) jLines.push(`Error: ${o.error}`);
    const popover = [{ title: 'Joplin', state: j, glyph: ST_GLYPH[j], lines: jLines }];

    if (ss && ss !== 'wait' && st && st.available) {
      const sl = [`${st.ok ? 'Server synced' : 'Server sync failed'} ${o.fmtClockSec(st.finished_at)}`,
        `Reason: ${SYNC_REASONS[st.reason] || 'unknown'}`, syncAge(now - at)];
      if (st.ok) sl.push(`${st.fetched || 0} fetched, ${st.updated || 0} updated`);
      if (ss === 'warn') sl.push('No sync for over 10 minutes');
      if (st.error) sl.push(`Error: ${st.error}`);
      popover.push({ title: 'Server sync', state: ss, glyph: ST_GLYPH[ss], lines: sl });
    } else if (ss) popover.push({ title: 'Server sync', state: ss, glyph: ST_GLYPH[ss], lines: [o.syncing ? 'Syncing\u2026' : 'Checking\u2026'] });
    if (ts) {
      const n = ts.notes_written || 0;
      const ll = [`Lists ${ts.ok ? 'updated' : 'update failed'} ${o.fmtClockSec(ts.finished_at)} (Task Sync)`, `${n} ${n === 1 ? 'note' : 'notes'} written`];
      if (ts.error) ll.push(`Error: ${ts.error}`);
      popover.push({ title: 'Lists', state: tsState, glyph: ST_GLYPH[tsState], lines: ll });
    }
    return { tiles: { joplin, sync }, line, popover, action: null };
  }

  // A new build is live: /api/version names a different commit than the page loaded with. An unreadable
  // answer, or a page that does not know its build, never says so. A build without a commit reads "dev".
  function newVersionAvailable(loaded, v) {
    if (!loaded || !v || typeof v !== 'object') return false;
    return (v.commit || 'dev') !== loaded;
  }
  const VERSION_CHECK_MS = 5 * 60 * 1000;

  // True when a sync finished after the one the data on screen came from.
  function syncAdvanced(seenIso, st) {
    const seen = ms(seenIso), at = st && st.available ? ms(st.finished_at) : null;
    return seen != null && at != null && at > seen;
  }

  // Sync now, one poll: 'done' once a sync that started after the request has finished, 'timeout' after
  // 60 s, else 'waiting'. requestedAt: the server's time of the request; startMs/nowMs: browser clock.
  function syncNowStep(o) {
    const req = ms(o.requestedAt), st = o.status;
    const started = st && st.available ? ms(st.started_at) : null;
    if (req != null && started != null && started >= req && !st.pending) return 'done';
    return o.nowMs - o.startMs >= SYNC_NOW_TIMEOUT_MS ? 'timeout' : 'waiting';
  }
  function syncNowMessage(step, st) {
    if (step === 'timeout') return 'Sync now timed out after 60 s. The server did not finish a sync; try again or check the joplin container.';
    if (step !== 'done') return 'Syncing…';
    return st && st.ok ? 'Server synced' : `Server sync failed: ${(st && st.error) || 'unknown error'}`;
  }
  // Data auto-refresh interval while the server reports its syncs: re-reads come from new syncs instead.
  // refreshSeconds 0 turns both off.
  function autoRefreshMs(refreshSeconds, syncLive) {
    const rs = refreshSeconds != null ? refreshSeconds : 300;
    if (!(rs > 0)) return 0;
    return syncLive ? 24 * 3600 * 1000 : rs * 1000;
  }

  // ── Today: Schedule states ─────────────────────────────────────────────────
  // events: [{title, start_h, end_h, all_day, ...}] (hours as decimals); nowH: the time now, same units.
  //   past     ended (end <= now). All-day events are never past.
  //   current  start <= now < end. Every overlapping one. Never for all-day or 6-hour-plus blocks.
  //   next     the first timed event that starts after now, whether or not something is current.
  //   badge    'All day' for all-day events, 'Ongoing' for a 6-hour-plus block that is under way.
  // line: where the thin Now line goes. {kind:'across', index, frac} through the first current event at its
  // proportional height; {kind:'between', index} before items[index] (items.length = at the bottom); null
  // when there is no timed event at all.
  const LONG_BLOCK_H = 6;
  function scheduleModel(events, nowH) {
    const evs = (events || []).slice().sort((a, b) => (b.all_day - a.all_day) || a.start_h - b.start_h || a.end_h - b.end_h);
    const long = (e) => e.all_day || e.end_h - e.start_h >= LONG_BLOCK_H;
    const mins = (h) => Math.max(1, Math.round(h * 60));
    const items = evs.map((e) => {
      const past = !e.all_day && e.end_h <= nowH;
      const current = !long(e) && e.start_h <= nowH && nowH < e.end_h;
      const badge = e.all_day ? 'All day' : long(e) && !past && e.start_h <= nowH ? 'Ongoing' : null;
      return { ...e, past, current, next: false, badge, endsIn: current ? mins(e.end_h - nowH) : null, startsIn: null };
    });
    const nx = items.find((i) => !i.all_day && !i.past && i.start_h > nowH);
    if (nx) { nx.next = true; nx.startsIn = mins(nx.start_h - nowH); }
    let line = null;
    if (items.some((i) => !i.all_day)) {
      const cur = items.findIndex((i) => i.current);
      if (cur >= 0) line = { kind: 'across', index: cur, frac: (nowH - items[cur].start_h) / (items[cur].end_h - items[cur].start_h) };
      else {
        const i = items.findIndex((x) => !x.all_day && x.start_h > nowH);
        line = { kind: 'between', index: i < 0 ? items.length : i };
      }
    }
    return { items, line };
  }
  // "17 min", "1 h 20 min", "2 h".
  const fmtMins = (n) => (n < 60 ? `${n} min` : `${Math.floor(n / 60)} h${n % 60 ? ` ${n % 60} min` : ''}`);

  // Header tile click. On Today, Due today and Overdue scroll to that column (no tab change);
  // everything else opens the Board on the current week.
  function kpiTarget(view, id) {
    if (view === 'today' && (id === 'today' || id === 'overdue')) return { kind: 'scroll', section: id };
    return { kind: 'board', owner: id === 'unassigned' ? 'Unassigned' : null, bucket: id === 'overdue' ? 'overdue' : id === 'unassigned' ? null : 'today', overdueOn: id === 'overdue' };
  }

  // Summary line. On Today it carries the greeting: "Good evening, Jason · 103 open, 2 overdue".
  function summaryLine(greeting, me, owner, sum) {
    const who = owner === me ? '' : (owner || 'Everyone') + ' · ';
    return `${greeting}, ${me} · ${who}${sum.open} open, ${sum.overdue} overdue`;
  }

  // Owner chips: ME first, then others by count, then Everyone.
  function ownerCounts(tasks, me) {
    const counts = {};
    tasks.forEach((t) => (t.owners || ['Unassigned']).forEach((o) => { counts[o] = (counts[o] || 0) + 1; }));
    const others = Object.keys(counts).filter((n) => n !== me).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
    return { counts, others, total: tasks.length };
  }

  // Chips for the filter bar: Everyone, me, Unassigned, then the top `top` others by open
  // count, the rest under More. tasks: open tasks (already filtered by notebook).
  // hidden: names kept off the chips (display only; their tasks still count under Everyone).
  function ownerChips(tasks, o) {
    const me = o.me || 'Jason', top = o.top == null ? 8 : o.top;
    const hidden = new Set((o.hidden || []).map((n) => String(n).toLowerCase()));
    const { counts, total } = ownerCounts(tasks, me);
    const others = Object.keys(counts)
      .filter((n) => n !== me && n !== 'Unassigned' && !hidden.has(n.toLowerCase()))
      .sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
    const shown = others.slice(0, top);
    if (o.selected && others.includes(o.selected) && !shown.includes(o.selected)) shown.push(o.selected);
    const row = (n) => ({ name: n, count: counts[n] });
    return {
      everyone: total, me: counts[me] || 0, unassigned: counts.Unassigned || 0,
      shown: shown.map(row), more: others.filter((n) => !shown.includes(n)).map(row),
    };
  }

  // Names offered by the Assign picker: me first, then by task count. Never Unassigned.
  function knownPeople(tasks, me) {
    const counts = {};
    tasks.forEach((t) => (t.owners || []).forEach((o) => { if (o !== 'Unassigned') counts[o] = (counts[o] || 0) + 1; }));
    const names = Object.keys(counts).filter((n) => n !== me).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
    return [me, ...names];
  }

  // Owner pickers. byNb: the server's {notebook id: {name: {open, total}}} (done tasks included).
  const addStat = (map, name, st) => { const e = map[name] || (map[name] = { open: 0, total: 0 }); e.open += st.open; e.total += st.total; };
  const statItems = (map) => Object.keys(map).map((name) => ({ name, open: map[name].open, total: map[name].total }));
  const hiddenSet = (hidden) => new Set((hidden || []).map((n) => String(n).toLowerCase()));

  // near: me, then every owner in the root notebooks of `scopeRoots` (union), counts inside those notebooks.
  // rest: every other owner, counts outside them. A name is never dropped for looking like another name.
  function pickerGroups(byNb, scopeRoots, me, hidden) {
    const hide = hiddenSet(hidden), roots = new Set(scopeRoots || []);
    const near = {}, rest = {};
    Object.keys(byNb || {}).forEach((nb) => {
      Object.keys(byNb[nb]).forEach((name) => {
        if (name === 'Unassigned' || name === me || hide.has(name.toLowerCase())) return;
        addStat(roots.has(nb) ? near : rest, name, byNb[nb][name]);
      });
    });
    Object.keys(near).forEach((n) => delete rest[n]);
    const mine = { name: me, open: 0, total: 0 };
    roots.forEach((nb) => { const st = byNb && byNb[nb] && byNb[nb][me]; if (st) { mine.open += st.open; mine.total += st.total; } });
    return { near: [mine, ...statItems(near)], rest: statItems(rest), restCount: Object.keys(rest).length };
  }

  // Owners to browse: one notebook, or all notebooks when nbId is empty. Hidden owners left out.
  function nbOwners(byNb, nbId, hidden) {
    const hide = hiddenSet(hidden), m = {};
    Object.keys(byNb || {}).forEach((nb) => {
      if (nbId && nb !== nbId) return;
      Object.keys(byNb[nb]).forEach((name) => { if (name !== 'Unassigned' && !hide.has(name.toLowerCase())) addStat(m, name, byNb[nb][name]); });
    });
    return statItems(m);
  }

  // Notebook ids to offer under Everyone else: not the current ones, with at least one visible owner, A to Z by name.
  function browseNotebooks(byNb, notebooks, scopeRoots, hidden) {
    const skip = new Set(scopeRoots || []);
    return Object.keys(notebooks || {}).filter((id) => !skip.has(id) && nbOwners(byNb, id, hidden).length)
      .sort((a, b) => notebooks[a].name.localeCompare(notebooks[b].name)).map((id) => ({ id, ...notebooks[id] }));
  }

  // Every name on a task (not Unassigned, `me` included) with open and total counts and a hidden flag.
  // extra: names to list even when no task has them yet (a merge target typed by hand).
  // stats: the server's {name: {open, total}} over every task in the notes, done ones included. Without it
  // the counts come from `tasks`, which only holds open tasks and those done today.
  function peopleList(tasks, hidden, extra, stats) {
    const hide = new Set((hidden || []).map((n) => String(n).toLowerCase()));
    const st = {};
    (extra || []).forEach((n) => { st[n] = st[n] || { open: 0, total: 0 }; });
    if (stats) Object.keys(stats).forEach((o) => { if (o !== 'Unassigned') st[o] = { open: stats[o].open, total: stats[o].total }; });
    else {
      tasks.forEach((t) => (t.owners || []).forEach((o) => {
        if (o === 'Unassigned') return;
        const e = st[o] || (st[o] = { open: 0, total: 0 });
        e.total++;
        if (!t.done) e.open++;
      }));
    }
    return Object.keys(st).map((name) => ({ name, open: st[name].open, total: st[name].total, count: st[name].total, hidden: hide.has(name.toLowerCase()) }))
      .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  }

  // 'az': A to Z, case-insensitive. 'count': most open tasks first, then most in total, then A to Z.
  function sortNames(items, mode) {
    const az = (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
    return items.slice().sort(mode === 'count' ? (a, b) => (b.open || 0) - (a.open || 0) || (b.total || 0) - (a.total || 0) || az(a, b) : az);
  }

  const letterOf = (name) => { const c = String(name).trim().charAt(0).toUpperCase(); return c >= 'A' && c <= 'Z' ? c : '#'; };

  // A to Z jump bar: every letter, with has=false for letters no name starts with ('#' only when needed).
  function jumpBar(items) {
    const have = new Set(items.map((i) => letterOf(i.name)));
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map((letter) => ({ letter, has: have.has(letter) }));
    if (have.has('#')) letters.push({ letter: '#', has: true });
    return letters;
  }

  const editDistance = (a, b) => {
    const d = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
    for (let j = 1; j <= b.length; j++) d[0][j] = j;
    for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    return d[a.length][b.length];
  };

  // Two single names (4+ letters each) look alike when one letter was inserted, dropped or changed
  // (Siva/Shiva), or when they start the same three letters and differ by two edits (Katie/Katy).
  const alikeTokens = (a, b) => {
    if (a.length < 4 || b.length < 4) return false;
    const d = editDistance(a, b);
    return d <= 1 || (d <= 2 && a.slice(0, 3) === b.slice(0, 3));
  };

  // Existing owners a typed name looks like: case or spacing differences, same first name, one name
  // inside the other, or a small typo. Only ever a hint: nothing is merged for the user.
  // existing: [{name, open, total}]. Returns the same items with a reason, most tasks first.
  function similarOwners(name, existing) {
    const norm = (x) => String(x).toLowerCase().replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean);
    const nt = norm(name), nj = nt.join(''), nf = nt[0] || '';
    const out = [];
    (existing || []).forEach((e) => {
      if (e.name === name || e.name === 'Unassigned') return;
      const et = norm(e.name), ej = et.join('');
      if (!nj || !ej) return;
      let reason = '';
      if (ej === nj) reason = 'same name, different spelling';
      else if (et[0] === nf) reason = 'same first name';
      else if (Math.min(nj.length, ej.length) >= 3 && (ej.includes(nj) || nj.includes(ej))) reason = 'one name contains the other';
      else {
        const m = Math.min(nj.length, ej.length), dist = editDistance(nj, ej);
        if (m >= 3 && dist <= (m >= 8 ? 2 : 1)) reason = 'almost the same spelling';
        else if (nt.some((a) => et.some((b) => alikeTokens(a, b)))) reason = 'almost the same spelling';   // "Siva" vs "Shiva Kumar"
      }
      if (reason) out.push({ ...e, reason });
    });
    return out.sort((a, b) => (b.total || 0) - (a.total || 0) || a.name.localeCompare(b.name));
  }

  // New hidden list after one toggle: case-insensitive, no duplicates, other entries kept as they are.
  function toggleHidden(hidden, name, on) {
    const k = String(name).toLowerCase();
    const rest = (hidden || []).filter((n) => String(n).toLowerCase() !== k);
    return on ? [...rest, name] : rest;
  }

  // Merge targets offered for the ticked names: only those names, the fullest (longest) first and preselected.
  function mergeTargets(ticked) {
    return ticked.slice().sort((a, b) => b.length - a.length || a.localeCompare(b));
  }

  // Can the merge go ahead? At least 2 names ticked and a valid target ('to' is a ticked name or typed text).
  function mergeReady(ticked, to) {
    if ((ticked || []).length < 2) return { ok: false, error: '' };
    const t = String(to || '').trim();
    if (!t) return { ok: false, error: '' };
    const c = checkOwnerName(t);
    if (!c.ok) return { ok: false, error: c.error };
    const src = ticked.filter((f) => f.toLowerCase() !== c.name.toLowerCase());
    return src.length ? { ok: true, from: src, to: c.name } : { ok: false, error: '' };
  }

  // Type-ahead: case-insensitive substring match on a name list.
  const searchNames = (names, q) => { const k = String(q || '').trim().toLowerCase(); return k ? names.filter((n) => n.toLowerCase().includes(k)) : names; };

  // Open Unassigned tasks a bulk assign can change. Native Joplin to-dos have no owner field.
  function bulkTargets(tasks) {
    const open = tasks.filter((t) => !t.done && (t.owners || []).includes('Unassigned'));
    return { tasks: open.filter((t) => !String(t.id).startsWith('todo-')), native: open.filter((t) => String(t.id).startsWith('todo-')).length };
  }

  // Same rules as the server's clean_owner_name, for the ones the picker can check at once.
  function checkOwnerName(raw) {
    const n = String(raw == null ? '' : raw).trim();
    if (!n) return { ok: false, error: 'Type a name' };
    if (n.length > 60) return { ok: false, error: 'Name is too long (max 60 characters)' };
    if (/[,;()<>\u0000-\u001f]/.test(n)) return { ok: false, error: 'Name cannot contain commas, semicolons, brackets or line breaks' };
    if (n.toLowerCase() === 'unassigned') return { ok: false, error: 'Pick a person, not Unassigned' };
    return { ok: true, name: n };
  }

  // After a bulk write, show the new owner at once on every task whose note was written and not skipped.
  function applyBulkLocal(all, tasks, doneNotes, skippedTexts, name) {
    const ids = new Set(tasks.filter((t) => doneNotes.has(t.note_id) && !skippedTexts.has(t.text)).map((t) => t.id));
    all.forEach((t) => { if (ids.has(t.id)) t.owners = applyOwnerChange(t.owners, 'set', undefined, name); });
    return ids.size;
  }

  // Bulk assign preview: lines the user left unticked. Keys are "note id:tid", the server's own.
  const lineKey = (t) => t.note_id + ':' + t.id;
  // Notes and line count left once `left` (a Set of keys) is out of the plan.
  function bulkRemaining(plan, left) {
    const gone = {};
    left.forEach((k) => { const n = k.slice(0, k.indexOf(':')); gone[n] = (gone[n] || 0) + 1; });
    const notes = plan.notes.map((n) => ({ ...n, count: n.count - (gone[n.note_id] || 0) })).filter((n) => n.count > 0);
    return { lines: notes.reduce((a, n) => a + n.count, 0), notes };
  }

  const bulkPayload = (tasks, name) => ({ assign_to: name, tasks: tasks.map((t) => ({ id: t.id, note_id: t.note_id, text: t.text })) });

  // New owner list for a task after a change, shown at once while the write is held for undo.
  // Mirrors the server: 'set' replaces all, 'replace' swaps one name, 'add' appends one.
  // ── Tasks tab ──────────────────────────────────────────────────────────────
  // Every open task that matches the owner and notebook filters (the same Logic.filterTasks the header
  // tiles, chips and Board use) and the search box, whatever its date, in one of three groupings.
  const VIEWS = ['today', 'board', 'tasks'];
  const TASK_GROUPS = ['due', 'notebook', 'person'];
  // Old links: #plan was merged into Board, #people became Tasks.
  const viewFromHash = (h) => { const v = String(h || '').replace(/^#/, ''); return v === 'plan' ? 'board' : v === 'people' ? 'tasks' : VIEWS.includes(v) ? v : 'today'; };
  const taskGroup = (prefs) => (prefs && TASK_GROUPS.includes(prefs.tkGroup) ? prefs.tkGroup : 'due');

  // Due groups. This week is tomorrow through Sunday, so Today + This week is the header's This week tile
  // and Later starts where the Board's current week ends.
  const DUE_GROUPS = [['overdue', 'Overdue'], ['today', 'Today'], ['week', 'This week'], ['later', 'Later'], ['nodate', 'No date']];
  function dueGroup(dueIso, today) {
    if (!dueIso) return 'nodate';
    const n = diffDays(today, parse(dueIso));
    if (n < 0) return 'overdue';
    if (n === 0) return 'today';
    return diffDays(add(monday(today), 6), parse(dueIso)) <= 0 ? 'week' : 'later';
  }

  // Type-ahead on the task text (case-insensitive substring).
  const searchTasks = (tasks, q) => { const k = String(q || '').trim().toLowerCase(); return k ? tasks.filter((t) => String(t.title || '').toLowerCase().includes(k)) : tasks; };

  // {total, sections: [{key, name, color, count, overdue, tasks}]}. total counts each task once. Sections
  // with no tasks are left out. Every list is oldest due first, no date last, then by title.
  //   due:      Overdue, Today, This week, Later, No date.
  //   notebook: one per root notebook, A to Z, each with subs (see nbSubgroups).
  //   person:   one per owner, `me` first then A to Z. A shared task is under each named owner. With an
  //             owner chip picked, only that person's section.
  // o: {group, owner, nb, sub, q, me, hideDone}.
  function tasksModel(tasks, today, o) {
    o = o || {};
    const todayIso = iso(today);
    const list = searchTasks(filterTasks(tasks, { owner: o.owner, nb: o.nb, sub: o.sub, hideDone: o.hideDone }).filter((t) => !t.done), o.q);
    const secs = new Map();
    const put = (key, name, color, t) => {
      if (!secs.has(key)) secs.set(key, { key, name, color, tasks: [] });
      secs.get(key).tasks.push(t);
    };
    const group = TASK_GROUPS.includes(o.group) ? o.group : 'due';
    for (const t of list) {
      if (group === 'due') { const k = dueGroup(t.due, today); put(k, DUE_GROUPS.find((g) => g[0] === k)[1], null, t); }
      else if (group === 'notebook') put(t.notebook_id || '', t.notebook_name || 'No notebook', t.notebook_color || null, t);
      else for (const name of t.owners && t.owners.length ? t.owners : ['Unassigned']) { if (!o.owner || name === o.owner) put(name, name, null, t); }
    }
    let out = [...secs.values()];
    const az = (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
    if (group === 'due') out.sort((a, b) => DUE_GROUPS.findIndex((g) => g[0] === a.key) - DUE_GROUPS.findIndex((g) => g[0] === b.key));
    else if (group === 'notebook') out.sort(az);
    else out.sort((a, b) => ((b.key === o.me) - (a.key === o.me)) || az(a, b));
    out = out.map((s) => ({ ...s, tasks: s.tasks.slice().sort(byDue), count: s.tasks.length, overdue: s.tasks.filter((t) => t.due && t.due < todayIso).length }));
    if (group === 'notebook') out = out.map((s) => ({ ...s, subs: nbSubgroups(s.tasks, s.name, todayIso) }));
    return { total: list.length, sections: out };
  }

  // Collapsed sections, kept per device as ids "group:key". Returns the new list.
  const sectionId = (group, key) => group + ':' + key;
  // Saved list as read from storage: anything but a list of strings reads as nothing folded.
  const closedList = (raw) => (Array.isArray(raw) ? raw.filter((x) => typeof x === 'string') : []);
  const toggleClosed = (closed, id) => { const l = closedList(closed); return l.includes(id) ? l.filter((x) => x !== id) : [...l, id]; };
  // Tasks > Notebook subgroup fold id, under its root's section id.
  const subSectionId = (rootKey, subKey) => sectionId('notebook', rootKey) + '/' + subKey;

  // "Assign all shown to…" in the Unassigned view: live when something can be assigned, else disabled.
  function bulkButton(tasks) {
    const n = bulkTargets(tasks).tasks.length;
    return n ? { disabled: false, label: 'Assign all shown to…', count: n } : { disabled: true, label: 'Nothing to assign', count: 0 };
  }
  function applyOwnerChange(owners, mode, old, name) {
    const key = (n) => String(n).trim().toLowerCase();
    const dedupe = (list) => { const seen = new Set(); return list.filter((n) => !seen.has(key(n)) && seen.add(key(n))); };
    if (mode === 'replace') return dedupe(owners.map((n) => (key(n) === key(old) ? name : n)));
    if (mode === 'add') return dedupe([...owners, name]);
    return [name];
  }

  // Which owner button a card gets: Assign… (no owner), Reassign… (has one), none (native to-do).
  function ownerAction(t) {
    if (String(t.id).startsWith('todo-')) return null;
    return (t.owners || ['Unassigned']).includes('Unassigned') ? 'assign' : 'reassign';
  }

  // Reassign wording. Step 1 exists only when a task has more than one owner: "Replace which owner?"
  // with the current owners marked, plus a separate "Add another owner" action. One owner skips it.
  function reassignStep1(t) {
    if (ownerAction(t) !== 'reassign' || t.owners.length < 2) return null;
    return { title: 'Replace which owner?', names: t.owners.slice(), mark: 'current', extra: { label: 'Add another owner', hint: 'Keeps the current owners.' } };
  }
  // Title of the name picker. mode: 'set' (one owner), 'replace' (old = the owner chosen), 'add'.
  function reassignTitle(t, mode, old) {
    if (ownerAction(t) === 'assign') return 'Assign to…';
    if (mode === 'add') return 'Add another owner';
    return `Reassign ${mode === 'replace' ? old : t.owners[0]} to…`;
  }

  // Selection helpers (Select mode). Only open tasks can be selected.
  const pruneSelection = (ids, visible) => {
    const ok = new Set(visible.filter((t) => !t.done).map((t) => t.id));
    return [...ids].filter((id) => ok.has(id));
  };

  // What an owner change on a selection would do: which tasks get an owner, which have theirs
  // replaced (all of it, even a shared owner), and which cannot change (native to-dos).
  function selectionPlan(tasks) {
    const open = tasks.filter((t) => !t.done);
    const native = open.filter((t) => String(t.id).startsWith('todo-'));
    const rest = open.filter((t) => !String(t.id).startsWith('todo-'));
    const assign = rest.filter((t) => (t.owners || ['Unassigned']).includes('Unassigned'));
    const reassign = rest.filter((t) => !assign.includes(t)).map((t) => ({ task: t, from: t.owners.slice() }));
    return { assign, reassign, native: native.length, action: reassign.length ? 'reassign' : assign.length ? 'assign' : null };
  }

  // Open and overdue counts for one person (tasks already filtered by notebook).
  function ownerSummary(tasks, owner, today) {
    const mine = tasks.filter((t) => !t.done && (t.owners || []).includes(owner));
    return { open: mine.length, overdue: mine.filter((t) => bucket(t.due, today) === 'overdue').length };
  }
  const ownerLine = (name, s) => `${name} · ${s.open} open, ${s.overdue} overdue`;

  // ── Pending-write queue ────────────────────────────────────────────────────
  // Changes show at once but are held for windowMs. Undo cancels a batch
  // (nothing is written). A later change to the same task replaces the earlier
  // one. Sends run one at a time so two writes to one note never race.
  function createQueue(opts) {
    const windowMs = opts.windowMs == null ? 4000 : opts.windowMs;
    const setT = opts.setTimer || ((fn, ms) => setTimeout(fn, ms));
    const clearT = opts.clearTimer || ((h) => clearTimeout(h));
    const pending = new Map(); // task id -> item
    const committed = new Map(); // batch -> items already handed to send (or sendBeacon), still undoable
    let nextBatch = 1;
    let lastBatch = null;
    let chain = Promise.resolve();

    function markCommitted(item) {
      item.committed = true;
      if (!committed.has(item.batch)) committed.set(item.batch, []);
      committed.get(item.batch).push(item);
    }

    function send(item) {
      chain = chain
        .then(() => opts.send(item))
        .then((res) => opts.onResult(item, res, null), (err) => opts.onResult(item, null, err));
      return chain;
    }

    function commit(id) {
      const item = pending.get(id);
      if (!item) return Promise.resolve();
      pending.delete(id);
      markCommitted(item);
      return send(item);
    }

    return {
      // items: [{id, op, prev, ...anything the sender needs}]. Returns the batch id.
      push(items) {
        const batch = nextBatch++;
        for (const it of items) {
          const old = pending.get(it.id);
          if (old) { clearT(old.timer); it.prev = old.prev; }
          it.batch = batch;
          it.timer = setT(() => commit(it.id), windowMs);
          pending.set(it.id, it);
        }
        lastBatch = batch;
        committed.clear();   // only the latest batch can be undone
        return batch;
      },
      // Cancel a batch. Returns the cancelled items so the caller can restore item.prev.
      undo(batch) {
        const cancelled = [];
        for (const [id, it] of [...pending]) {
          if (it.batch === batch) { clearT(it.timer); pending.delete(id); cancelled.push(it); }
        }
        return cancelled;
      },
      // Undo the latest batch: held items are cancelled (nothing written); items already sent come back with
      // committed: true and the caller reverts them on the server (revert). Once only.
      undoLast() {
        if (lastBatch == null) return [];
        const out = this.undo(lastBatch).concat(committed.get(lastBatch) || []);
        committed.clear();
        lastBatch = null;
        return out;
      },
      // The undo window is over: nothing is undoable any more (pending writes still go out).
      expireUndo() { committed.clear(); lastBatch = null; },
      canUndo() { return lastBatch != null && ([...pending.values()].some((it) => it.batch === lastBatch) || committed.has(lastBatch)); },
      // Undo of a committed item, after any write still in flight (same chain, so the write lands first).
      revert(item) {
        chain = chain
          .then(() => opts.revert(item))
          .then((res) => opts.onRevert(item, res, null), (err) => opts.onRevert(item, null, err));
        return chain;
      },
      lastBatch() { return lastBatch; },
      // Window closes now for everything: hand each item to `fn` (sendBeacon) and clear.
      flushNow(fn) {
        const items = [...pending.values()];
        items.forEach((it) => clearT(it.timer));
        pending.clear();
        items.forEach((it) => { markCommitted(it); fn(it); });
        return items;
      },
      items() { return [...pending.values()]; },
      has(id) { return pending.has(id); },
      size() { return pending.size; },
      idle() { return chain; },
    };
  }

  // ── Color contrast (WCAG 2.x) ─────────────────────────────────────────────
  function rgbOf(c) {
    let h = String(c).trim().replace('#', '');
    if (h.length === 3 || h.length === 4) h = h.split('').map((x) => x + x).join('');
    if (!/^[0-9a-f]{6}([0-9a-f]{2})?$/i.test(h)) return null;
    return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  }
  function luminance(c) {
    const v = rgbOf(c);
    if (!v) return null;
    const [r, g, b] = v.map((x) => { const s = x / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  // Contrast ratio 1..21 of two hex colors, or null when either is not hex.
  function contrast(a, b) {
    const la = luminance(a), lb = luminance(b);
    if (la == null || lb == null) return null;
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }
  const AA = 4.5;
  // Light or dark text, whichever reads better on bg.
  function readableText(bg, light, dark) {
    const l = light || '#ffffff', d = dark || '#0f2a43';
    return (contrast(l, bg) || 0) >= (contrast(d, bg) || 0) ? l : d;
  }
  // rgba()/hex color laid over a hex background, as hex. Null if either cannot be read.
  function flatten(color, over) {
    const base = rgbOf(over);
    const m = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+))?\s*\)$/i.exec(String(color).trim());
    let rgb, a = 1;
    if (m) { rgb = [m[1], m[2], m[3]].map(Number); a = m[4] == null ? 1 : Number(m[4]); } else { rgb = rgbOf(color); }
    if (!rgb || !base) return null;
    return '#' + rgb.map((c, i) => Math.round(c * a + base[i] * (1 - a)).toString(16).padStart(2, '0')).join('');
  }

  // Token pairs every theme must keep at AA: [foreground, background].
  const THEME_PAIRS = [
    ['ink', 'bg'], ['body', 'bg'], ['mute', 'bg'], ['ink', 'panel'], ['body', 'panel'], ['mute', 'panel'],
    ['ink', 'card'], ['body', 'card'], ['mute', 'card'], ['accent', 'bg'], ['accent', 'card'],
    ['accent-ink', 'accent'], ['red', 'bg'], ['red', 'panel'], ['red', 'card'],
    ['header-ink', 'header-bg'], ['header-mute', 'header-bg'], ['header-active-ink', 'header-active-bg'],
    ['note-ink', 'note-bg'], ['tag-ink', 'tag-bg'],
    ['st-ok-ink', 'st-ok-bg'], ['st-warn-ink', 'st-warn-bg'], ['st-bad-ink', 'st-bad-bg'],
    ['undo-ink', 'undo-bg', 3], // icon, not text: 3:1
  ];
  // Pairs below AA for a token map. Skips pairs that are not plain hex.
  function failingPairs(tokens) {
    const bad = [];
    for (const [fg, bg, min] of THEME_PAIRS) {
      const r = contrast(tokens[fg], tokens[bg]);
      if (r != null && r < (min || AA)) bad.push({ fg, bg, ratio: Math.round(r * 100) / 100 });
    }
    // Text on a glass panel is read against the panel fill laid over the page background.
    const glass = flatten(tokens['glass-bg'], tokens.bg);
    if (glass) {
      for (const fg of ['ink', 'body', 'mute']) {
        const r = contrast(tokens[fg], glass);
        if (r != null && r < AA) bad.push({ fg, bg: 'glass-bg', ratio: Math.round(r * 100) / 100 });
      }
    }
    return bad;
  }

  // ── Appearance: a theme plus the per-device choices ───────────────────────
  const isHex = (c) => typeof c === 'string' && /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(c.trim());
  const BACK_BASE = 0.35, BACK_QUIET_MAX = 0.6;   // page-text backing: subtle default, and the most that is applied without Fix it

  // Glass levels: panel and card fill opacity, blur (px) and saturation. app.css carries the same numbers.
  const GLASS = { off: { panel: 1, card: 1, blur: 0, sat: 1 }, low: { panel: 0.65, card: 0.78, blur: 10, sat: 1.2 }, high: { panel: 0.42, card: 0.6, blur: 22, sat: 1.5 } };
  const GLASS_PHONE_BLUR_MAX = 12;
  const glassLevel = (pref, phone) => (pref === 'off' || pref === 'low' || pref === 'high' ? pref : (phone ? 'off' : 'low'));

  // Lowest fill opacity (from `start`, in 5% steps) at which every text color stays AA on the fill laid
  // over every backdrop color. Worst case = lightest glow behind the most see-through panel, and the
  // darkest one for dark text. Returns 1 when even a solid fill fails (the theme itself is the problem).
  function glassOpacity(fillColor, texts, backdrops, start) {
    const bds = (backdrops || []).filter(isHex);
    if (!isHex(fillColor) || !bds.length) return start;
    for (let a = start; a < 1 + 1e-9; a = Math.round((a + 0.05) * 100) / 100) {
      const ok = bds.every((bd) => {
        const f = flatten(`rgba(${rgbOf(fillColor).join(',')},${a})`, bd);
        return texts.every((c) => { const r = contrast(c, f); return r == null || r >= AA; });
      });
      if (ok) return a;
    }
    return 1;
  }

  // What to apply for a theme and the user's prefs. Pure.
  // vars: CSS custom properties to set on :root. layer: how to paint the background.
  function appearance(theme, p) {
    const t = theme.tokens, vars = {}, warnings = [];
    p = p || {};
    if (isHex(p.accent)) {
      const ink = readableText(p.accent, '#ffffff', '#0f2a43');
      vars.accent = p.accent; vars['accent-ink'] = ink;
      vars['header-active-bg'] = p.accent; vars['header-active-ink'] = ink;
      const worst = Math.min(contrast(p.accent, t.bg) || 21, contrast(p.accent, t.card) || 21);
      if (worst < AA) warnings.push(`This accent is hard to read as text on ${theme.name} (${worst.toFixed(1)}:1, 4.5:1 is the goal).`);
    }
    const modes = ['solid', 'gradient', 'glow', 'image'];
    const dflt = modes.includes(t['bg-mode']) ? t['bg-mode'] : 'solid';
    const mode = modes.includes(p.bgMode) ? p.bgMode : dflt;
    const glow = {
      base: isHex(p.glowBase) ? p.glowBase : (t['glow-base'] || t['bg-solid']),
      g1: isHex(p.glow1) ? p.glow1 : (t['glow-1'] || t.accent),
      g2: isHex(p.glow2) ? p.glow2 : (t['glow-2'] || t.accent),
      g3: isHex(p.glow3) ? p.glow3 : (t['glow-3'] || t.accent),
    };
    const layer = { mode, background: t['bg-solid'], image: null, tint: 0, blur: false, glow: null };
    let checked = [t['bg-solid']];
    if (mode === 'solid') {
      const c = isHex(p.bgSolid) ? p.bgSolid : t['bg-solid'];
      layer.background = c; checked = [c];
    } else if (mode === 'gradient') {
      const a = isHex(p.bgGradA) ? p.bgGradA : t['bg-grad-a'], b = isHex(p.bgGradB) ? p.bgGradB : t['bg-grad-b'];
      layer.background = `linear-gradient(180deg, ${a}, ${b})`; checked = [a, b];
    } else if (mode === 'glow') {
      layer.background = glow.base; layer.glow = glow;
      checked = [glow.base, glow.g1, glow.g2, glow.g3];
    } else {
      layer.image = typeof p.bgImage === 'string' && /^bg-[0-9a-f]{16}\.(jpg|png|webp)$/.test(p.bgImage) ? p.bgImage : null;
      const tint = p.tint == null ? 70 : Math.min(100, Math.max(0, Number(p.tint) || 0));
      layer.tint = layer.image ? tint / 100 : 0;
      layer.blur = !!p.blurImg;
      if (layer.image && tint < 40) warnings.push('A low tint can make text hard to read on a busy photo.');
    }
    // Text sitting directly on the page (summary line, toolbar, week title, hints, empty states) gets a
    // glass backing, so the user's colors never change. --ga-bg is its fill opacity: at least BACK_BASE on a
    // gradient or glow, and raised in 5% steps until the theme's text is AA over every backdrop color.
    const issues = [];
    let colorKey = '';
    if (mode !== 'image') {
      const half = (g) => flatten(`rgba(${(rgbOf(g) || [0, 0, 0]).join(',')},0.5)`, glow.base);   // a glow fades into the base: check at half strength
      const spots = mode === 'solid' ? [{ hex: checked[0], where: 'your background color' }]
        : mode === 'gradient' ? [{ hex: checked[0], where: 'the top of your gradient' }, { hex: checked[1], where: 'the bottom of your gradient' }]
        : [{ hex: glow.base, where: 'the base of your glow background' }, { hex: half(glow.g1), where: 'the top left glow' }, { hex: half(glow.g2), where: 'the bottom right glow' }, { hex: half(glow.g3), where: 'the center glow' }];
      const fill = t['glass-panel'] || t.panel, start = mode === 'solid' ? 0 : BACK_BASE;
      let need = start, worst = spots[0];
      for (const sp of spots) { const n = glassOpacity(fill, [t.ink, t.mute], [sp.hex], start); if (n > need + 1e-9) { need = n; worst = sp; } }
      const pickedKeys = ['bgSolid', 'bgGradA', 'bgGradB', 'glowBase', 'glow1', 'glow2', 'glow3'].filter((k) => isHex(p[k]));
      colorKey = [theme.id, mode, ...pickedKeys.map((k) => p[k])].join('|');
      const choice = p.contrast && p.contrast.key === colorKey ? p.contrast.choice : '';
      const applied = choice === 'fix' ? need : Math.min(need, BACK_QUIET_MAX);
      if (applied > 0) vars['ga-bg'] = Math.round(applied * 100) + '%';
      if (need > BACK_QUIET_MAX + 1e-9 && pickedKeys.length && !choice) {
        const text = `Summary line, toolbar and hints over ${worst.where} are hard to read.`;
        issues.push({ id: 'page-text', text });
        warnings.push(text);
      }
    }
    // Glass: if the backdrop colors would make text on a see-through panel hard to read, panels get more opaque.
    const lv = GLASS[glassLevel(p.glass, p.phone)];
    if (lv.panel < 1 && mode !== 'image') {
      const texts = [t.ink, t.body, t.mute];
      const need = glassOpacity(t['glass-panel'] || t.panel, texts, checked, lv.panel);
      const needHead = glassOpacity(t['header-bg'], [t['header-ink'], t['header-mute']], checked, lv.panel);
      const needCard = glassOpacity(t['glass-card'] || t.card, texts, checked, lv.card);
      if (need > lv.panel + 1e-9) vars['ga-panel'] = Math.round(need * 100) + '%';
      if (needHead > lv.panel + 1e-9) vars['ga-head'] = Math.round(needHead * 100) + '%';
      if (needCard > lv.card + 1e-9) vars['ga-card'] = Math.round(needCard * 100) + '%';
      const picked = ['bgSolid', 'bgGradA', 'bgGradB', 'glowBase', 'glow1', 'glow2', 'glow3'].some((k) => isHex(p[k]));
      if (picked && (vars['ga-panel'] || vars['ga-head'] || vars['ga-card'])) warnings.push('Those colors made text hard to read through the glass panels, so the panels are more opaque.');
    }
    return { vars, layer, warnings, issues, colorKey };
  }

  // Theme id for a stored preference: '' (auto) follows the OS, 'light'/'dark' are
  // the Brand themes, anything else is a theme id.
  function themeIdFor(pref, prefersDark) {
    if (pref === 'light') return 'brand-light';
    if (pref === 'dark') return 'brand-dark';
    if (pref) return String(pref);
    return prefersDark ? 'brand-dark' : 'brand-light';
  }

  // Per-device prefs saved by earlier builds. Orbit (removed) becomes Frost; old Plan keys map to their
  // Board equivalents (an existing Board value wins) or are dropped. Returns { prefs, changed }.
  const PLAN_KEYS = { planWeekend: 'weekend', planLater: 'bdLater', planOverdue: 'bdOverdue' };
  // Settings > Dashboard: notebooks and colors rows: each live root (A-Z) followed by its live sub-notebooks in
  // path order, indented by depth. live is GET /api/settings "_live" ({roots, subs}: the IDs Joplin has now); rows
  // come from it, never from settings keys alone, so entries kept for deleted or moved notebooks never show. No live
  // list (Joplin down) means no rows. Root rows carry subCount and subOff.
  function notebookRows(notebooks, subnotebooks, live) {
    if (!live || !Array.isArray(live.roots)) return [];
    const nbs = notebooks || {}, liveSubs = new Set(Array.isArray(live.subs) ? live.subs : []);
    const roots = live.roots.filter((id) => nbs[id] && typeof nbs[id] === 'object')
      .map((id) => [id, nbs[id]])
      .sort((a, b) => (a[1].label || a[0]).localeCompare(b[1].label || b[0]));
    const subs = Object.entries(subnotebooks || {}).filter(([id, c]) => c && typeof c === 'object' && liveSubs.has(id));
    const rows = [];
    for (const [id, c] of roots) {
      const root = { id, kind: 'root', label: c.label || id, enabled: c.enabled !== false, color: c.color || '', depth: 0, subCount: 0, subOff: 0 };
      rows.push(root);
      subs.filter(([, s]) => s.root === id)
        .sort((a, b) => {
          const pa = (a[1].path || '').split(' / '), pb = (b[1].path || '').split(' / ');
          for (let i = 0; i < Math.min(pa.length, pb.length); i++) {
            const c = pa[i].localeCompare(pb[i]);
            if (c) return c;
          }
          return pa.length - pb.length;
        })
        .forEach(([sid, s]) => {
          const parts = (s.path || s.label || sid).split(' / ');
          const enabled = s.enabled !== false;
          rows.push({ id: sid, kind: 'sub', root: id, label: s.label || parts[parts.length - 1], path: s.path || '', enabled, depth: Math.max(1, parts.length - 1) });
          root.subCount++;
          if (!enabled) root.subOff++;
        });
    }
    return rows;
  }

  // ── Joplin: 00 notes (Kanban) (Task Sync's views config) ─────────────────────
  // Same rules as joplin_common/views.py, tested on the same fixture (joplin_common/fixtures/routing.json).
  const KV_VIEWS = ['task_list', 'kanban', 'weekly'];
  const KV_FLAGS = [...KV_VIEWS, 'include_subnotebooks'];
  const kvSelected = (c) => !!c && typeof c === 'object' && KV_VIEWS.some((k) => c[k] === true);

  // notebooks: [{id, title, parent_id}]; views: {id: flags}. Returns {id: {home: id|null, also: [ids]}}:
  // home = nearest selected notebook at or above; also = selected ancestors above home with
  // include_subnotebooks on, nearest first. Nothing under a root titled Trash gets views.
  function kanbanRouting(notebooks, views) {
    const parents = {}, titles = {};
    for (const nb of notebooks || []) { parents[nb.id] = nb.parent_id || ''; titles[nb.id] = nb.title; }
    const chainUp = (id) => {
      const out = [], seen = new Set();
      for (let cur = id; cur && cur in parents && !seen.has(cur); cur = parents[cur]) { out.push(cur); seen.add(cur); }
      return out;
    };
    const eff = {};
    for (const [id, c] of Object.entries(views || {})) {
      const ch = chainUp(id);
      if (kvSelected(c) && ch.length && titles[ch[ch.length - 1]] !== 'Trash') eff[id] = c;
    }
    const out = {};
    for (const id of Object.keys(parents)) {
      const home = chainUp(id).find((i) => i in eff) || null;
      const also = home ? chainUp(home).slice(1).filter((i) => i in eff && eff[i].include_subnotebooks === true) : [];
      out[id] = { home, also };
    }
    return out;
  }

  // The one line under a notebook in the panel: where its tasks' 00 notes go.
  function kanbanRouteText(route, titleOf) {
    if (!route || !route.home) return 'no 00 notes';
    const t = `home: ${titleOf(route.home)}`;
    return route.also.length ? `${t} · also in: ${route.also.map(titleOf).join(', ')}` : t;
  }

  // Views a save turns off: [{id, views: ['task_list', ...]}]. Their 00 notes are deleted on the next pass.
  function kanbanRemovals(before, after) {
    const names = { task_list: 'Task List', kanban: 'Kanban', weekly: 'Weekly' };
    const out = [];
    for (const [id, c] of Object.entries(before || {})) {
      const now = (after || {})[id] || {};
      const off = KV_VIEWS.filter((k) => c && c[k] === true && now[k] !== true).map((k) => names[k]);
      if (off.length) out.push({ id, views: off });
    }
    return out;
  }

  // Collapsed root row text: "12 sub-notebooks, 7 off".
  function subSummary(count, off) {
    return `${count} sub-notebook${count === 1 ? '' : 's'}, ${off} off`;
  }

  // Per-device open roots in the notebook sheet (dashPrefs.nbOpen): { rootId: true }. Anything else reads as closed.
  function nbOpenState(raw) {
    const out = {};
    if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
      for (const [k, v] of Object.entries(raw)) if (v === true) out[k] = true;
    }
    return out;
  }
  function setNbOpen(state, id, open) {
    const out = nbOpenState(state);
    if (open) out[id] = true;
    else delete out[id];
    return out;
  }

  // Calendar keyword/domain lists after the sheet is saved: shown rows set or clear their own entry; entries for
  // notebooks the sheet does not show (deleted, or moved under another notebook) are kept as they were.
  function mergeCalendarLists(saved, shownIds, edits) {
    const out = {};
    for (const [k, v] of Object.entries(saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {})) out[k] = v;
    for (const id of shownIds) {
      if (edits[id] && edits[id].length) out[id] = edits[id];
      else delete out[id];
    }
    return out;
  }

  function migratePrefs(raw) {
    const src = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
    const prefs = {};
    let changed = raw != null && src !== raw;
    for (const k of Object.keys(src)) {
      if (k in PLAN_KEYS) {
        changed = true;
        if (!(PLAN_KEYS[k] in src) && typeof src[k] === 'boolean') prefs[PLAN_KEYS[k]] = src[k];
      } else if (/^plan/i.test(k)) {
        changed = true;
      } else if (k === 'th' && src[k] === 'orbit') {
        changed = true;
        prefs.th = 'frost';
      } else prefs[k] = src[k];
    }
    return { prefs, changed };
  }

  // Settings > Calendar sheet. st: GET /api/calendar (never holds the link itself). fmtWhen: ISO -> "Dec 11, 09:30".
  // rows: [label, value] pairs; note: what Remove link does or where the link comes from; canRemove: a link saved here.
  function calendarSheetModel(st, fmtWhen) {
    const s = st || {};
    if (!s.set) {
      return { rows: [['Status', 'Off'], ['Link', 'Not set']], canRemove: false,
        note: 'No calendar. Paste a Google Calendar link below and save it.' };
    }
    const days = s.window_days || 14;
    const status = s.error ? 'Not connected' : s.last_ok_at ? 'Connected' : 'Not fetched yet';
    const rows = [['Status', status], ['Calendar', s.name || '(no name in the feed)'],
      ['Link', s.source === 'file' ? 'Set here' : 'Set in the server env file'],
      ['Last fetch', s.last_ok_at ? fmtWhen(s.last_ok_at) : 'Never'],
      ['Events', s.events == null ? 'Unknown' : `${s.events} in the next ${days} days`]];
    if (s.error) rows.push(['Last error', s.error]);
    const note = s.source === 'file'
      ? (s.env_fallback ? 'Remove link goes back to the link in the server env file.' : 'Remove link turns the calendar off.')
      : 'Using the link from the server env file (GCAL_ICAL_URL). A link saved here replaces it.';
    return { rows, note, canRemove: s.source === 'file' };
  }

  // Joplin: 00 notes (Kanban) sheet: when Task Sync last ran and when a change will apply. st: the status from
  // GET /api/task-sync/views. Missing, no next_run_at, or next_run_at more than 5 min ago: Task Sync is not reporting.
  const KV_STALE_MS = 5 * 60 * 1000;
  function kanbanPassLines(st, nowMs, fmtClock) {
    const s = st && st.available ? st : null;
    const last = s ? `Task Sync last ran ${fmtClock(s.finished_at)}${s.ok ? '' : ' (failed: ' + (s.error || 'see its log') + ')'}.` : null;
    const t = s && s.next_run_at ? Date.parse(s.next_run_at) : NaN;
    const fresh = Number.isFinite(t) && nowMs - t <= KV_STALE_MS;
    const at = fresh ? fmtClock(s.next_run_at) : '';
    return {
      last, fresh,
      next: fresh ? `Changes apply at the next pass, about ${at}.` : "Task Sync hasn't reported recently.",
      saved: fresh ? `Saved. Applies at about ${at}.` : "Saved. Task Sync hasn't reported recently.",
    };
  }

  // Settings > Task lists. "Lists updated 12:27:25 · nudge · 3 notes written" from last-tasksync.json
  // (fmtSec: ISO time to HH:MM:SS), or the failure with its error. null last: nothing reported yet.
  const TL_REASONS = { timer: 'timer', nudge: 'nudge', manual: 'manual' };
  function taskListsLine(last, fmtSec) {
    if (!last || !last.finished_at) return 'Lists: no update reported yet.';
    const at = fmtSec(last.finished_at), why = TL_REASONS[last.reason] || 'timer';
    if (!last.ok) return `Lists update failed ${at} \u00b7 ${why}${last.error ? ' \u00b7 ' + last.error : ''}`;
    const n = last.notes_written || 0;
    return `Lists updated ${at} \u00b7 ${why} \u00b7 ${n} ${n === 1 ? 'note' : 'notes'} written`;
  }

  // Check the form before it is sent: { ok, settings } or { ok: false, error }. The server checks again.
  function taskListsCheck(form, bounds) {
    const num = (v) => (typeof v === 'string' ? (/^\s*\d+\s*$/.test(v) ? Number(v) : NaN) : v);
    const iv = num(form.interval_minutes), gap = num(form.min_gap_seconds), quiet = num(form.quiet_minutes);
    const [i0, i1] = bounds.interval_minutes, [g0, g1] = bounds.min_gap_seconds, [q0, q1] = bounds.quiet_minutes;
    if (!Number.isInteger(iv) || iv < i0 || iv > i1) return { ok: false, error: `Interval must be a whole number of minutes, ${i0} to ${i1}.` };
    if (!Number.isInteger(gap) || gap < g0 || gap > g1) return { ok: false, error: `Minimum gap must be a whole number of seconds, ${g0} to ${g1}.` };
    if (!Number.isInteger(quiet) || quiet < q0 || quiet > q1) return { ok: false, error: `Leave-alone time must be a whole number of minutes, ${q0} to ${q1}.` };
    return { ok: true, settings: { interval_minutes: iv, nudge_enabled: form.nudge_enabled === true, min_gap_seconds: gap, quiet_minutes: quiet } };
  }

  const api = { taskListsLine, taskListsCheck, calendarSheetModel, kanbanPassLines, KV_STALE_MS, notebookRows, subSummary, nbOpenState, setNbOpen, mergeCalendarLists, migratePrefs, createAutoRefresh, loadResult, connStatus, accessFrom, settingsRows, tapAllowed, TAP_GUARD_MS, menuPlace, MENU_GAP, quickDates, newVersionAvailable, VERSION_CHECK_MS, classifyFetch, linkProblem, CHECKING_MAX_MS, syncState, statusModel, ST_GLYPH, syncAge, syncAdvanced, syncNowStep, syncNowMessage, autoRefreshMs, SYNC_STALE_MS, SYNC_POLL_MS, SYNC_NOW_POLL_MS, SYNC_NOW_TIMEOUT_MS, scheduleModel, fmtMins, LONG_BLOCK_H, VIEWS, TASK_GROUPS, viewFromHash, taskGroup, DUE_GROUPS, dueGroup, searchTasks, tasksModel, sectionId, toggleClosed, closedList, subSectionId, subChips, nbSubgroups, pathCmp, lineKey, bulkRemaining, bulkButton, applyOwnerChange, ownerAction, pruneSelection, selectionPlan, checkOwnerName, applyBulkLocal, knownPeople, pickerGroups, nbOwners, browseNotebooks, searchNames, peopleList, sortNames, letterOf, jumpBar, similarOwners, toggleHidden, mergeTargets, mergeReady, bulkTargets, bulkPayload, ownerChips, ownerSummary, ownerLine, filterTasks, partition, boardPref, toggleBoardPref, phoneColumns, kpis, highestImpact, todayModel, kpiTarget, summaryLine, personHue, initials, reassignStep1, reassignTitle, AV_COUNT, boardColumns, firstWeek, clampWeek, dayKey, columnOf, COL_MIN_PX, COL_MAX_PX, COL_FLOOR_PX, RAIL_PX, boardTracks, trackTemplate, boardMode, actionsCollapsed, BOARD_NARROW_BELOW, boardKey, dueForColumn, appearance, glassOpacity, glassLevel, GLASS, GLASS_PHONE_BLUR_MAX, isHex, flatten, themeIdFor, contrast, readableText, failingPairs, THEME_PAIRS, AA, iso, parse, add, diffDays, monday, nextMonday, firstOfNextMonth, bucket, dueForBucket, esc, mdInline, ownerCounts, createQueue, kanbanRouting, kanbanRouteText, kanbanRemovals, KV_VIEWS, KV_FLAGS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Logic = api;
})(typeof window !== 'undefined' ? window : globalThis);
