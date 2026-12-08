const test = require('node:test');
const assert = require('node:assert/strict');
const L = require('../static/logic.js');

const TODAY = L.parse('2026-12-07');

test('bucket boundaries match the Python rule', () => {
  const b = (d) => L.bucket(d, TODAY);
  assert.equal(b(null), 'nodate');
  assert.equal(b('2026-12-06'), 'overdue');
  assert.equal(b('2026-12-07'), 'today');
  assert.equal(b('2026-12-08'), 'tomorrow');
  assert.equal(b('2026-12-09'), 'week');
  assert.equal(b('2026-12-13'), 'week');
  assert.equal(b('2026-12-14'), 'later');
});

test('bucket survives the DST change in November', () => {
  const t = L.parse('2026-11-01'); // clocks go back this day in New York
  assert.equal(L.bucket('2026-11-02', t), 'tomorrow');
  assert.equal(L.bucket('2026-11-08', t), 'later');
});

test('drop dates', () => {
  assert.equal(L.dueForBucket('today', TODAY), '2026-12-07');
  assert.equal(L.dueForBucket('tomorrow', TODAY), '2026-12-08');
  assert.equal(L.dueForBucket('week', TODAY), '2026-12-10');
  assert.equal(L.dueForBucket('later', TODAY), '2026-12-21');
  assert.equal(L.dueForBucket('nodate', TODAY), null);
});

test('monday, next monday, first of next month', () => {
  assert.equal(L.iso(L.monday(TODAY)), '2026-12-07');
  assert.equal(L.iso(L.monday(L.parse('2026-12-13'))), '2026-12-07'); // Sunday
  assert.equal(L.iso(L.nextMonday(TODAY)), '2026-12-14'); // Monday: the next one
  assert.equal(L.iso(L.nextMonday(L.parse('2026-12-13'))), '2026-12-14');
  assert.equal(L.iso(L.firstOfNextMonth(L.parse('2026-12-20'))), '2027-01-01');
});

test('markdown: bold rendered, html escaped, links reduced to text', () => {
  assert.equal(L.mdInline('**Neal:** call'), '<strong>Neal:</strong> call');
  assert.equal(L.mdInline('<img src=x onerror=1> & more'), '&lt;img src=x onerror=1&gt; &amp; more');
  assert.equal(L.mdInline('see [doc](http://x.y/z)'), 'see doc');
  assert.equal(L.mdInline('use `npm` and *this*'), 'use <code>npm</code> and <em>this</em>');
});

test('owner counts: me first is the caller job, others by count', () => {
  const tasks = [{ owners: ['Jason'] }, { owners: ['Laura'] }, { owners: ['Laura'] }, { owners: ['Zed'] }];
  const o = L.ownerCounts(tasks, 'Jason');
  assert.deepEqual(o.others, ['Laura', 'Zed']);
  assert.equal(o.counts.Jason, 1);
  assert.equal(o.total, 4);
});

function harness() {
  const timers = [];
  const sent = [];
  const results = [];
  const q = L.createQueue({
    windowMs: 4000,
    setTimer: (fn, ms) => { timers.push({ fn, ms, live: true }); return timers.length - 1; },
    clearTimer: (h) => { timers[h].live = false; },
    send: async (it) => { sent.push(it.id + ':' + it.value); return { ok: true }; },
    onResult: (it, res, err) => results.push([it.id, res && res.ok, err]),
  });
  const fire = () => timers.filter((t) => t.live).forEach((t) => { t.live = false; t.fn(); });
  return { q, timers, sent, results, fire };
}

test('queue: nothing is written until the window closes', async () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 'p' }]);
  assert.equal(h.timers[0].ms, 4000);
  assert.deepEqual(h.sent, []);
  h.fire();
  await h.q.idle();
  assert.deepEqual(h.sent, ['a:1']);
});

test('queue: undo cancels the write and returns prev', async () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 'orig' }]);
  const back = h.q.undoLast();
  assert.equal(back.length, 1);
  assert.equal(back[0].prev, 'orig');
  h.fire();
  await h.q.idle();
  assert.deepEqual(h.sent, []);
  assert.equal(h.q.size(), 0);
});

test('queue: second change to the same task replaces the first and keeps the original prev', async () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 'orig' }]);
  h.q.push([{ id: 'a', value: 2, prev: 'after-first' }]);
  assert.equal(h.q.size(), 1);
  h.fire();
  await h.q.idle();
  assert.deepEqual(h.sent, ['a:2']);
});

test('queue: undo of the second change restores the original and writes nothing', () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 'orig' }]);
  h.q.push([{ id: 'a', value: 2, prev: 'after-first' }]);
  const back = h.q.undoLast();
  assert.equal(back[0].prev, 'orig');
  assert.equal(h.q.size(), 0);
});

test('queue: a batch (move all) undoes as one', () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 1 }, { id: 'b', value: 1, prev: 2 }, { id: 'c', value: 1, prev: 3 }]);
  assert.equal(h.q.undoLast().length, 3);
  assert.equal(h.q.size(), 0);
});

test('queue: undo only affects the latest batch', async () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 0 }]);
  h.q.push([{ id: 'b', value: 1, prev: 0 }]);
  h.q.undoLast();
  h.fire();
  await h.q.idle();
  assert.deepEqual(h.sent, ['a:1']);
});

test('queue: sends run one at a time, in order', async () => {
  const order = [];
  let release;
  const q = L.createQueue({
    setTimer: (fn) => { fn.__t = true; return fn; },
    clearTimer: () => {},
    send: (it) => new Promise((r) => { order.push('start ' + it.id); release = () => { order.push('end ' + it.id); r({ ok: true }); }; }),
    onResult: () => {},
  });
  q.push([{ id: 'a', prev: 0 }]);
  q.push([{ id: 'b', prev: 0 }]);
  const items = q.items();
  items.forEach((it) => it.timer());
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ['start a']); // b waits for a
  release();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ['start a', 'end a', 'start b']);
  release();
  await q.idle();
});

test('queue: flushNow hands every pending item over and clears the queue', () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 0 }, { id: 'b', value: 2, prev: 0 }]);
  const got = [];
  h.q.flushNow((it) => got.push(it.id));
  assert.deepEqual(got, ['a', 'b']);
  assert.equal(h.q.size(), 0);
  h.fire(); // timers were cleared: no double write
  assert.deepEqual(h.sent, []);
});

test('queue: a failed send reports the error and the next send still runs', async () => {
  const results = [];
  const q = L.createQueue({
    setTimer: (fn) => fn, clearTimer: () => {},
    send: async (it) => { if (it.id === 'a') throw new Error('boom'); return { ok: true }; },
    onResult: (it, res, err) => results.push([it.id, !!res, err && err.message]),
  });
  q.push([{ id: 'a', prev: 0 }, { id: 'b', prev: 0 }]);
  q.items().forEach((it) => it.timer());
  await q.idle();
  assert.deepEqual(results, [['a', false, 'boom'], ['b', true, null]]);
});

// ── Theme contrast ──────────────────────────────────────────────────────────
const fs = require('node:fs');
const path = require('node:path');
const THEME_DIR = path.join(__dirname, '..', 'static', 'themes');

test('contrast math: known values', () => {
  assert.equal(Math.round(L.contrast('#000000', '#ffffff')), 21);
  assert.equal(L.contrast('#777', '#777'), 1);
  assert.equal(L.contrast('red', '#fff'), null);
});

test('readableText picks the side that reads better', () => {
  assert.equal(L.readableText('#000000'), '#ffffff');
  assert.equal(L.readableText('#ffffff'), '#0f2a43');
  assert.equal(L.readableText('#0c7b7b'), '#ffffff');
});

for (const f of fs.readdirSync(THEME_DIR).filter((n) => n.endsWith('.json'))) {
  test(`theme ${f}: every text pair meets WCAG AA`, () => {
    const t = JSON.parse(fs.readFileSync(path.join(THEME_DIR, f), 'utf8'));
    assert.deepEqual(L.failingPairs(t.tokens), []);
  });
}

test('a failing pair is reported', () => {
  const bad = L.failingPairs({ ink: '#cccccc', bg: '#ffffff' });
  assert.equal(bad.length, 1);
  assert.equal(bad[0].fg, 'ink');
});

test('themeIdFor', () => {
  assert.equal(L.themeIdFor('', false), 'brand-light');
  assert.equal(L.themeIdFor('', true), 'brand-dark');
  assert.equal(L.themeIdFor('light', true), 'brand-light');
  assert.equal(L.themeIdFor('dark', false), 'brand-dark');
  assert.equal(L.themeIdFor('orbit', false), 'orbit');
});

test('undo icon needs 3:1 and read-only tag text 4.5:1, in every theme', () => {
  const pairs = L.THEME_PAIRS;
  assert.ok(pairs.some((p) => p[0] === 'undo-ink' && p[1] === 'undo-bg' && p[2] === 3));
  assert.ok(pairs.some((p) => p[0] === 'tag-ink' && p[1] === 'tag-bg' && !p[2]));
  assert.equal(L.contrast('#0f2a43', '#d9822b') >= 4.5, true);
  assert.deepEqual(L.failingPairs({ 'undo-ink': '#ffffff', 'undo-bg': '#d9822b', 'tag-ink': '#ffffff', 'tag-bg': '#d9822b' }).map((x) => x.fg), ['tag-ink', 'undo-ink']);
});

test('flatten lays rgba over a hex color', () => {
  assert.equal(L.flatten('rgba(0,0,0,0.5)', '#ffffff'), '#808080');
  assert.equal(L.flatten('#112233', '#ffffff'), '#112233');
  assert.equal(L.flatten('nope', '#fff'), null);
});

test('text on a glass panel is checked against the panel over the page', () => {
  const t = { ink: '#ffffff', body: '#ffffff', mute: '#ffffff', bg: '#ffffff', 'glass-bg': 'rgba(255,255,255,0.5)' };
  assert.ok(L.failingPairs(t).some((x) => x.bg === 'glass-bg'));
});

test('frost and aurora ship, orbit is gone', () => {
  assert.ok(fs.existsSync(path.join(THEME_DIR, 'frost.json')));
  assert.ok(fs.existsSync(path.join(THEME_DIR, 'aurora.json')));
  assert.ok(!fs.existsSync(path.join(THEME_DIR, 'orbit.json')));
});

// ── Appearance ──────────────────────────────────────────────────────────────
const readTheme = (n) => JSON.parse(fs.readFileSync(path.join(THEME_DIR, n + '.json'), 'utf8'));

test('appearance: defaults change nothing', () => {
  for (const n of ['brand-light', 'brand-dark', 'frost', 'aurora']) {
    const a = L.appearance(readTheme(n), {});
    assert.deepEqual(Object.keys(a.vars).filter((k) => !k.startsWith('ga-')), []);
    assert.deepEqual(a.warnings, []);
    assert.equal(a.layer.mode, readTheme(n).tokens['bg-mode'] || 'solid');
    assert.equal(a.layer.background, readTheme(n).tokens['bg-solid']);
    assert.equal(a.layer.image, null);
  }
});

test('appearance: a hard-to-read solid color switches page text and warns', () => {
  const orbit = readTheme('aurora'); // light text
  const a = L.appearance(orbit, { bgMode: 'solid', bgSolid: '#ffffff', glass: 'off' });
  assert.ok(a.vars['on-bg']);
  assert.ok(L.contrast(a.vars['on-bg'], '#ffffff') >= 4.5);
  assert.equal(a.warnings.length, 1);
  const b = L.appearance(readTheme('brand-light'), { bgMode: 'solid', bgSolid: '#101010' });
  assert.equal(b.vars['on-bg'], '#ffffff');
});

test('appearance: a readable color keeps the theme text', () => {
  const a = L.appearance(readTheme('brand-light'), { bgSolid: '#fff7e0' });
  assert.equal(a.vars['on-bg'], undefined);
  assert.equal(a.layer.background, '#fff7e0');
});

test('appearance: whatever color is picked, page text ends up at AA (200 colors, all themes)', () => {
  for (const n of ['brand-light', 'brand-dark', 'frost', 'aurora']) {
    const th = readTheme(n);
    for (let i = 0; i < 200; i++) {
      const hex = '#' + ((i * 2654435761) >>> 8 & 0xffffff).toString(16).padStart(6, '0');
      const a = L.appearance(th, { bgMode: 'solid', bgSolid: hex });
      const text = a.vars['on-bg'] || th.tokens.ink, mute = a.vars['on-bg-mute'] || th.tokens.mute;
      assert.ok(L.contrast(text, hex) >= 4.5, `${n} ${hex} ink`);
      assert.ok(L.contrast(mute, hex) >= 4.5, `${n} ${hex} mute`);
    }
  }
});

test('appearance: gradient is checked at both ends', () => {
  const th = readTheme('brand-light'); // dark text
  const a = L.appearance(th, { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#000000' });
  assert.match(a.layer.background, /^linear-gradient\(180deg, #ffffff, #000000\)$/);
  for (const end of ['#ffffff', '#000000']) assert.ok(L.contrast(a.vars['on-bg'], end) >= 4.5 || a.warnings.length);
  const easy = L.appearance(th, { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#e0f0f0' });
  assert.equal(easy.vars['on-bg'], undefined);
});

test('appearance: image uses tint (default 70) and blur; low tint warns; bad names ignored', () => {
  const th = readTheme('aurora');
  const name = 'bg-0123456789abcdef.jpg';
  let a = L.appearance(th, { bgMode: 'image', bgImage: name });
  assert.equal(a.layer.image, name);
  assert.equal(a.layer.tint, 0.7);
  assert.equal(a.layer.blur, false);
  assert.deepEqual(a.warnings, []);
  a = L.appearance(th, { bgMode: 'image', bgImage: name, tint: 10, blurImg: true });
  assert.equal(a.layer.tint, 0.1);
  assert.equal(a.layer.blur, true);
  assert.equal(a.warnings.length, 1);
  a = L.appearance(th, { bgMode: 'image', bgImage: '../etc/passwd' });
  assert.equal(a.layer.image, null);
  a = L.appearance(th, { bgMode: 'image', bgImage: name, tint: 500 });
  assert.equal(a.layer.tint, 1);
  a = L.appearance(th, { bgMode: 'image', bgImage: name, tint: 0 });
  assert.equal(a.layer.tint, 0);
});

test('appearance: accent sets readable ink on it and warns when weak on the theme', () => {
  const a = L.appearance(readTheme('brand-dark'), { accent: '#ffe066' });
  assert.equal(a.vars.accent, '#ffe066');
  assert.ok(L.contrast(a.vars['accent-ink'], '#ffe066') >= 4.5);
  assert.deepEqual(a.warnings, []);
  const weak = L.appearance(readTheme('brand-light'), { accent: '#ffe066' }); // pale on white
  assert.equal(weak.warnings.length, 1);
  assert.equal(L.appearance(readTheme('brand-light'), { accent: 'red; x' }).vars.accent, undefined);
});

// ── Board columns ───────────────────────────────────────────────────────────
// 2026-12-07 is a Monday.
const keys = (day, o) => L.boardColumns(L.parse(day), o).map((c) => c.key);

test('board columns on Monday: Today..Fri, weekend hidden, Later, No date', () => {
  assert.deepEqual(keys('2026-12-07'), ['overdue', 'today', 'tomorrow', 'd:2026-12-09', 'd:2026-12-10', 'd:2026-12-11', 'later', 'nodate']);
});

test('board columns on Thursday, Friday, Sunday', () => {
  assert.deepEqual(keys('2026-12-10'), ['overdue', 'today', 'tomorrow', 'later', 'nodate']);
  assert.deepEqual(keys('2026-12-11'), ['overdue', 'today', 'later', 'nodate']);
  assert.deepEqual(keys('2026-12-13'), ['overdue', 'today', 'later', 'nodate']);
});

test('weekend rule: shown with tasks or with the toggle, never for past days', () => {
  assert.deepEqual(keys('2026-12-07', { dues: new Set(['2026-12-12']) }).slice(-4), ['d:2026-12-11', 'd:2026-12-12', 'later', 'nodate']);
  assert.deepEqual(keys('2026-12-07', { weekend: true }).slice(-5), ['d:2026-12-11', 'd:2026-12-12', 'd:2026-12-13', 'later', 'nodate']);
  assert.deepEqual(keys('2026-12-13', { weekend: true }), ['overdue', 'today', 'later', 'nodate']); // Sunday: Sat is past
  assert.deepEqual(keys('2026-12-12', { weekend: true }), ['overdue', 'today', 'tomorrow', 'later', 'nodate']); // Saturday: today and Sunday
  assert.deepEqual(keys('2026-12-12'), ['overdue', 'today', 'later', 'nodate']); // today always shows, empty Sunday does not
  assert.deepEqual(keys('2026-12-12', { dues: new Set(['2026-12-13']) }), ['overdue', 'today', 'tomorrow', 'later', 'nodate']);
});

test('Later starts the following Monday, whatever today is', () => {
  for (const [day, from] of [['2026-12-07', '2026-12-14'], ['2026-12-10', '2026-12-14'], ['2026-12-13', '2026-12-14'], ['2026-12-14', '2026-12-21']]) {
    assert.equal(L.boardColumns(L.parse(day)).find((c) => c.key === 'later').from, from, day);
  }
});

test('hiding Later / No date drops both columns', () => {
  assert.deepEqual(keys('2026-12-07', { showLater: false }), ['overdue', 'today', 'tomorrow', 'd:2026-12-09', 'd:2026-12-10', 'd:2026-12-11']);
});

test('boardKey puts every due date in exactly one existing column', () => {
  const today = L.parse('2026-12-10'); // Thursday
  assert.equal(L.boardKey(null, today), 'nodate');
  assert.equal(L.boardKey('2026-12-09', today), 'overdue');
  assert.equal(L.boardKey('2026-12-10', today), 'today');
  assert.equal(L.boardKey('2026-12-11', today), 'tomorrow');
  assert.equal(L.boardKey('2026-12-12', today), 'd:2026-12-12');
  assert.equal(L.boardKey('2026-12-13', today), 'd:2026-12-13');
  assert.equal(L.boardKey('2026-12-14', today), 'later');
  assert.equal(L.boardKey('2027-03-01', today), 'later');
  // Sunday: tomorrow is Monday, which is Later
  assert.equal(L.boardKey('2026-12-14', L.parse('2026-12-13')), 'later');
  // every date for 60 days has a column when weekend is shown
  for (let i = -5; i < 60; i++) {
    const d = L.iso(L.add(today, i));
    const cols = new Set(L.boardColumns(today, { weekend: true }).map((c) => c.key));
    assert.ok(cols.has(L.boardKey(d, today)), d);
  }
});

test('dropping on a column sets its date', () => {
  const today = L.parse('2026-12-07');
  const col = (k) => L.boardColumns(today, { weekend: true }).find((c) => c.key === k);
  assert.equal(L.dueForColumn(col('today'), today), '2026-12-07');
  assert.equal(L.dueForColumn(col('tomorrow'), today), '2026-12-08');
  assert.equal(L.dueForColumn(col('d:2026-12-10'), today), '2026-12-10');
  assert.equal(L.dueForColumn(col('nodate'), today), null);
  assert.equal(L.dueForColumn(col('overdue'), today), undefined);
  assert.ok(L.dueForColumn(col('later'), today) >= '2026-12-14');
});

// ── Owner counts equal what the views show (T15 regression) ─────────────────
const T0 = L.parse('2026-12-07'); // Monday
const mk = (id, owners, due, extra) => ({ id, title: id, owners, due, done: false, notebook_id: 'n1', ...extra });
const SAMPLE = [
  mk('a', ['Katie'], '2026-12-01'),            // overdue
  mk('b', ['Katie'], '2026-12-07'),            // today
  mk('c', ['Katie'], '2026-12-09'),            // this week
  mk('d', ['Katie'], '2026-12-12'),            // Saturday (weekend column)
  mk('e', ['Katie'], '2027-02-01'),            // later
  mk('f', ['Katie'], null),                    // no date
  mk('g', ['Katie'], null, { done: true }),    // done: not counted
  mk('h', ['Jason', 'Katie'], '2026-12-08'),   // shared
  mk('i', ['Claude'], '2026-12-30'),
  mk('j', ['Unassigned'], null),
  mk('k', ['Katie'], '2026-12-10', { notebook_id: 'n2' }),
];

test('filterTasks: owner, notebook and hide-done', () => {
  const f = (o) => L.filterTasks(SAMPLE, o).map((t) => t.id).join('');
  assert.equal(f({ owner: 'Katie' }).split('').sort().join(''), 'abcdefghk');
  assert.equal(f({ owner: 'Katie' }), 'abhckdefg'); // by due date, no date last
  assert.equal(L.filterTasks(SAMPLE, { owner: 'Katie', hideDone: true }).some((t) => t.done), false);
  assert.deepEqual(L.filterTasks(SAMPLE, { owner: 'Katie', nb: 'n2' }).map((t) => t.id), ['k']);
  assert.equal(L.filterTasks(SAMPLE, {}).length, SAMPLE.length);
});

test('a shared owner counts for and appears under each named person', () => {
  const c = L.ownerCounts(SAMPLE.filter((t) => !t.done), 'Jason');
  assert.equal(c.counts.Jason, 1);
  assert.equal(c.counts.Katie, 8);              // includes the shared task
  assert.equal(c.total, 10);                    // Everyone counts a task once
  assert.ok(L.filterTasks(SAMPLE, { owner: 'Jason' }).some((t) => t.id === 'h'));
  assert.ok(L.filterTasks(SAMPLE, { owner: 'Katie' }).some((t) => t.id === 'h'));
});

test('every open task lands in exactly one board bucket, so chip counts match the Board', () => {
  for (const owner of ['Katie', 'Jason', 'Claude', 'Unassigned', null]) {
    const open = L.filterTasks(SAMPLE, { owner }).filter((t) => !t.done);
    const chip = owner ? L.ownerCounts(SAMPLE.filter((t) => !t.done), 'Jason').counts[owner] : SAMPLE.filter((t) => !t.done).length;
    const parts = L.partition(open, T0);
    const shown = Object.values(parts).reduce((n, l) => n + l.length, 0);
    assert.equal(shown, open.length, String(owner));
    assert.equal(open.length, chip, String(owner));
    const ids = Object.values(parts).flat().map((t) => t.id);
    assert.equal(new Set(ids).size, ids.length);          // never twice
    // every bucket key is a column that exists once weekend and Later are on
    const keysOn = new Set(L.boardColumns(T0, { weekend: true }).map((c) => c.key));
    for (const k of Object.keys(parts)) assert.ok(keysOn.has(k), k);
  }
});

test('weekend tasks still show without the toggle (their column appears)', () => {
  const open = L.filterTasks(SAMPLE, { owner: 'Katie' }).filter((t) => !t.done);
  const dues = new Set(open.map((t) => t.due));
  const keys = new Set(L.boardColumns(T0, { dues }).map((c) => c.key));
  for (const k of Object.keys(L.partition(open, T0))) assert.ok(keys.has(k), k);
});

test('Plan lanes: every open task is in exactly one lane for any week shown', () => {
  for (let w = -3; w <= 6; w++) {
    const wk = L.add(L.monday(T0), 7 * w);
    for (let d = -40; d <= 120; d += 3) {
      const due = L.iso(L.add(T0, d));
      const lane = L.planLane(due, wk, T0);
      const week = [...Array(7)].map((_, i) => 'd:' + L.iso(L.add(wk, i)));
      assert.ok(['overdue', 'before', 'later', ...week].includes(lane), `${w} ${due} ${lane}`);
      if (lane.startsWith('d:')) assert.ok(due >= L.iso(T0));  // open past days live in Backlog, not twice
    }
    assert.equal(L.planLane(null, wk, T0), 'nodate');
  }
});

// ── Owner chips and the person header (T16) ─────────────────────────────────
const people = (names) => names.flatMap(([n, c]) => [...Array(c)].map((_, i) => mk(n + i, n.split('+'), null)));

test('chip order: Everyone, Jason, Unassigned, top 8 others by count, then More', () => {
  const tasks = people([['Jason', 3], ['Unassigned', 2], ['A', 9], ['B', 8], ['C', 7], ['D', 6], ['E', 5], ['F', 4], ['G', 3], ['H', 2], ['I', 1], ['J', 1]]);
  const c = L.ownerChips(tasks, { me: 'Jason' });
  assert.equal(c.everyone, tasks.length);
  assert.equal(c.me, 3);
  assert.equal(c.unassigned, 2);
  assert.deepEqual(c.shown.map((x) => x.name), ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']);
  assert.deepEqual(c.more.map((x) => x.name), ['I', 'J']);
  assert.deepEqual(c.shown.map((x) => x.count), [9, 8, 7, 6, 5, 4, 3, 2]);
});

test('Unassigned and Jason are never in the others list; ties sort by name', () => {
  const c = L.ownerChips(people([['Jason', 1], ['Unassigned', 1], ['Zed', 2], ['Amy', 2]]), { me: 'Jason' });
  assert.deepEqual(c.shown.map((x) => x.name), ['Amy', 'Zed']);
  assert.deepEqual(c.more, []);
});

test('hidden owners leave the chips and More but still count under Everyone', () => {
  const tasks = people([['Claude', 4], ['Katie', 2]]);
  const c = L.ownerChips(tasks, { me: 'Jason', hidden: ['claude'] });
  assert.deepEqual(c.shown.map((x) => x.name), ['Katie']);
  assert.equal(c.everyone, 6);
  assert.equal(L.filterTasks(tasks, { owner: null }).length, 6); // Everyone still lists them
});

test('the selected owner stays visible even when outside the top 8', () => {
  const names = 'ABCDEFGHIJ'.split('').map((n, i) => [n, 20 - i]);
  const c = L.ownerChips(people(names), { me: 'Jason', selected: 'J' });
  assert.equal(c.shown.length, 9);
  assert.equal(c.shown[8].name, 'J');
  assert.deepEqual(c.more.map((x) => x.name), ['I']);
});

test('shared owners count for each person in the chips', () => {
  const c = L.ownerChips(people([['Jason+Katie', 2], ['Katie', 1]]), { me: 'Jason' });
  assert.equal(c.me, 2);
  assert.equal(c.shown[0].name, 'Katie');
  assert.equal(c.shown[0].count, 3);
  assert.equal(c.everyone, 3);
});

test('person summary: open and overdue for the header line', () => {
  const t = [mk('1', ['Katie'], '2026-12-01'), mk('2', ['Katie'], '2026-12-06'), mk('3', ['Katie'], '2026-12-07'), mk('4', ['Katie'], null, { done: true }), mk('5', ['Other'], '2026-12-01')];
  assert.deepEqual(L.ownerSummary(t, 'Katie', T0), { open: 3, overdue: 2 });
  assert.equal(L.ownerLine('Katie Pitz', { open: 8, overdue: 2 }), 'Katie Pitz · 8 open, 2 overdue');
  assert.equal(L.ownerLine('Katie', { open: 1, overdue: 0 }), 'Katie · 1 open, 0 overdue');
});

// ── Assign picker and bulk targets (T17) ────────────────────────────────────
test('knownPeople: me first, then by count, never Unassigned, merged names once', () => {
  const t = [mk('1', ['Katie Pitz'], null), mk('2', ['Katie Pitz', 'Jason'], null), mk('3', ['Laura'], null),
    mk('4', ['Unassigned'], null), mk('5', ['Katie Pitz'], null, { done: true }), mk('6', ['Zed'], null)];
  assert.deepEqual(L.knownPeople(t, 'Jason'), ['Jason', 'Katie Pitz', 'Laura', 'Zed']);
  assert.deepEqual(L.knownPeople([], 'Jason'), ['Jason']);
});

test('bulkTargets: open unassigned tasks only, native to-dos counted apart', () => {
  const t = [mk('a', ['Unassigned'], null), mk('b', ['Unassigned'], '2026-12-08'), mk('c', ['Unassigned'], null, { done: true }),
    mk('d', ['Katie'], null), mk('todo-n1', ['Unassigned'], null)];
  const r = L.bulkTargets(t);
  assert.deepEqual(r.tasks.map((x) => x.id), ['a', 'b']);
  assert.equal(r.native, 1);
});

test('bulkPayload sends only what the server needs to verify each line', () => {
  const p = L.bulkPayload([{ id: 'a', note_id: 'n1', text: 'T', title: 'x', owners: ['Unassigned'] }], 'Laura');
  assert.deepEqual(p, { assign_to: 'Laura', tasks: [{ id: 'a', note_id: 'n1', text: 'T' }] });
});

test('checkOwnerName mirrors the server rules that can be checked locally', () => {
  assert.deepEqual(L.checkOwnerName('  Laura Williams '), { ok: true, name: 'Laura Williams' });
  for (const bad of ['', '   ', 'A, B', 'A;B', 'A (B)', 'A<B', 'x'.repeat(61), 'unassigned', 'Unassigned']) {
    assert.equal(L.checkOwnerName(bad).ok, false, bad);
    assert.ok(L.checkOwnerName(bad).error);
  }
  assert.equal(L.checkOwnerName("O'Brien-Smith").ok, true);
});

// ── Reassign on the card (T17 change) ───────────────────────────────────────
test('applyOwnerChange mirrors the server: set, replace one, add one', () => {
  assert.deepEqual(L.applyOwnerChange(['Unassigned'], 'set', null, 'Laura'), ['Laura']);
  assert.deepEqual(L.applyOwnerChange(['Jason', 'Katie'], 'set', null, 'Laura'), ['Laura']);
  assert.deepEqual(L.applyOwnerChange(['Jason', 'Katie'], 'replace', 'Katie', 'Katie Pitz'), ['Jason', 'Katie Pitz']);
  assert.deepEqual(L.applyOwnerChange(['Jason', 'Katie'], 'replace', 'katie', 'Jason'), ['Jason']);
  assert.deepEqual(L.applyOwnerChange(['Jason', 'Katie'], 'add', null, 'Mary'), ['Jason', 'Katie', 'Mary']);
  assert.deepEqual(L.applyOwnerChange(['Jason', 'Katie'], 'add', null, 'KATIE'), ['Jason', 'Katie']);
  assert.deepEqual(L.applyOwnerChange(['Jason'], 'replace', 'Zed', 'Mary'), ['Jason']);
});

test('card action: Assign only for Unassigned, Reassign for everything with an owner', () => {
  assert.equal(L.ownerAction({ id: 'a', owners: ['Unassigned'] }), 'assign');
  assert.equal(L.ownerAction({ id: 'a', owners: ['Katie'] }), 'reassign');
  assert.equal(L.ownerAction({ id: 'a', owners: ['Jason', 'Katie'] }), 'reassign');
  assert.equal(L.ownerAction({ id: 'todo-n1', owners: ['Unassigned'] }), null);
});

// ── Shared owners: counted under each person, listed once under Everyone (locked in) ──
test('shared owner: under Jason and under Katie, exactly once under Everyone', () => {
  const t = [mk('s', ['Jason', 'Katie'], '2026-12-08'), mk('k', ['Katie'], null)];
  const ids = (o) => L.filterTasks(t, { owner: o }).map((x) => x.id);
  assert.deepEqual(ids('Jason'), ['s']);
  assert.deepEqual(ids('Katie').sort(), ['k', 's']);
  assert.deepEqual(ids(null).sort(), ['k', 's']);                       // once, not once per owner
  const chips = L.ownerChips(t, { me: 'Jason' });
  assert.equal(chips.everyone, 2);
  assert.equal(chips.me, 1);
  assert.equal(chips.shown[0].count, 2);
  const parts = L.partition(L.filterTasks(t, {}), T0);
  assert.equal(Object.values(parts).flat().filter((x) => x.id === 's').length, 1);
});

// ── Select mode ─────────────────────────────────────────────────────────────
test('selection survives a filter change only for tasks still visible', () => {
  const t = [mk('a', ['Katie'], null), mk('b', ['Katie'], null), mk('c', ['Laura'], null), mk('d', ['Katie'], null, { done: true })];
  const sel = ['a', 'b', 'c'];
  assert.deepEqual(L.pruneSelection(sel, L.filterTasks(t, { owner: 'Katie' })), ['a', 'b']);   // switch to Katie: c drops out
  assert.deepEqual(L.pruneSelection(sel, L.filterTasks(t, { owner: 'Laura' })), ['c']);
  assert.deepEqual(L.pruneSelection(sel, L.filterTasks(t, {})), ['a', 'b', 'c']);              // Everyone: all still there
  assert.deepEqual(L.pruneSelection(sel, L.filterTasks(t, { owner: 'Nobody' })), []);
  assert.deepEqual(L.pruneSelection(['a', 'd'], L.filterTasks(t, {})), ['a']);                  // done tasks cannot stay selected
  const n2 = [mk('a', ['Katie'], null, { notebook_id: 'n2' }), mk('b', ['Katie'], null)];
  assert.deepEqual(L.pruneSelection(['a', 'b'], L.filterTasks(n2, { nb: 'n1' })), ['b']);       // notebook filter too
});

test('mixed selection: which tasks are assigned and which reassigned', () => {
  const t = [mk('u1', ['Unassigned'], null), mk('u2', ['Unassigned'], null), mk('k', ['Katie'], null), mk('s', ['Jason', 'Katie'], null), mk('todo-n9', ['Unassigned'], null)];
  const p = L.selectionPlan(t);
  assert.deepEqual(p.assign.map((x) => x.id), ['u1', 'u2']);
  assert.deepEqual(p.reassign.map((x) => x.task.id), ['k', 's']);
  assert.deepEqual(p.reassign.map((x) => x.from), [['Katie'], ['Jason', 'Katie']]);
  assert.equal(p.native, 1);
  assert.equal(p.action, 'reassign');                                // any owned task makes it a Reassign
  assert.equal(L.selectionPlan(t.slice(0, 2)).action, 'assign');
  assert.equal(L.selectionPlan([t[4]]).action, null);
  assert.equal(L.selectionPlan([]).action, null);
});

test('batch undo: one Undo reverts the whole batch and nothing is written', () => {
  const h = harness();
  const items = ['a', 'b', 'c'].map((id) => ({ id, op: 'due', prev: { due: null }, after: { due: '2026-12-14' } }));
  h.q.push(items);
  assert.equal(h.q.size(), 3);
  const cancelled = h.q.undoLast();
  assert.deepEqual(cancelled.map((i) => i.id).sort(), ['a', 'b', 'c']);
  assert.equal(h.q.size(), 0);
  h.fire();
  assert.deepEqual(h.sent, []);
});

test('a second batch is its own undo step', () => {
  const h = harness();
  h.q.push([{ id: 'a', op: 'due', prev: {}, after: {} }]);
  h.q.push([{ id: 'b', op: 'done', prev: {}, after: {} }, { id: 'c', op: 'done', prev: {}, after: {} }]);
  assert.deepEqual(h.q.undoLast().map((i) => i.id).sort(), ['b', 'c']);
  assert.equal(h.q.has('a'), true);
});

test('Assign all shown button is live with unassigned tasks and disabled without', () => {
  const t = (id, owners, extra) => ({ id, note_id: 'n', owners, done: false, ...extra });
  const live = L.bulkButton([t('a', ['Unassigned']), t('b', ['Unassigned']), t('c', ['Katie'])]);
  assert.deepEqual(live, { disabled: false, label: 'Assign all shown to…', count: 2 });
  for (const list of [[], [t('c', ['Katie'])], [t('d', ['Unassigned'], { done: true })], [t('todo-1', ['Unassigned'])]]) {
    const b = L.bulkButton(list);
    assert.equal(b.disabled, true);
    assert.equal(b.label, 'Nothing to assign');
  }
});

test('peopleGroups: person > notebook, Unassigned first, shared under each person, Jason excluded', () => {
  const mk = (id, owners, due, nb, extra) => ({ id, owners, due, notebook_id: nb, notebook_name: 'NB ' + nb, done: false, title: id, ...extra });
  const tasks = [
    mk('a', ['Jason'], '2026-12-01', 'x'),
    mk('b', ['Jason', 'Katie'], '2026-12-09', 'x'),
    mk('c', ['Katie'], null, 'x'),
    mk('d', ['Katie'], '2026-12-05', 'y'),
    mk('e', ['Katie'], '2026-12-03', 'y'),
    mk('f', ['Unassigned'], '2026-12-20', 'x'),
    mk('g', ['Mary'], '2026-12-01', 'x', { done: true }),
    mk('h', ['Claude'], '2026-12-01', 'x'),
    mk('i', ['Katie', 'Mary'], '2026-12-02', 'x'),
  ];
  const g = L.peopleGroups(tasks, TODAY, { me: 'Jason', hidden: ['claude'] });
  assert.deepEqual(g.map((x) => x.name), ['Unassigned', 'Katie', 'Mary']);
  const katie = g[1];
  assert.deepEqual([katie.open, katie.overdue], [5, 3]);
  assert.deepEqual(katie.notebooks.map((n) => [n.id, n.open, n.overdue]), [['x', 3, 1], ['y', 2, 2]]);
  assert.deepEqual(katie.notebooks[0].tasks.map((t) => t.id), ['i', 'b', 'c']); // oldest due first, no date last
  assert.deepEqual(katie.notebooks[1].tasks.map((t) => t.id), ['e', 'd']);
  assert.equal(g[2].open, 1); // Mary: done task not counted, shared task is
  assert.ok(!g.some((x) => x.name === 'Jason'));
});

// ── Scoped owner picker (issue b) and bulk local update (issue a) ───────────
const BYNB = {
  zz: { Katie: { open: 1, total: 1 }, 'Katie Pitz': { open: 2, total: 5 }, Jason: { open: 3, total: 3 }, Lexi: { open: 0, total: 32 } },
  ortho: { Eduardo: { open: 4, total: 6 }, Lexi: { open: 1, total: 2 }, Katie: { open: 1, total: 8 } },
  other: { Zed: { open: 1, total: 1 }, Unassigned: { open: 9, total: 9 }, Hid: { open: 1, total: 1 } },
};

test('pickerGroups: Katie and Katie Pitz in scope are both listed, me first (nothing folded away)', () => {
  const r = L.pickerGroups(BYNB, ['zz'], 'Jason', []);
  assert.deepEqual(r.near.map((x) => x.name), ['Jason', 'Katie', 'Katie Pitz', 'Lexi']);
  assert.deepEqual(r.near.find((x) => x.name === 'Lexi'), { name: 'Lexi', open: 0, total: 32 });   // done-only owner shows
});

test('pickerGroups: rest is everyone outside scope, counted outside; count matches the list', () => {
  const r = L.pickerGroups(BYNB, ['zz'], 'Jason', ['hid']);
  assert.deepEqual(r.rest.map((x) => x.name).sort(), ['Eduardo', 'Zed']);
  assert.equal(r.restCount, r.rest.length);
  assert.equal(r.restCount, 2);
});

test('pickerGroups: mixed selection takes the union; hidden and Unassigned never appear', () => {
  const r = L.pickerGroups(BYNB, ['zz', 'ortho'], 'Jason', ['HID']);
  assert.deepEqual(r.near.map((x) => x.name).sort(), ['Eduardo', 'Jason', 'Katie', 'Katie Pitz', 'Lexi']);
  assert.deepEqual(r.rest.map((x) => x.name), ['Zed']);
  assert.deepEqual(r.near.find((x) => x.name === 'Katie'), { name: 'Katie', open: 2, total: 9 });
});

test('pickerGroups: no scope notebook still gives everyone as rest, count above 0', () => {
  const r = L.pickerGroups(BYNB, [], 'Jason', []);
  assert.ok(r.restCount > 0);
});

test('nbOwners: all notebooks has every known owner; one notebook only its own; a person in two shows in both', () => {
  const all = L.nbOwners(BYNB, '', ['hid']).map((x) => x.name);
  ['Lexi', 'Eduardo', 'Katie', 'Zed'].forEach((n) => assert.ok(all.includes(n), n));
  assert.ok(!all.includes('Hid') && !all.includes('Unassigned'));
  assert.deepEqual(L.nbOwners(BYNB, 'ortho', []).map((x) => x.name).sort(), ['Eduardo', 'Katie', 'Lexi']);
  assert.ok(L.nbOwners(BYNB, 'zz', []).some((x) => x.name === 'Lexi') && L.nbOwners(BYNB, 'ortho', []).some((x) => x.name === 'Lexi'));
  assert.deepEqual(L.nbOwners(BYNB, 'all', []), []);
});

test('browseNotebooks: current notebook omitted, A to Z, empty ones skipped', () => {
  const nbs = { zz: { name: 'ZZ Test', color: 'c1' }, ortho: { name: 'OrthoPreserve', color: 'c2' }, other: { name: 'Another', color: 'c3' }, empty: { name: 'Empty', color: 'c4' } };
  assert.deepEqual(L.browseNotebooks(BYNB, nbs, ['zz'], []).map((x) => x.name), ['Another', 'OrthoPreserve']);
  assert.deepEqual(L.browseNotebooks({ zz: BYNB.zz }, nbs, ['zz'], []), []);
});

test('searchNames: case-insensitive substring, empty query keeps all', () => {
  const n = ['Jason', 'Katie Pitz', 'Laura'];
  assert.deepEqual(L.searchNames(n, 'PIT'), ['Katie Pitz']);
  assert.deepEqual(L.searchNames(n, '  '), n);
  assert.deepEqual(L.searchNames(n, 'zzz'), []);
});

test('applyBulkLocal: owners shown at once for written notes, skipped lines untouched', () => {
  const a = { ...mk('a', ['Unassigned'], null), note_id: 'n1', text: 'A' };
  const b = { ...mk('b', ['Unassigned'], null), note_id: 'n1', text: 'B' };
  const c = { ...mk('c', ['Unassigned'], null), note_id: 'n2', text: 'C' };
  const all = [a, b, c];
  const n = L.applyBulkLocal(all, [a, b, c], new Set(['n1']), new Set(['B']), 'Laura');
  assert.equal(n, 1);
  assert.deepEqual(all.map((t) => t.owners), [['Laura'], ['Unassigned'], ['Unassigned']]);
});

// ── Settings > People (T20) ─────────────────────────────────────────────────
test('peopleList: open and total counts incl. done, no Unassigned or me, hidden flagged, extra names listed', () => {
  const t = [mk('1', ['Katie']), mk('2', ['Katie', 'Jason']), mk('3', ['Laura'], null, { done: true }), mk('4', ['Unassigned']), mk('5', ['Katie'], null, { done: true })];
  assert.deepEqual(L.peopleList(t, 'Jason', ['laura']), [
    { name: 'Katie', open: 2, total: 3, count: 3, hidden: false }, { name: 'Laura', open: 0, total: 1, count: 1, hidden: true }]);
  assert.deepEqual(L.peopleList(t, 'Jason', [], ['Katie Pitz']).map((p) => [p.name, p.open, p.total]), [['Katie', 2, 3], ['Laura', 0, 1], ['Katie Pitz', 0, 0]]);
});

test('peopleList: server stats (with done tasks) win over the visible tasks, me left out', () => {
  const r = L.peopleList([mk('1', ['Katie'])], 'Jason', [], ['New'], { Katie: { open: 9, total: 70 }, Jason: { open: 5, total: 5 }, Unassigned: { open: 1, total: 1 } });
  assert.deepEqual(r.map((p) => [p.name, p.open, p.total]), [['Katie', 9, 70], ['New', 0, 0]]);
});

test('sortNames: A to Z ignores case; count mode is most open first', () => {
  const l = [{ name: 'zed', open: 1, total: 9 }, { name: 'Amy', open: 5, total: 5 }, { name: 'bob', open: 5, total: 7 }];
  assert.deepEqual(L.sortNames(l, 'az').map((x) => x.name), ['Amy', 'bob', 'zed']);
  assert.deepEqual(L.sortNames(l, 'count').map((x) => x.name), ['bob', 'Amy', 'zed']);
});

test('jumpBar: all 26 letters, dimmed when no name starts with it, # for other starts', () => {
  const j = L.jumpBar([{ name: 'Amy' }, { name: 'katie' }, { name: '3M team' }]);
  assert.equal(j.length, 27);
  assert.deepEqual(j.filter((x) => x.has).map((x) => x.letter), ['A', 'K', '#']);
  assert.equal(L.jumpBar([{ name: 'Amy' }]).length, 26);
  assert.equal(L.letterOf('  élan'), '#');
});

test('mergeTargets: fullest name first', () => {
  assert.deepEqual(L.mergeTargets(['Katie', 'Katie Pitz', 'Kate P']), ['Katie Pitz', 'Kate P', 'Katie']);
});

const EX = [{ name: 'Jason', open: 3, total: 3 }, { name: 'Katie', open: 1, total: 1 }, { name: 'Jonathan', open: 2, total: 4 }, { name: 'Marty', open: 1, total: 1 }, { name: 'Laura', open: 1, total: 1 }];
const sim = (n) => L.similarOwners(n, EX).map((x) => x.name);

test('similarOwners: Katie Pitz looks like Katie, katie like Katie', () => {
  assert.deepEqual(sim('Katie Pitz'), ['Katie']);
  assert.deepEqual(sim('katie'), ['Katie']);
  assert.deepEqual(sim('  KATIE  '), ['Katie']);
  assert.equal(L.similarOwners('katie', EX)[0].reason, 'same name, different spelling');
});

test('similarOwners: Jon looks like Jonathan, Mary like Marty (flag only)', () => {
  assert.deepEqual(sim('Jon'), ['Jonathan']);
  assert.deepEqual(sim('Mary'), ['Marty']);
  assert.deepEqual(sim('Jason Smith'), ['Jason']);
});

test('similarOwners: an exact existing name, Unassigned and unrelated names are not flagged', () => {
  assert.deepEqual(sim('Katie'), []);
  assert.deepEqual(sim('Zed'), []);
  assert.deepEqual(sim('Priya'), []);
  assert.deepEqual(L.similarOwners('Katie Pitz', [{ name: 'Unassigned', total: 1 }]), []);
});

test('similarOwners: most tasks first', () => {
  const r = L.similarOwners('Jon', [{ name: 'Jonas', open: 1, total: 1 }, { name: 'Jonathan', open: 2, total: 4 }]);
  assert.deepEqual(r.map((x) => x.name), ['Jonathan', 'Jonas']);
});

test('toggleHidden: adds once, removes any casing, keeps the rest', () => {
  assert.deepEqual(L.toggleHidden(['A'], 'B', true), ['A', 'B']);
  assert.deepEqual(L.toggleHidden(['A', 'B'], 'b', false), ['A']);
  assert.deepEqual(L.toggleHidden(['B'], 'b', true), ['b']);
  assert.deepEqual(L.toggleHidden(undefined, 'B', true), ['B']);
});

test('mergeReady: needs 2 ticked names and a valid target', () => {
  assert.equal(L.mergeReady(['Katie'], 'Katie').ok, false);
  assert.equal(L.mergeReady(['Katie', 'Kate P'], '').ok, false);
  assert.match(L.mergeReady(['Katie', 'Kate P'], 'A, B').error, /commas/);
  assert.equal(L.mergeReady(['Katie Pitz', 'katie pitz'], 'Katie Pitz').ok, false);
  assert.deepEqual(L.mergeReady(['Katie', 'Katie Pitz', 'Kate P'], ' Katie Pitz '), { ok: true, from: ['Katie', 'Kate P'], to: 'Katie Pitz' });
  assert.deepEqual(L.mergeReady(['Katie', 'Kate P'], 'K Pitz'), { ok: true, from: ['Katie', 'Kate P'], to: 'K Pitz' });
});

// ── Board fits the window (item 7) ──────────────────────────────────────────
const BT = new Date(2026, 11, 7); // Monday
test('boardTracks: empty day columns collapse; Overdue, Later and No date never do', () => {
  const cols = L.boardColumns(BT, { dues: new Set(), weekend: false, showLater: true });
  const tr = L.boardTracks(cols, { overdue: 0, today: 2, later: 0, nodate: 0 }, new Set());
  const c = Object.fromEntries(tr.map((t) => [t.key, t.collapsed]));
  assert.equal(c.overdue, false);
  assert.equal(c.today, false);
  assert.equal(c.tomorrow, true);
  assert.equal(c.later, false);
  assert.equal(c.nodate, false);
});

test('boardTracks: a column the user opened stays open; a column with a task is open', () => {
  const cols = L.boardColumns(BT, { dues: new Set(), showLater: false });
  const tr = L.boardTracks(cols, { today: 0, tomorrow: 0, 'd:2026-12-09': 1 }, new Set(['tomorrow']));
  const c = Object.fromEntries(tr.map((t) => [t.key, t.collapsed]));
  assert.equal(c.today, true);
  assert.equal(c.tomorrow, false);
  assert.equal(c['d:2026-12-09'], false);
});

test('trackTemplate: rails are 56px, others share the width, a rail dragged over opens', () => {
  const tr = [{ key: 'a', collapsed: false }, { key: 'b', collapsed: true }, { key: 'c', collapsed: true }];
  assert.equal(L.trackTemplate(tr), 'minmax(200px,1fr) 56px 56px');
  assert.equal(L.trackTemplate(tr, 'c'), 'minmax(200px,1fr) 56px minmax(200px,1fr)');
});

test('a drop on a collapsed rail sets that day (the rail is a normal day column)', () => {
  const cols = L.boardColumns(BT, { showLater: false });
  const tomorrow = cols.find((c) => c.key === 'tomorrow');
  assert.equal(L.boardTracks(cols, {}, new Set()).find((t) => t.key === 'tomorrow').collapsed, true);
  assert.equal(L.dueForColumn(tomorrow, BT), '2026-12-08');
});

test('boardColumns: Overdue can be switched off, default on', () => {
  assert.equal(L.boardColumns(BT, {})[0].key, 'overdue');
  assert.equal(L.boardColumns(BT, { showOverdue: true })[0].key, 'overdue');
  assert.ok(!L.boardColumns(BT, { showOverdue: false }).some((c) => c.key === 'overdue'));
});

test('boardMode: phone layout below 900px; actions collapse under 240px columns', () => {
  assert.equal(L.boardMode(899), 'narrow');
  assert.equal(L.boardMode(900), 'wide');
  assert.equal(L.boardMode(390), 'narrow');
  assert.equal(L.actionsCollapsed(239), true);
  assert.equal(L.actionsCollapsed(240), false);
});

// ── Glass themes (item 8) ───────────────────────────────────────────────────
const CSS = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.css'), 'utf8');
const cssBlock = (sel) => { const m = CSS.match(new RegExp(sel.replace(/[[\]=.]/g, '\\$&') + '\\{([^}]*)\\}')); return m ? m[1] : ''; };
const cssVar = (block, name) => { const m = block.match(new RegExp('--' + name + ':([^;]+)')); return m ? m[1].trim() : null; };

test('glass levels: app.css carries the numbers Logic.GLASS says (alpha, blur, saturation)', () => {
  const off = (CSS.match(/:root\{(--ga-panel[^}]*)\}/) || [, ''])[1], low = cssBlock(':root[data-glass=low]'), high = cssBlock(':root[data-glass=high]');
  assert.equal(cssVar(off, 'ga-panel'), '100%');
  assert.equal(cssVar(off, 'g-blur'), '0px');
  assert.equal(cssVar(low, 'ga-panel'), '65%');
  assert.equal(cssVar(low, 'g-blur'), '10px');
  assert.equal(cssVar(high, 'ga-panel'), '42%');
  assert.equal(cssVar(high, 'g-blur'), '22px');
  assert.equal(cssVar(high, 'g-sat'), '1.5');
  for (const lv of ['low', 'high']) {
    const b = lv === 'low' ? low : high;
    assert.equal(cssVar(b, 'ga-panel'), Math.round(L.GLASS[lv].panel * 100) + '%');
    assert.equal(cssVar(b, 'ga-card'), Math.round(L.GLASS[lv].card * 100) + '%');
    assert.equal(cssVar(b, 'g-blur'), L.GLASS[lv].blur + 'px');
    assert.equal(cssVar(b, 'g-sat'), String(L.GLASS[lv].sat));
  }
  assert.match(cssVar(high, 'g-hi'), /inset 0 1px 0/);       // bright top edge
  assert.ok(cssVar(high, 'g-shadow'));                         // soft shadow
  assert.equal(cssVar(low, 'g-hi'), null);                     // Low: edge only, no highlight
  assert.match(CSS, /max-width:700px\)\{:root\[data-glass=high\]\{--g-blur:12px\}/);   // phone cap
  assert.ok(L.GLASS_PHONE_BLUR_MAX <= 12 && L.GLASS.low.blur <= 12);
});

test('glass: applies to columns, cards, filter bar, header, menus; not to the settings panel or sheets', () => {
  const rule = (CSS.match(/\.col,\.bar[^{]*\{[^}]*\}/) || [''])[0];
  for (const sel of ['.col', '.bar', '.menu', '.top', '.card']) assert.ok(rule.includes(sel), sel);
  assert.ok(rule.includes('backdrop-filter:blur(var(--g-blur))'));
  assert.ok(!/\.set\b[^{]*\{[^}]*backdrop-filter/.test(CSS) && !/\.sheet\b[^{]*\{[^}]*backdrop-filter/.test(CSS));
});

test('glass level choice: unset is Low on desktop and Off on a phone', () => {
  assert.equal(L.glassLevel(undefined, false), 'low');
  assert.equal(L.glassLevel(undefined, true), 'off');
  assert.equal(L.glassLevel('high', true), 'high');
  assert.equal(L.glassLevel('junk', false), 'low');
});

test('Frost and Aurora default to Glow with the reference colors', () => {
  const f = L.appearance(readTheme('frost'), {}), a = L.appearance(readTheme('aurora'), {});
  assert.equal(f.layer.mode, 'glow');
  assert.deepEqual(f.layer.glow, { base: '#eef3f6', g1: '#9fe0d8', g2: '#b9c8f2', g3: '#e6d3f5' });
  assert.equal(f.layer.background, '#eef3f6');
  assert.deepEqual(a.layer.glow, { base: '#0c1424', g1: '#2fb5a0', g2: '#7b5cd6', g3: '#2a6fb0' });
  assert.equal(L.appearance(readTheme('brand-light'), {}).layer.mode, 'solid');
});

test('Glow mode: every color can be changed; unset ones fall back to the theme; bad values ignored', () => {
  const th = readTheme('frost');
  const a = L.appearance(th, { bgMode: 'glow', glowBase: '#ffffff', glow1: '#ff0000', glow3: 'red; x' });
  assert.deepEqual(a.layer.glow, { base: '#ffffff', g1: '#ff0000', g2: '#b9c8f2', g3: '#e6d3f5' });
  const solid = L.appearance(th, { bgMode: 'solid' });
  assert.equal(solid.layer.mode, 'solid');
  assert.equal(solid.layer.glow, null);
  const reset = L.appearance(th, { bgMode: 'glow', glowBase: undefined, glow1: undefined });
  assert.deepEqual(reset.layer.glow, L.appearance(th, {}).layer.glow);
});

test('Glow settings round-trip through the stored prefs JSON', () => {
  const prefs = { bgMode: 'glow', glowBase: '#101010', glow1: '#123456', glow2: '#abcdef', glow3: '#fedcba', glass: 'high' };
  const back = JSON.parse(JSON.stringify(prefs));
  assert.deepEqual(L.appearance(readTheme('aurora'), back).layer.glow, { base: '#101010', g1: '#123456', g2: '#abcdef', g3: '#fedcba' });
});

test('gradient mode keeps two colors (Top and Bottom)', () => {
  const a = L.appearance(readTheme('frost'), { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#cccccc' });
  assert.match(a.layer.background, /linear-gradient\(180deg, #ffffff, #cccccc\)/);
});

test('contrast guard: worst case (lightest glow, most see-through panel) stays AA at every glass level, all themes', () => {
  const glows = ['#ffffff', '#fff2a0', '#9fe0d8', '#2fb5a0', '#7b5cd6', '#000000', '#ff00ff', '#00ffff'];
  for (const n of ['brand-light', 'brand-dark', 'frost', 'aurora']) {
    const th = readTheme(n), t = th.tokens;
    for (const lv of ['low', 'high']) {
      for (const g of glows) {
        const a = L.appearance(th, { bgMode: 'glow', glowBase: g, glow1: g, glow2: g, glow3: g, glass: lv });
        const alpha = (v, d) => (v ? parseInt(v, 10) / 100 : d);
        const panel = alpha(a.vars['ga-panel'], L.GLASS[lv].panel), card = alpha(a.vars['ga-card'], L.GLASS[lv].card), head = alpha(a.vars['ga-head'], panel);
        const check = (fill, a_, texts, label) => {
          const f = L.flatten(`rgba(${parseInt(fill.slice(1, 3), 16)},${parseInt(fill.slice(3, 5), 16)},${parseInt(fill.slice(5, 7), 16)},${a_})`, g);
          for (const c of texts) assert.ok(L.contrast(c, f) >= 4.49, `${n} ${lv} ${g} ${label} ${c} ${L.contrast(c, f).toFixed(2)}`);
        };
        check(t['glass-panel'] || t.panel, panel, [t.ink, t.body, t.mute], 'panel');
        check(t['glass-card'] || t.card, card, [t.ink, t.body, t.mute], 'card');
        check(t['header-bg'], Math.max(head, 0), [t['header-ink'], t['header-mute']], 'header');
      }
    }
  }
});

test('contrast guard: a picked glow that breaks contrast raises opacity and warns; the shipped colors do not', () => {
  const th = readTheme('aurora');
  const bad = L.appearance(th, { bgMode: 'glow', glowBase: '#ffffff', glow1: '#ffffff', glow2: '#ffffff', glow3: '#ffffff', glass: 'high' });
  assert.ok(bad.vars['ga-panel'] && parseInt(bad.vars['ga-panel'], 10) > 42);
  assert.ok(bad.warnings.some((w) => /more opaque/.test(w)));
  const fine = L.appearance(th, { glass: 'high' });
  assert.equal(fine.vars['ga-panel'], undefined);
  assert.deepEqual(fine.warnings, []);
  const off = L.appearance(th, { bgMode: 'glow', glowBase: '#ffffff', glass: 'off' });
  assert.equal(off.vars['ga-panel'], undefined);   // Off is already opaque
  assert.equal(L.glassOpacity('#000000', ['#ffffff'], ['#ffffff'], 0.4) >= 0.4, true);
});
