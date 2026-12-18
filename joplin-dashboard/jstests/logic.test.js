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
const CSS_FALLBACK = () => {
  const css = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.css'), 'utf8');
  const blk = css.slice(css.indexOf('/* tokens:fallback */'), css.indexOf('/* /tokens:fallback */'));
  const out = {};
  for (const m of blk.matchAll(/--([a-z0-9-]+):([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
};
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

// Text over the page background sits on a backing; the user's colors and the theme text never change.
const backed = (th, a, hex) => {
  const pct = a.vars['ga-bg'] ? parseInt(a.vars['ga-bg'], 10) / 100 : 0;
  const fill = th.tokens['glass-panel'] || th.tokens.panel;
  return L.flatten(`rgba(${[1, 3, 5].map((i) => parseInt(fill.slice(i, i + 2), 16)).join(',')},${pct})`, hex);
};

test('appearance: a hard-to-read solid color gets a backing, names what fails, and Fix it applies it', () => {
  const th = readTheme('aurora'); // light text
  const p = { bgMode: 'solid', bgSolid: '#ffffff', glass: 'off' };
  const a = L.appearance(th, p);
  assert.equal(a.vars['on-bg'], undefined);                       // text color is never changed
  assert.equal(a.issues.length, 1);
  assert.match(a.issues[0].text, /Summary line, toolbar and hints over your background color/);
  assert.equal(a.warnings.length, 1);
  const fixed = L.appearance(th, { ...p, contrast: { key: a.colorKey, choice: 'fix' } });
  assert.equal(fixed.issues.length, 0);
  assert.ok(L.contrast(th.tokens.ink, backed(th, fixed, '#ffffff')) >= 4.5);
  assert.ok(L.contrast(th.tokens.mute, backed(th, fixed, '#ffffff')) >= 4.5);
  const kept = L.appearance(th, { ...p, contrast: { key: a.colorKey, choice: 'keep' } });
  assert.equal(kept.issues.length, 0);                            // dismissed for this color set
  assert.equal(kept.layer.background, '#ffffff');
  const other = L.appearance(th, { ...p, bgSolid: '#fefefe', contrast: { key: a.colorKey, choice: 'keep' } });
  assert.equal(other.issues.length, 1);                           // a different color set asks again
});

test('appearance: names the gradient end that fails', () => {
  const th = readTheme('brand-light');
  const a = L.appearance(th, { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#101010' });
  assert.match(a.issues[0].text, /over the bottom of your gradient/);
  const b = L.appearance(readTheme('aurora'), { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#101010' });
  assert.match(b.issues[0].text, /over the top of your gradient/);
});

test('appearance: a readable color keeps the theme text and needs no backing', () => {
  const a = L.appearance(readTheme('brand-light'), { bgSolid: '#fff7e0' });
  assert.equal(a.vars['on-bg'], undefined);
  assert.equal(a.vars['ga-bg'], undefined);
  assert.deepEqual(a.issues, []);
  assert.equal(a.layer.background, '#fff7e0');
});

test('appearance: whatever color is picked, page text is AA once Fix it is on (200 colors, all themes)', () => {
  for (const n of ['brand-light', 'brand-dark', 'frost', 'aurora']) {
    const th = readTheme(n);
    for (let i = 0; i < 200; i++) {
      const hex = '#' + ((i * 2654435761) >>> 8 & 0xffffff).toString(16).padStart(6, '0');
      const p = { bgMode: 'solid', bgSolid: hex };
      const first = L.appearance(th, p);
      const a = L.appearance(th, { ...p, contrast: { key: first.colorKey, choice: 'fix' } });
      assert.equal(a.issues.length, 0);
      assert.ok(L.contrast(th.tokens.ink, backed(th, a, hex)) >= 4.5, `${n} ${hex} ink`);
      assert.ok(L.contrast(th.tokens.mute, backed(th, a, hex)) >= 4.5, `${n} ${hex} mute`);
    }
  }
});

test('appearance: theme defaults need no prompt and still give gradient and glow text a backing', () => {
  for (const n of ['brand-light', 'brand-dark', 'frost', 'aurora']) {
    const th = readTheme(n);
    for (const bg of [{ bgMode: 'gradient' }, { bgMode: 'glow' }, {}]) {
      const a = L.appearance(th, bg);
      assert.deepEqual(a.issues, [], n);
      if (a.layer.mode !== 'solid') assert.ok(parseInt(a.vars['ga-bg'], 10) >= 35, `${n} ${a.layer.mode}`);
    }
  }
});

test('appearance: gradient is checked at both ends', () => {
  const th = readTheme('brand-light'); // dark text
  const p = { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#000000' };
  const first = L.appearance(th, p);
  assert.match(first.layer.background, /^linear-gradient\(180deg, #ffffff, #000000\)$/);
  const a = L.appearance(th, { ...p, contrast: { key: first.colorKey, choice: 'fix' } });
  for (const end of ['#ffffff', '#000000']) assert.ok(L.contrast(th.tokens.ink, backed(th, a, end)) >= 4.5, end);
  const easy = L.appearance(th, { bgMode: 'gradient', bgGradA: '#ffffff', bgGradB: '#e0f0f0' });
  assert.deepEqual(easy.issues, []);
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

// ── Board columns (Board and Plan are one view) ─────────────────────────────
// 2026-12-07 is a Monday.
const keys = (day, o, wk) => L.boardColumns(L.parse(day), wk && L.parse(wk), o).map((c) => c.key);

test('board columns on Monday: Overdue, Today..Fri, weekend hidden, Later', () => {
  assert.deepEqual(keys('2026-12-07'), ['overdue', 'today', 'tomorrow', 'd:2026-12-09', 'd:2026-12-10', 'd:2026-12-11', 'later']);
});

test('current week omits past weekdays', () => {
  assert.deepEqual(keys('2026-12-10'), ['overdue', 'today', 'tomorrow', 'later']);
  assert.deepEqual(keys('2026-12-11'), ['overdue', 'today', 'later']);
  assert.deepEqual(keys('2026-12-13'), ['overdue', 'today', 'later']);
});

test('weekend rule: shown with tasks or with the toggle, never for past days', () => {
  assert.deepEqual(keys('2026-12-07', { dues: new Set(['2026-12-12']) }).slice(-3), ['d:2026-12-11', 'd:2026-12-12', 'later']);
  assert.deepEqual(keys('2026-12-07', { weekend: true }).slice(-4), ['d:2026-12-11', 'd:2026-12-12', 'd:2026-12-13', 'later']);
  assert.deepEqual(keys('2026-12-13', { weekend: true }), ['overdue', 'today', 'later']);
  assert.deepEqual(keys('2026-12-12', { weekend: true }), ['overdue', 'today', 'tomorrow', 'later']);
  assert.deepEqual(keys('2026-12-12'), ['overdue', 'today', 'later']);
  assert.deepEqual(keys('2026-12-12', { dues: new Set(['2026-12-13']) }), ['overdue', 'today', 'tomorrow', 'later']);
});

test('next week: Mon-Fri as d:date, Overdue still pinned, Today and Tomorrow keys only on those dates', () => {
  assert.deepEqual(keys('2026-12-07', {}, '2026-12-14'), ['overdue', 'd:2026-12-14', 'd:2026-12-15', 'd:2026-12-16', 'd:2026-12-17', 'd:2026-12-18', 'later']);
  assert.deepEqual(keys('2026-12-13', {}, '2026-12-14'), ['overdue', 'tomorrow', 'd:2026-12-15', 'd:2026-12-16', 'd:2026-12-17', 'd:2026-12-18', 'later']);
});

test('week can not be before the current week', () => {
  const t = L.parse('2026-12-10');
  assert.equal(L.iso(L.clampWeek(L.parse('2026-11-30'), t)), '2026-12-07');
  assert.equal(L.iso(L.clampWeek(L.parse('2026-12-16'), t)), '2026-12-14');
  assert.equal(L.iso(L.clampWeek(t, t)), '2026-12-07');
  assert.deepEqual(keys('2026-12-10', {}, '2026-11-02'), ['overdue', 'today', 'tomorrow', 'later']);
});

test('Later starts after the viewed week and holds After this week and No date; Before only on a later week', () => {
  const later = (wk) => L.boardColumns(L.parse('2026-12-10'), wk && L.parse(wk), {}).find((c) => c.key === 'later');
  assert.equal(later().from, '2026-12-14');
  assert.deepEqual(later().sections, ['later', 'nodate']);
  assert.equal(later('2026-12-14').from, '2026-12-21');
  assert.deepEqual(later('2026-12-14').sections, ['later', 'nodate', 'before']);
});

test('Overdue and Later can each be switched off', () => {
  assert.deepEqual(keys('2026-12-07', { showLater: false }), ['overdue', 'today', 'tomorrow', 'd:2026-12-09', 'd:2026-12-10', 'd:2026-12-11']);
  assert.ok(!keys('2026-12-07', { showOverdue: false }).includes('overdue'));
  assert.equal(keys('2026-12-07', { showOverdue: true })[0], 'overdue');
  assert.equal(keys('2026-12-07', {})[0], 'overdue');
});

test('boardKey puts every due date in exactly one section, for any week viewed', () => {
  const today = L.parse('2026-12-10'); // Thursday
  assert.equal(L.boardKey(null, today), 'nodate');
  assert.equal(L.boardKey('2026-12-09', today), 'overdue');
  assert.equal(L.boardKey('2026-12-10', today), 'today');
  assert.equal(L.boardKey('2026-12-11', today), 'tomorrow');
  assert.equal(L.boardKey('2026-12-13', today), 'd:2026-12-13');
  assert.equal(L.boardKey('2026-12-14', today), 'later');
  assert.equal(L.boardKey('2026-12-14', L.parse('2026-12-13')), 'later');   // Sunday: Monday is after the viewed week
  const next = L.parse('2026-12-14');
  assert.equal(L.boardKey('2026-12-09', today, next), 'overdue');     // overdue is pinned on every week
  assert.equal(L.boardKey('2026-12-11', today, next), 'before');
  assert.equal(L.boardKey('2026-12-15', today, next), 'd:2026-12-15');
  assert.equal(L.boardKey('2026-12-21', today, next), 'later');
  for (let w = 0; w < 5; w++) {
    const wk = L.add(L.monday(today), 7 * w);
    const cols = L.boardColumns(today, wk, { weekend: true });
    const have = new Set(cols.map((c) => c.key));
    for (let i = -5; i < 70; i++) {
      const k = L.boardKey(L.iso(L.add(today, i)), today, wk);
      assert.ok(have.has(L.columnOf(k)), `${w} ${i} ${k}`);
      if (k !== 'overdue' && k !== 'later' && k !== 'before') assert.ok(i >= 0);
    }
    assert.ok(have.has(L.columnOf(L.boardKey(null, today, wk))));
  }
});

test('dropping sets the date: day, After this week, No date clears, Before and Overdue take no drops', () => {
  const today = L.parse('2026-12-07');
  const col = (k, wk) => L.boardColumns(today, wk && L.parse(wk), { weekend: true }).find((c) => c.key === k);
  assert.equal(L.dueForColumn(col('today')), '2026-12-07');
  assert.equal(L.dueForColumn(col('tomorrow')), '2026-12-08');
  assert.equal(L.dueForColumn(col('d:2026-12-10')), '2026-12-10');
  assert.equal(L.dueForColumn(col('later'), 'nodate'), null);
  assert.equal(L.dueForColumn(col('later'), 'later'), '2026-12-14');
  assert.equal(L.dueForColumn(col('later', '2026-12-14'), 'later'), '2026-12-21');
  assert.equal(L.dueForColumn(col('later', '2026-12-14'), 'before'), undefined);
  assert.equal(L.dueForColumn(col('overdue')), undefined);
  assert.equal(L.dueForColumn(col('d:2026-12-15', '2026-12-14')), '2026-12-15');   // Later into a day of next week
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
    const keysOn = new Set(L.boardColumns(T0, T0, { weekend: true }).map((c) => c.key));
    for (const k of Object.keys(parts)) assert.ok(keysOn.has(L.columnOf(k)), k);
  }
});

test('weekend tasks still show without the toggle (their column appears)', () => {
  const open = L.filterTasks(SAMPLE, { owner: 'Katie' }).filter((t) => !t.done);
  const dues = new Set(open.map((t) => t.due));
  const have = new Set(L.boardColumns(T0, T0, { dues }).map((c) => c.key));
  for (const k of Object.keys(L.partition(open, T0))) assert.ok(have.has(L.columnOf(k)), k);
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

// ── Tasks tab ───────────────────────────────────────────────────────────────
// TODAY is Monday 2026-12-07: this week runs to Sunday 12-13.
const tk = (id, owners, due, nb, extra) => ({ id, owners, due, notebook_id: nb, notebook_name: 'NB ' + nb, notebook_color: '#' + nb, done: false, title: id, ...extra });
const TK = [
  tk('a', ['Jason'], '2026-12-01', 'x'),
  tk('b', ['Jason', 'Katie'], '2026-12-09', 'x'),
  tk('c', ['Katie'], null, 'x'),
  tk('d', ['Katie'], '2026-12-05', 'y'),
  tk('e', ['Katie'], '2026-12-07', 'y'),
  tk('f', ['Unassigned'], '2026-12-20', 'x'),
  tk('g', ['Mary'], '2026-12-01', 'x', { done: true }),
  tk('h', ['Claude'], '2026-12-13', 'y'),
  tk('i', ['Katie', 'Mary'], '2026-12-02', 'x', { title: 'Invoice Katie' }),
  tk('j', ['Jason'], '2026-12-14', 'y'),
];
const model = (o) => L.tasksModel(TK, TODAY, { me: 'Jason', owner: null, ...o });
const secIds = (sec) => sec.tasks.map((t) => t.id);

test('Tasks, group by Due: Overdue, Today, This week, Later, No date; empty sections left out', () => {
  const m = model({ group: 'due' });
  assert.deepEqual(m.sections.map((s) => s.name), ['Overdue', 'Today', 'This week', 'Later', 'No date']);
  assert.deepEqual(m.sections.map((s) => secIds(s)), [['a', 'i', 'd'], ['e'], ['b', 'h'], ['j', 'f'], ['c']]);
  assert.deepEqual(m.sections.map((s) => [s.count, s.overdue]), [[3, 3], [1, 0], [2, 0], [2, 0], [1, 0]]);
  assert.equal(m.total, 9);   // the done task is not here
  assert.deepEqual(model({ group: 'due', nb: 'y' }).sections.map((s) => s.key), ['overdue', 'today', 'week', 'later']);
});

test('Tasks, due boundaries: Sunday is This week, Monday after is Later, today is Today', () => {
  const g = (d) => L.dueGroup(d, TODAY);
  assert.deepEqual(['2026-12-06', '2026-12-07', '2026-12-08', '2026-12-13', '2026-12-14', null].map(g), ['overdue', 'today', 'week', 'week', 'later', 'nodate']);
});

test('Tasks, group by Notebook: A to Z, color kept, overdue first then due date then no date', () => {
  const m = model({ group: 'notebook' });
  assert.deepEqual(m.sections.map((s) => [s.name, s.color]), [['NB x', '#x'], ['NB y', '#y']]);
  assert.deepEqual(secIds(m.sections[0]), ['a', 'i', 'b', 'f', 'c']);
  assert.deepEqual(secIds(m.sections[1]), ['d', 'e', 'h', 'j']);
});

test('Tasks, group by Person: Jason first, then A to Z; a shared task is under each named owner, once in the total', () => {
  const m = model({ group: 'person' });
  assert.deepEqual(m.sections.map((s) => s.name), ['Jason', 'Claude', 'Katie', 'Mary', 'Unassigned']);
  assert.deepEqual(secIds(m.sections[0]), ['a', 'b', 'j']);
  assert.deepEqual(secIds(m.sections.find((s) => s.name === 'Katie')), ['i', 'd', 'e', 'b', 'c']);
  assert.deepEqual(secIds(m.sections.find((s) => s.name === 'Mary')), ['i']);   // the done task is not counted
  assert.equal(m.sections.reduce((n, s) => n + s.count, 0), 11);              // b and i are in two sections
  assert.equal(m.total, 9);                                                   // ...and once under Everyone
});

test('Tasks, Jason first even when the A to Z order would put others ahead', () => {
  const t = [tk('1', ['Amy'], null, 'x'), tk('2', ['Jason'], null, 'x'), tk('3', ['Zed'], null, 'x')];
  assert.deepEqual(L.tasksModel(t, TODAY, { group: 'person', me: 'Jason' }).sections.map((s) => s.name), ['Jason', 'Amy', 'Zed']);
});

test('Tasks, owner chip: Person shows only that person (shared tasks under them), the others group normally', () => {
  const m = model({ group: 'person', owner: 'Katie' });
  assert.deepEqual(m.sections.map((s) => s.name), ['Katie']);
  assert.equal(m.total, 5);
  assert.deepEqual(model({ group: 'due', owner: 'Katie' }).sections.map((s) => s.key), ['overdue', 'today', 'week', 'nodate']);
  assert.equal(model({ owner: 'Unassigned' }).total, 1);
});

test('Tasks, filters combine: owner chip + notebook + search', () => {
  assert.equal(model({ owner: 'Katie', nb: 'y' }).total, 2);
  assert.equal(model({ owner: 'Katie', nb: 'y', q: 'D' }).total, 1);           // d only: e's title has no D
  assert.equal(model({ nb: 'x', q: 'invoice' }).total, 1);                       // case-insensitive, task text
  assert.equal(model({ q: '  invoice  ' }).total, 1);
  assert.equal(model({ owner: 'Jason', q: 'invoice' }).total, 0);
  assert.deepEqual(model({ owner: 'Jason', q: 'zzz', group: 'person' }).sections, []);
  assert.equal(model({ q: '' }).total, 9);
});

test('Tasks, hide completed has no effect: only open tasks are listed either way', () => {
  assert.equal(model({ hideDone: true }).total, model({ hideDone: false }).total);
});

test('Tasks counts agree with the header tiles and the Board for the same filters', () => {
  for (const f of [{ owner: null, nb: null }, { owner: 'Jason', nb: null }, { owner: 'Katie', nb: 'y' }, { owner: null, nb: 'x' }]) {
    const view = L.filterTasks(TK, f);
    const k = L.kpis(view, TODAY, L.filterTasks(TK, { owner: null, nb: f.nb }));
    const by = Object.fromEntries(L.tasksModel(TK, TODAY, { group: 'due', ...f }).sections.map((s) => [s.key, s.count]));
    assert.equal(by.overdue || 0, k.overdue, 'overdue ' + JSON.stringify(f));
    assert.equal(by.today || 0, k.today, 'today ' + JSON.stringify(f));
    assert.equal((by.today || 0) + (by.week || 0), k.week, 'week ' + JSON.stringify(f));
    const board = L.partition(view, TODAY, L.monday(TODAY));
    assert.equal(by.overdue || 0, (board.overdue || []).length);
    assert.equal(L.tasksModel(TK, TODAY, { group: 'person', ...f }).total, view.filter((t) => !t.done).length);
    assert.equal(L.tasksModel(TK, TODAY, { group: 'notebook', ...f }).sections.reduce((n, s) => n + s.count, 0), view.filter((t) => !t.done).length);
  }
});

test('Tasks: bulk assign to Jason, then Jason is in Tasks > Person, Hide and Merge', () => {
  const t = [tk('1', ['Unassigned'], null, 'x', { note_id: 'n' }), tk('2', ['Unassigned'], null, 'x', { note_id: 'n' }), tk('3', ['Katie'], null, 'x', { note_id: 'm' })];
  L.applyBulkLocal(t, t.slice(0, 2), new Set(['n']), new Set(), 'Jason');   // what the page does after the write
  assert.deepEqual(L.tasksModel(t, TODAY, { group: 'person', me: 'Jason' }).sections.map((s) => [s.name, s.count]), [['Jason', 2], ['Katie', 1]]);
  const stats = { Jason: { open: 2, total: 2 }, Katie: { open: 1, total: 1 }, Unassigned: { open: 0, total: 0 } };   // the server's owner_stats
  assert.deepEqual(L.peopleList(t, [], [], stats).map((p) => p.name), ['Jason', 'Katie']);                       // Merge list
  assert.deepEqual(L.peopleList(t, ['jason'], [], stats).filter((p) => p.hidden).map((p) => p.name), ['Jason']);  // Hide list
  assert.ok(L.peopleList(t, [], [], null).some((p) => p.name === 'Jason'));                                       // without server stats too
});

test('Tasks prefs: group by defaults to Due, bad values fall back; collapse toggles per section id', () => {
  assert.equal(L.taskGroup({}), 'due');
  assert.equal(L.taskGroup(null), 'due');
  assert.equal(L.taskGroup({ tkGroup: 'person' }), 'person');
  assert.equal(L.taskGroup({ tkGroup: 'nope' }), 'due');
  const id = L.sectionId('due', 'overdue');
  assert.equal(id, 'due:overdue');
  assert.deepEqual(L.toggleClosed(undefined, id), ['due:overdue']);
  assert.deepEqual(L.toggleClosed(['due:overdue', 'person:Katie'], id), ['person:Katie']);
  assert.notEqual(L.sectionId('notebook', 'x'), L.sectionId('person', 'x'));   // each grouping keeps its own state
});

test('#people redirects to #tasks; #plan still goes to Board; unknown goes to Today', () => {
  assert.deepEqual(L.VIEWS, ['today', 'board', 'tasks']);
  assert.equal(L.viewFromHash('#people'), 'tasks');
  assert.equal(L.viewFromHash('people'), 'tasks');
  assert.equal(L.viewFromHash('#tasks'), 'tasks');
  assert.equal(L.viewFromHash('#plan'), 'board');
  assert.equal(L.viewFromHash('#board'), 'board');
  assert.equal(L.viewFromHash(''), 'today');
  assert.equal(L.viewFromHash('#nope'), 'today');
});

test('bulk preview: leaving lines out drops them from the line and note counts', () => {
  const plan = { lines: 5, notes: [{ note_id: 'n1', title: 'A', count: 3 }, { note_id: 'n2', title: 'B', count: 2 }] };
  assert.deepEqual(L.bulkRemaining(plan, new Set()), { lines: 5, notes: plan.notes });
  assert.deepEqual(L.bulkRemaining(plan, new Set(['n1:aaa111', 'n1:bbb222'])), { lines: 3, notes: [{ note_id: 'n1', title: 'A', count: 1 }, { note_id: 'n2', title: 'B', count: 2 }] });
  assert.deepEqual(L.bulkRemaining(plan, new Set(['n2:x', 'n2:y'])).notes.map((n) => n.note_id), ['n1']);   // a note with nothing left is not written
  assert.equal(L.bulkRemaining(plan, new Set(['n1:a', 'n1:b', 'n1:c', 'n2:d', 'n2:e'])).lines, 0);
  assert.equal(L.lineKey({ note_id: 'n1', id: 'abc123' }), 'n1:abc123');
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
test('peopleList: open and total counts incl. done, no Unassigned, Jason listed like anyone, hidden flagged, extra names listed', () => {
  const t = [mk('1', ['Katie']), mk('2', ['Katie', 'Jason']), mk('3', ['Laura'], null, { done: true }), mk('4', ['Unassigned']), mk('5', ['Katie'], null, { done: true })];
  assert.deepEqual(L.peopleList(t, ['laura']), [
    { name: 'Katie', open: 2, total: 3, count: 3, hidden: false }, { name: 'Jason', open: 1, total: 1, count: 1, hidden: false },
    { name: 'Laura', open: 0, total: 1, count: 1, hidden: true }]);
  assert.deepEqual(L.peopleList(t, [], ['Katie Pitz']).map((p) => [p.name, p.open, p.total]), [['Katie', 2, 3], ['Jason', 1, 1], ['Laura', 0, 1], ['Katie Pitz', 0, 0]]);
});

test('peopleList: server stats (with done tasks) win over the visible tasks, Jason included, Unassigned left out', () => {
  const r = L.peopleList([mk('1', ['Katie'])], [], ['New'], { Katie: { open: 9, total: 70 }, Jason: { open: 5, total: 5 }, Unassigned: { open: 1, total: 1 } });
  assert.deepEqual(r.map((p) => [p.name, p.open, p.total]), [['Katie', 9, 70], ['Jason', 5, 5], ['New', 0, 0]]);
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

test('similarOwners: one letter inserted, dropped or changed on names of 4+ letters (Siva/Shiva)', () => {
  const ex = [{ name: 'Shiva', open: 1, total: 4 }, { name: 'Shiva Kumar', open: 1, total: 2 }, { name: 'Priya', open: 1, total: 1 }];
  assert.deepEqual(L.similarOwners('Siva', ex).map((x) => x.name), ['Shiva', 'Shiva Kumar']);      // insert, also against the first name of two
  assert.deepEqual(L.similarOwners('Shiva', [{ name: 'Siva', total: 1 }]).map((x) => x.name), ['Siva']);   // delete
  assert.deepEqual(L.similarOwners('Priyo', ex).map((x) => x.name), ['Priya']);                 // substitute
  assert.deepEqual(L.similarOwners('Dana Shiv', [{ name: 'Shiva Kumar', total: 1 }]).map((x) => x.name), ['Shiva Kumar']);   // any name part
  assert.equal(L.similarOwners('Siva', ex)[0].reason, 'almost the same spelling');
});

test('similarOwners: Katie/Katy (same first three letters, two edits) and 4+ letter limit', () => {
  assert.deepEqual(L.similarOwners('Katy', [{ name: 'Katie', total: 3 }]).map((x) => x.name), ['Katie']);
  assert.deepEqual(L.similarOwners('Katie', [{ name: 'Katy', total: 3 }]).map((x) => x.name), ['Katy']);
  assert.deepEqual(L.similarOwners('Katy Lee', [{ name: 'Katie Pitz', total: 3 }]).map((x) => x.name), ['Katie Pitz']);
  assert.deepEqual(L.similarOwners('Jon', [{ name: 'Jan', total: 1 }]).map((x) => x.name), ['Jan']);   // the old whole-name rule (3+ letters) still applies
  assert.deepEqual(L.similarOwners('Al Xu', [{ name: 'Ed Xi', total: 1 }]), []);                       // short names are not token-matched
  assert.deepEqual(L.similarOwners('Mark', [{ name: 'Lane', total: 1 }]), []);                         // two edits, different start
  assert.deepEqual(L.similarOwners('Dane', [{ name: 'Dana', total: 1 }]).map((x) => x.name), ['Dana']);   // one substitution flags, by design
  assert.deepEqual(L.similarOwners('Dale', [{ name: 'Dana', total: 1 }]), []);                              // two edits and a different start: no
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
const colsOf = (o, wk) => L.boardColumns(BT, wk, o);
const layout = (cols, counts, o) => L.boardTracks(cols, counts, o);
const collapsedKeys = (lay) => lay.tracks.filter((t) => t.collapsed).map((t) => t.key);

test('Expand week on: nothing collapses, however empty or narrow; board scrolls when it can not fit', () => {
  const cols = colsOf({ weekend: true });
  for (const width of [900, 1200, 2560]) {
    const lay = layout(cols, {}, { width, gap: 12, expandWeek: true });
    assert.deepEqual(collapsedKeys(lay), []);
    assert.equal(lay.min, L.COL_MIN_PX);
  }
  assert.equal(layout(cols, {}, { width: 900, gap: 12, expandWeek: true }).scroll, true);
  assert.equal(layout(cols, {}, { width: 2560, gap: 12, expandWeek: true }).scroll, false);
});

test('Expand week off: empty days collapse only when columns do not fit, furthest day first, Today never', () => {
  const cols = colsOf({ weekend: true });            // overdue, 7 days, later = 9 columns
  const counts = { today: 0 };
  const wide = layout(cols, counts, { width: 2560, gap: 12, expandWeek: false });
  assert.deepEqual(collapsedKeys(wide), []);          // fits: no rail even though all are empty
  const tight = layout(cols, counts, { width: 1300, gap: 12, expandWeek: false });
  const gone = collapsedKeys(tight);
  assert.ok(gone.length > 0 && !gone.includes('today'));
  assert.ok(!gone.includes('overdue') && !gone.includes('later'));
  const days = cols.filter((c) => c.kind === 'day').map((c) => c.key);
  const idx = gone.map((k) => days.indexOf(k)).sort((a, b) => a - b);
  assert.deepEqual(idx, [...Array(idx.length)].map((_, i) => days.length - idx.length + i)); // a tail of the week
  assert.equal(tight.scroll, false);
});

test('Expand week off: a column with tasks or opened by the user is never collapsed', () => {
  const cols = colsOf({});
  const lay = layout(cols, { 'd:2026-12-11': 2 }, { width: 900, gap: 12, expandWeek: false, expanded: new Set(['tomorrow']) });
  const gone = collapsedKeys(lay);
  assert.ok(!gone.includes('d:2026-12-11') && !gone.includes('tomorrow') && !gone.includes('today'));
});

test('Expand week off: no horizontal scroll from 900px up with 1, 2 or 5 non-empty days, with and without weekend', () => {
  for (const weekend of [false, true]) {
    const cols = colsOf({ weekend });
    const days = cols.filter((c) => c.kind === 'day').map((c) => c.key);
    for (const nonEmpty of [1, 2, 5]) {
      const counts = {}; days.slice(0, nonEmpty).forEach((k) => { counts[k] = 3; });
      for (const width of [900, 1000, 1200, 1440, 2560]) {
        if (weekend && nonEmpty === 5 && width < 1100) continue;   // 7 busy day columns + Overdue + Later need ~1050px at the floor
        const lay = layout(cols, counts, { width, gap: 12, expandWeek: false });
        assert.equal(lay.scroll, false, `${weekend} ${nonEmpty} ${width}`);
        assert.ok(lay.min >= L.COL_FLOOR_PX && lay.min <= L.COL_MIN_PX);
      }
    }
  }
});

test('trackTemplate: rails 56px, columns minmax(min, 560px) so leftover width is not stretched; a dragged-over rail opens', () => {
  const lay = { min: 168, tracks: [{ key: 'a', collapsed: false }, { key: 'b', collapsed: true }, { key: 'c', collapsed: true }] };
  assert.equal(L.trackTemplate(lay), 'minmax(168px,560px) 56px 56px');
  assert.equal(L.trackTemplate(lay, 'c'), 'minmax(168px,560px) 56px minmax(168px,560px)');
});

test('a drop on a collapsed rail sets that day (the rail is a normal day column)', () => {
  const cols = colsOf({ showLater: false });
  const tomorrow = cols.find((c) => c.key === 'tomorrow');
  assert.equal(collapsedKeys(layout(cols, {}, { width: 600, gap: 12, expandWeek: false })).includes('tomorrow'), true);
  assert.equal(L.dueForColumn(tomorrow), '2026-12-08');
});

test('boardMode: phone layout below 900px; actions collapse under 240px columns', () => {
  assert.equal(L.boardMode(899), 'narrow');
  assert.equal(L.boardMode(900), 'wide');
  assert.equal(L.boardMode(390), 'narrow');
  assert.equal(L.actionsCollapsed(239), true);
  assert.equal(L.actionsCollapsed(240), false);
});

// ── Today: KPIs and Highest-impact (T21) ────────────────────────────────────
const KT = L.parse('2026-12-09'); // Wednesday
const kt = (id, owners, due, extra) => ({ id, title: id, owners, due, done: false, notebook_id: 'n1', ...extra });
const KSET = [
  kt('a', ['Jason'], '2026-12-01'), kt('b', ['Jason', 'Katie'], '2026-12-07'), kt('c', ['Katie'], '2026-12-09'),
  kt('d', ['Jason'], '2026-12-09'), kt('e', ['Unassigned'], '2026-12-10'), kt('f', ['Katie'], '2026-12-13'),
  kt('g', ['Jason'], '2026-12-14'), kt('h', ['Unassigned'], null), kt('i', ['Katie'], '2026-12-09', { done: true }),
  kt('j', ['Katie'], '2026-12-04', { done: true }), kt('k', ['Unassigned'], '2026-12-08', { notebook_id: 'n2' }),
];

test('KPI counts equal the Board counts under the same filters', () => {
  for (const f of [{}, { owner: 'Jason' }, { owner: 'Katie' }, { nb: 'n1' }, { owner: 'Katie', nb: 'n1' }, { owner: 'Unassigned' }]) {
    const view = L.filterTasks(KSET, f), ownerFree = L.filterTasks(KSET, { ...f, owner: null });
    const k = L.kpis(view, KT, ownerFree);
    const cols = L.boardColumns(KT, KT, { weekend: true });
    const count = (key) => view.filter((t) => !t.done && t.due && L.boardKey(t.due, KT, KT) === key).length;
    assert.equal(k.overdue, count('overdue'), JSON.stringify(f));
    assert.equal(k.today, count('today'), JSON.stringify(f));
    const dayKeys = cols.filter((c) => c.kind === 'day').map((c) => c.key);
    assert.equal(k.week, dayKeys.reduce((n, key) => n + count(key), 0), JSON.stringify(f));
    const chips = L.ownerChips(L.filterTasks(KSET, { ...f, owner: null }).filter((t) => !t.done), { me: 'Jason' });
    assert.equal(k.unassigned, chips.unassigned, JSON.stringify(f));
  }
});

test('KPI counts: overdue, today and this week skip done tasks; Unassigned ignores the owner chip', () => {
  const k = L.kpis(L.filterTasks(KSET, { owner: 'Jason' }), KT, L.filterTasks(KSET, {}));
  assert.deepEqual(k, { today: 1, overdue: 2, week: 1, unassigned: 3 });
});

test('highestImpact: overdue first, oldest first, then due today, then shared, never done tasks', () => {
  const r = L.highestImpact(KSET, KT);
  assert.equal(r.task.id, 'a');                                   // 8 days overdue beats 2 days overdue
  assert.equal(r.tier, 'overdue');
  assert.equal(r.reason, 'Overdue 8 days');
  const noOver = KSET.filter((t) => !['a', 'b', 'k'].includes(t.id));
  const t = L.highestImpact(noOver, KT);
  assert.equal(t.tier, 'today');
  assert.equal(t.task.id, 'c');                                   // c and d are both due today, title breaks the tie
  const shared = [kt('x', ['Jason'], '2026-12-09'), kt('y', ['Jason', 'Katie', 'Lexi'], '2026-12-09')];
  const s = L.highestImpact(shared, KT);
  assert.equal(s.task.id, 'y');
  assert.equal(s.reason, 'Due today, shared by 3 owners');
});

test('highestImpact: tiers after today, no tasks, and ties are stable', () => {
  assert.equal(L.highestImpact([], KT), null);
  assert.equal(L.highestImpact([kt('x', ['Jason'], '2026-12-09', { done: true })], KT), null);
  assert.equal(L.highestImpact([kt('g', ['Jason'], '2026-12-14'), kt('e', ['Jason'], '2026-12-11')], KT).task.id, 'e');
  assert.equal(L.highestImpact([kt('g', ['Jason'], '2026-12-14'), kt('e', ['Jason'], '2026-12-11')], KT).reason, 'Next due this week');
  assert.equal(L.highestImpact([kt('g', ['Jason'], '2026-12-14'), kt('h', ['Jason'], null)], KT).tier, 'later');
  assert.equal(L.highestImpact([kt('z', ['Jason'], null), kt('m', ['Jason'], null)], KT).task.id, 'm');
  assert.equal(L.highestImpact([kt('o1', ['Jason'], '2026-12-08'), kt('o2', ['Jason', 'Katie'], '2026-12-08')], KT).task.id, 'o2'); // same age: shared wins
});

const FILTERS = [{}, { owner: 'Jason' }, { owner: 'Katie' }, { nb: 'n1' }, { owner: 'Katie', nb: 'n1' }, { owner: 'Unassigned' }];
const modelFor = (f) => L.todayModel(L.filterTasks(KSET, f), KT, L.filterTasks(KSET, { ...f, owner: null }));
const ids = (list) => list.map((t) => t.id);

test('Today: Due today column == Due today tile == Board Today column, same filters', () => {
  for (const f of FILTERS) {
    const m = modelFor(f), view = L.filterTasks(KSET, f);
    const board = view.filter((t) => !t.done && L.boardKey(t.due, KT, KT) === 'today');
    assert.equal(m.dueToday.items.length, m.kpis.today, JSON.stringify(f));
    assert.equal(m.dueToday.count, m.dueToday.items.length);      // count equals the cards shown
    assert.deepEqual(ids(board).sort(), ids(m.dueToday.items).sort());
  }
});

test('Today: Overdue tile == Overdue column == Board Overdue column, every count equals its cards', () => {
  for (const f of FILTERS) {
    const m = modelFor(f), view = L.filterTasks(KSET, f);
    const board = view.filter((t) => !t.done && L.boardKey(t.due, KT, KT) === 'overdue');
    assert.equal(m.overdue.items.length, m.kpis.overdue, JSON.stringify(f));
    assert.equal(m.overdue.count, m.overdue.items.length);
    assert.deepEqual(ids(board).sort(), ids(m.overdue.items).sort());
  }
});

test('Today: a task never appears twice; the highest-impact task stays in its own column, first', () => {
  for (const f of FILTERS) {
    const m = modelFor(f);
    const all = [...m.dueToday.items, ...m.overdue.items, ...m.coming.tomorrow, ...m.coming.week];
    assert.equal(new Set(ids(all)).size, all.length, JSON.stringify(f));
    assert.ok(all.every((t) => !t.done));
    assert.ok(m.dueToday.items.every((t) => t.due === '2026-12-09'));
    assert.ok(m.overdue.items.every((t) => t.due < '2026-12-09'));
    if (m.start) {
      const col = m.start.tier === 'overdue' ? m.overdue : m.dueToday;
      assert.equal(col.items[0].id, m.start.task.id);              // sorted to the top of its own column
      assert.ok(['overdue', 'today'].includes(m.start.tier));
      const other = m.start.tier === 'overdue' ? m.dueToday : m.overdue;
      assert.ok(!ids(other.items).includes(m.start.task.id));
    }
  }
  const m = modelFor({ owner: 'Jason' });
  assert.equal(m.start.task.id, 'a');
  assert.equal(m.overdue.items[0].id, 'a');
  assert.equal(m.overdue.items.length, m.kpis.overdue);
});

test('Today: nothing urgent means no pinned card, and undated or later tasks are not on Today', () => {
  const m = L.todayModel([kt('g', ['Jason'], '2026-12-20'), kt('h', ['Jason'], null), kt('w', ['Jason'], '2026-12-11')], KT);
  assert.equal(m.start, null);
  assert.equal(m.dueToday.items.length + m.overdue.items.length, 0);
  assert.deepEqual(ids(m.coming.week), ['w']);
});

test('header tile clicks: on Today Due today and Overdue scroll; everything else opens the Board', () => {
  assert.deepEqual(L.kpiTarget('today', 'today'), { kind: 'scroll', section: 'today' });
  assert.deepEqual(L.kpiTarget('today', 'overdue'), { kind: 'scroll', section: 'overdue' });
  assert.equal(L.kpiTarget('today', 'week').kind, 'board');
  assert.equal(L.kpiTarget('today', 'unassigned').owner, 'Unassigned');
  for (const v of ['board', 'tasks']) for (const id of ['today', 'overdue', 'week', 'unassigned']) assert.equal(L.kpiTarget(v, id).kind, 'board', v + id);
  assert.equal(L.kpiTarget('tasks', 'overdue').overdueOn, true);
});

test('summary line carries the greeting', () => {
  assert.equal(L.summaryLine('Good evening', 'Jason', 'Jason', { open: 103, overdue: 2 }), 'Good evening, Jason · 103 open, 2 overdue');
  assert.equal(L.summaryLine('Good evening', 'Jason', 'Katie', { open: 8, overdue: 1 }), 'Good evening, Jason · Katie · 8 open, 1 overdue');
  assert.equal(L.summaryLine('Good morning', 'Jason', null, { open: 9, overdue: 0 }), 'Good morning, Jason · Everyone · 9 open, 0 overdue');
});

// ── Phone pass (T22) ────────────────────────────────────────────────────────
test('phone pill row: Overdue pill is there when Overdue is on and has tasks, red column first', () => {
  const cols = L.boardColumns(KT, KT, { showOverdue: true });
  const counts = { overdue: 2, today: 1 };
  const pills = L.phoneColumns(cols, counts).map((c) => c.key);
  assert.equal(pills[0], 'overdue');
  assert.ok(pills.includes('today') && pills.includes('later'));
  assert.ok(!L.phoneColumns(cols, { overdue: 0 }).some((c) => c.kind === 'overdue'));          // nothing overdue: no pill
  assert.ok(!L.phoneColumns(L.boardColumns(KT, KT, { showOverdue: false }), counts).some((c) => c.kind === 'overdue')); // toggled off: no pill
});

test('Board filter sheet toggles: defaults, toggling, and they survive a save and load', () => {
  assert.equal(L.boardPref({}, 'bdOverdue'), true);
  assert.equal(L.boardPref({}, 'expand'), true);
  assert.equal(L.boardPref({}, 'bdLater'), true);
  assert.equal(L.boardPref({}, 'weekend'), false);
  let p = {};
  for (const k of ['bdOverdue', 'expand', 'bdLater', 'weekend']) p = L.toggleBoardPref(p, k);
  assert.deepEqual([p.bdOverdue, p.expand, p.bdLater, p.weekend], [false, false, false, true]);
  const saved = JSON.parse(JSON.stringify(p));                    // what localStorage keeps
  assert.deepEqual(['bdOverdue', 'expand', 'bdLater', 'weekend'].map((k) => L.boardPref(saved, k)), [false, false, false, true]);
  assert.equal(L.boardPref(L.toggleBoardPref(saved, 'weekend'), 'weekend'), false);
});

const APP_CSS = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.css'), 'utf8');
const HTML = fs.readFileSync(path.join(__dirname, '..', 'static', 'index.html'), 'utf8');

test('app.css braces balance (a stray brace silently drops every rule after it)', () => {
  let d = 0;
  for (const c of APP_CSS.replace(/\/\*[^]*?\*\//g, '')) { if (c === '{') d++; if (c === '}') d--; assert.ok(d >= 0, 'extra closing brace'); }
  assert.equal(d, 0);
});

test('phone breakpoints: Board phone layout below 900px, header and bottom nav at 700px', () => {
  assert.equal(L.boardMode(899), 'narrow');
  assert.equal(L.boardMode(900), 'wide');
  assert.match(APP_CSS, /@media\(max-width:700px\)/);
  assert.match(APP_CSS, /@media\(max-width:899px\)/);
});

test('bottom nav: three tabs with icons and labels, fixed, safe-area aware, desktop hidden', () => {
  const nav = HTML.match(/<nav class="bnav"[\s\S]*?<\/nav>/)[0];
  for (const v of ['today', 'board', 'tasks']) assert.match(nav, new RegExp(`id="b-${v}"[\\s\\S]*?<svg`));
  assert.ok(!/b-plan/.test(nav));
  const rule = APP_CSS.match(/\.bnav\{([^}]*)\}/g).join('');
  assert.match(rule, /display:none/);
  assert.match(APP_CSS, /\.bnav\{[^}]*position:fixed[^}]*env\(safe-area-inset-bottom/);
});

test('card actions: phone shows the icon row (+1, date, person, ⋯) and never the hover row', () => {
  const app = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
  for (const act of ['d1', 'date', 'owner', 'dots']) assert.match(app, new RegExp(`class="ca[^"]*" data-act="${act}"`));
  assert.match(APP_CSS, /@media\(max-width:899px\)\{[^]*?\.card:not\(\.done\) \.cacts\{display:flex\}/);
  assert.match(APP_CSS, /@media\(max-width:899px\)\{[^]*?\.card \.acts\{display:none!important\}/);
  // v2.3.3 regression: the hover row may only appear on devices with a real hover (it ate the ⋯ tap on phone).
  for (const m of APP_CSS.matchAll(/[^{}]*:hover \.acts[^{}]*\{display:flex\}/g)) {
    const before = APP_CSS.slice(0, m.index);
    assert.match(before.slice(before.lastIndexOf('@media')), /^@media \(hover:hover\) and \(pointer:fine\)\{[^}]*$/, m[0]);
  }
});

test('phone: glass defaults to Off and blur is capped at 12px', () => {
  assert.equal(L.glassLevel(undefined, true), 'off');
  assert.equal(L.glassLevel(undefined, false), 'low');
  assert.equal(L.GLASS_PHONE_BLUR_MAX, 12);
  assert.match(APP_CSS, /max-width:700px[^}]*\{[^]*?--g-blur:12px|--g-blur:min\(/);
});

// ── Reassign wording ────────────────────────────────────────────────────────
test('Reassign, several owners: step 1 asks which to replace, marks current owners, offers Add another owner', () => {
  const t = { id: 'x', owners: ['Jason', 'Katie Pitz'] };
  const s1 = L.reassignStep1(t);
  assert.equal(s1.title, 'Replace which owner?');
  assert.deepEqual(s1.names, ['Jason', 'Katie Pitz']);
  assert.equal(s1.mark, 'current');
  assert.equal(s1.extra.label, 'Add another owner');
  assert.equal(L.reassignTitle(t, 'replace', 'Katie Pitz'), 'Reassign Katie Pitz to…');
  assert.equal(L.reassignTitle(t, 'add'), 'Add another owner');
});

test('Reassign, one owner: no step 1, straight to the new name; Assign keeps its title', () => {
  const t = { id: 'x', owners: ['Pat'] };
  assert.equal(L.reassignStep1(t), null);
  assert.equal(L.reassignTitle(t, 'set'), 'Reassign Pat to…');
  assert.equal(L.reassignStep1({ id: 'x', owners: ['Unassigned'] }), null);
  assert.equal(L.reassignTitle({ id: 'x', owners: ['Unassigned'] }, 'set'), 'Assign to…');
});

// ── Initials circles ────────────────────────────────────────────────────────
test('personHue is stable, ignores case and spacing, stays in the palette', () => {
  assert.equal(L.personHue('Katie Pitz'), L.personHue('  katie   PITZ '));
  assert.equal(L.personHue('Katie Pitz'), L.personHue('Katie Pitz'));
  const seen = new Set();
  for (const n of ['Katie Pitz', 'Jason', 'Lexi', 'Jonathan', 'Kate P', 'Marty', 'Mary', 'Eduardo', 'Katy', 'Core team', 'Pat', 'Quinn']) {
    const h = L.personHue(n);
    assert.ok(Number.isInteger(h) && h >= 1 && h <= L.AV_COUNT, n);
    seen.add(h);
  }
  assert.ok(seen.size >= 5, 'names spread over the palette');
});

test('initials: first and last word, one letter for a single name', () => {
  assert.equal(L.initials('Katie Pitz'), 'KP');
  assert.equal(L.initials('jason'), 'J');
  assert.equal(L.initials('Mary Jo Smith'), 'MS');
  assert.equal(L.initials('  '), '?');
});

test('initials circle colors are AA in every theme (text on circle, circle on card and panel)', () => {
  const fb = CSS_FALLBACK();
  for (const n of fs.readdirSync(THEME_DIR).filter((f) => f.endsWith('.json')).map((f) => f.replace('.json', ''))) {
    const th = readTheme(n), dark = th.scheme === 'dark';
    const pick = (v) => { const m = v.match(/light-dark\((#[0-9a-f]{6}),(#[0-9a-f]{6})\)/i); return m ? m[dark ? 2 : 1] : v; };
    const ink = pick(fb['av-ink']);
    for (let i = 1; i <= L.AV_COUNT; i++) {
      const bg = pick(fb['av-' + i]);
      assert.ok(L.contrast(ink, bg) >= 4.5, `${n} av-${i} initials ${L.contrast(ink, bg).toFixed(2)}`);
      for (const surf of ['card', 'panel']) {
        const c = L.contrast(bg, th.tokens[surf]);
        assert.ok(c === null || c >= 3, `${n} av-${i} on ${surf} ${c}`);
      }
    }
  }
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


// ── Settings migration and phone fixes ────────────────────────────────────────
const FIX = (n) => JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', n), 'utf8'));

test('migratePrefs: pre-redesign dashPrefs fixture (Orbit gone, Plan keys mapped or dropped)', () => {
  const raw = FIX('dashPrefs_pre_redesign.json');
  const { prefs, changed } = L.migratePrefs(raw);
  assert.ok(changed);
  assert.strictEqual(prefs.th, 'frost');
  assert.strictEqual(prefs.weekend, true, 'an existing Board value wins over the old Plan key');
  assert.strictEqual(prefs.bdLater, false, 'planLater maps to bdLater when Board has none');
  for (const k of Object.keys(prefs)) assert.ok(!/^plan/i.test(k), k);
  assert.deepStrictEqual({ glass: prefs.glass, hide: prefs.hide, z: prefs.z, accent: prefs.accent }, { glass: 'high', hide: true, z: 110, accent: '#0c7b7b' });
  // Running it again changes nothing.
  const again = L.migratePrefs(prefs);
  assert.strictEqual(again.changed, false);
  assert.deepStrictEqual(again.prefs, prefs);
});

test('migratePrefs: empty, missing, broken and current prefs', () => {
  assert.deepStrictEqual(L.migratePrefs(null), { prefs: {}, changed: false });
  assert.deepStrictEqual(L.migratePrefs({}), { prefs: {}, changed: false });
  assert.strictEqual(L.migratePrefs([1]).changed, true);
  assert.deepStrictEqual(L.migratePrefs({ th: 'aurora', bdOverdue: false }), { prefs: { th: 'aurora', bdOverdue: false }, changed: false });
  assert.deepStrictEqual(L.migratePrefs({ th: 'orbit' }).prefs, { th: 'frost' });
  assert.deepStrictEqual(L.migratePrefs({ planWeekend: true }).prefs, { weekend: true });
  assert.deepStrictEqual(L.migratePrefs({ planWeekend: 'yes' }).prefs, {}, 'non-boolean Plan value is dropped');
});

test('app.js and theme.js read dashPrefs through migratePrefs', () => {
  const app = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
  const theme = fs.readFileSync(path.join(__dirname, '..', 'static', 'theme.js'), 'utf8');
  assert.match(app, /L\.migratePrefs\(JSON\.parse\(localStorage\.getItem\('dashPrefs'\)\)\)/);
  assert.match(theme, /migratePrefs\(JSON\.parse\(localStorage\.getItem\('dashPrefs'\)\)\)/);
});

test('no references to removed assets (Orbit theme, Cormorant)', () => {
  const root = path.join(__dirname, '..', 'static');
  const files = ['app.js', 'app.css', 'index.html', 'logic.js', 'theme.js'];
  for (const f of files) {
    const t = fs.readFileSync(path.join(root, f), 'utf8').replace(/\/\/.*$/gm, '');
    assert.ok(!/cormorant/i.test(t), `${f} mentions Cormorant`);
    assert.ok(!/orbit/i.test(t.replace(/'orbit'/g, '')), `${f} mentions Orbit`);
  }
  assert.ok(!fs.existsSync(path.join(root, 'themes', 'orbit.json')));
});

test('phone fixes: tiles and Today pills are 4-column grids, short labels, no Expand week in the sheet', () => {
  const app = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
  assert.match(APP_CSS, /#hkpi\.hkpi\{display:grid;grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(APP_CSS, /#v-today \.pick#tpick\{display:grid;grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(app, /'This week'\)/);
  assert.ok(!/Due this week/.test(app));
  const sheet = app.match(/\$\('ftoggles'\)\.innerHTML = ([^\n]*)/)[1];
  assert.ok(!/Expand week/.test(sheet), 'Expand week is hidden in the phone filter sheet');
  assert.match(sheet, /Show weekend/);
  assert.match(app, /class="wktitle wtp"[^`]*\$\{esc\(weekRange\(\)\)\}/, 'phone week title is the short range');
});

test('phone Board pills: padded ends, edge fade classes, scroll-padding', () => {
  assert.match(APP_CSS, /#v-board \.pick::before,#v-board \.pick::after\{content:"";flex:0 0 10px\}/);
  assert.match(APP_CSS, /#v-board \.pick\.fl\{[^}]*mask-image/);
  assert.match(APP_CSS, /#v-board \.pick\.fr\{[^}]*mask-image/);
  assert.match(APP_CSS, /scroll-padding-inline:20px/);
});

// ── Today: Schedule states (fixed clock) ────────────────────────────────────
const H = (h, m) => h + m / 60;
const ev = (title, a, b, extra) => ({ title, start_h: a, end_h: b, all_day: false, ...extra });
const REF = [ev('Standup', H(7, 30), H(7, 45)), ev('Sprint', H(8, 0), H(8, 30)), ev('Causality', H(8, 30), H(12, 0)), ev('Review', H(9, 15), H(10, 15)),
  ev('Georgia Tech', H(12, 30), H(13, 0)), ev('Call', H(13, 0), H(14, 0)), ev('Workshop', H(14, 0), H(16, 0))];
const sched = (events, nowH) => L.scheduleModel(events, nowH);
const flags = (m) => m.items.map((i) => (i.past ? 'p' : '') + (i.current ? 'c' : '') + (i.next ? 'n' : '') + (i.badge ? 'b' : ''));

test('schedule at 12:13: 7:30 to 12:00 past, nothing current, 12:30 is Next in 17 min, line in the gap', () => {
  const m = sched(REF, H(12, 13));
  assert.deepEqual(flags(m), ['p', 'p', 'p', 'p', 'n', '', '']);
  assert.deepEqual(m.items.map((i) => i.title), ['Standup', 'Sprint', 'Causality', 'Review', 'Georgia Tech', 'Call', 'Workshop']);
  assert.equal(m.items[4].startsIn, 17);
  assert.deepEqual(m.line, { kind: 'between', index: 4 });   // after 12:00, before 12:30
});

test('schedule: current is start <= now < end, past is end <= now, edges are exact', () => {
  assert.deepEqual(flags(sched(REF, H(12, 30))).slice(3), ['p', 'c', 'n', '']);   // 12:30 starts: current; the 1:00 call is Next
  const m = sched(REF, H(12, 0));
  assert.equal(m.items[2].past, true);                                              // ends at 12:00: past at 12:00
  assert.equal(m.items[4].next, true);
  assert.equal(sched(REF, H(8, 0)).items[1].current, true);
  assert.equal(sched(REF, H(8, 30)).items[1].past, true);                           // 8:00-8:30 ended, 8:30 event begins
  assert.equal(sched(REF, H(8, 30)).items[2].current, true);
});

test('schedule: overlapping events are all current; the line crosses the first at its proportional height; ends in N min', () => {
  const m = sched(REF, H(9, 30));
  assert.deepEqual(flags(m), ['p', 'p', 'c', 'c', 'n', '', '']);
  assert.equal(m.items[2].endsIn, 150);                      // Causality ends 12:00
  assert.equal(m.items[3].endsIn, 45);
  assert.equal(m.items[4].startsIn, 180);                    // Next still shown while others are current
  assert.equal(m.line.kind, 'across');
  assert.equal(m.line.index, 2);
  assert.ok(Math.abs(m.line.frac - (H(9, 30) - 8.5) / 3.5) < 1e-9);
});

test('schedule: before the first event the first is Next and the line is above it; after the last all are past, no Next, line at the bottom', () => {
  const before = sched(REF, H(6, 0));
  assert.deepEqual(flags(before), ['n', '', '', '', '', '', '']);
  assert.deepEqual(before.line, { kind: 'between', index: 0 });
  const after = sched(REF, H(17, 0));
  assert.deepEqual(flags(after), Array(7).fill('p'));
  assert.ok(!after.items.some((i) => i.next || i.current));
  assert.deepEqual(after.line, { kind: 'between', index: 7 });
});

test('schedule: all-day and 6-hour-plus blocks never get Current or Next, never go past (all-day); they show a badge', () => {
  const ooo = ev('Out of office', 8, 17);                    // 9 hours, timed
  const day = ev('Holiday', 0, 24, { all_day: true });
  const six = ev('Training', 9, 15);                         // exactly 6 hours: long
  const m = sched([REF[4], ooo, day, six], H(12, 13));
  assert.deepEqual(m.items.map((i) => i.title), ['Holiday', 'Out of office', 'Training', 'Georgia Tech']);   // all-day first
  const by = Object.fromEntries(m.items.map((i) => [i.title, i]));
  assert.deepEqual([by.Holiday.current, by.Holiday.past, by.Holiday.next, by.Holiday.badge], [false, false, false, 'All day']);
  assert.deepEqual([by['Out of office'].current, by['Out of office'].badge], [false, 'Ongoing']);
  assert.deepEqual([by.Training.current, by.Training.badge], [false, 'Ongoing']);
  assert.equal(by['Georgia Tech'].next, true);
  assert.equal(sched([ooo], H(18, 0)).items[0].past, true);  // a long timed block does end
  assert.equal(sched([ooo], H(18, 0)).items[0].badge, null);
  assert.equal(sched([ev('Long later', 14, 22)], H(12, 0)).items[0].badge, null);   // not under way yet: no badge, can be Next
  assert.equal(sched([ev('Long later', 14, 22)], H(12, 0)).items[0].next, true);
  assert.equal(sched([ev('Five and a half', 9, 14.5)], H(10, 0)).items[0].current, true);   // under 6 h: normal
});

test('schedule: only all-day events means no Now line; no events is empty', () => {
  assert.equal(sched([ev('Holiday', 0, 24, { all_day: true })], H(12, 0)).line, null);
  assert.deepEqual(sched([], 12), { items: [], line: null });
  assert.deepEqual(sched(undefined, 12), { items: [], line: null });
});

test('schedule: a current event with a long block still gets the line between events, not across the block', () => {
  const m = sched([ev('Out of office', 8, 17), ev('Call', 13, 14)], H(12, 0));
  assert.deepEqual(m.line, { kind: 'between', index: 1 });
});

test('schedule: minutes are never 0 and read as min or h min', () => {
  assert.equal(sched([ev('A', 12, 13)], 11.999).items[0].startsIn, 1);
  assert.equal(L.fmtMins(1), '1 min');
  assert.equal(L.fmtMins(59), '59 min');
  assert.equal(L.fmtMins(60), '1 h');
  assert.equal(L.fmtMins(80), '1 h 20 min');
  assert.equal(L.fmtMins(125), '2 h 5 min');
});

test('schedule styles: Current fill is opaque and AA in all four themes; badges use the AA accent pair; past is 55%', () => {
  const css = APP_CSS;
  assert.match(css, /\.agenda li\.past\{opacity:\.55\}/);
  const fillRule = css.match(/\.agenda li\.current\{background:color-mix\(in srgb,var\(--accent\) (\d+)%,var\(--card\)\)/);
  assert.ok(fillRule, 'current fill uses accent mixed into the opaque card color');
  const pct = Number(fillRule[1]) / 100;
  const mix = (a, b) => { const f = (c) => c.slice(1).match(/\w\w/g).map((h) => parseInt(h, 16)); const A = f(a), B = f(b); return '#' + A.map((x, i) => Math.round(x * pct + B[i] * (1 - pct)).toString(16).padStart(2, '0')).join(''); };
  for (const file of fs.readdirSync(THEME_DIR).filter((n) => n.endsWith('.json'))) {
    const t = JSON.parse(fs.readFileSync(path.join(THEME_DIR, file), 'utf8')).tokens;
    const fill = mix(t.accent, t.card);
    for (const fg of ['ink', 'body']) assert.ok(L.contrast(t[fg], fill) >= L.AA, `${file} ${fg} on the Current fill: ${L.contrast(t[fg], fill).toFixed(2)}`);
    assert.ok(L.contrast(t['accent-ink'], t.accent) >= L.AA, `${file} badge text on accent`);
    assert.ok(L.contrast(t.ink, t.card) >= L.AA, `${file} long-block badge`);
  }
});

// ── Auto-refresh (fake clock and timers) ────────────────────────────────────
function mkAuto(over) {
  const st = { t: 1000000, hidden: false, busy: false, every: 300000, runs: 0, result: true, timers: [] };
  const ar = L.createAutoRefresh({
    intervalMs: () => st.every, busy: () => st.busy, hidden: () => st.hidden, now: () => st.t, pollMs: 5000,
    run: async () => { st.runs++; return typeof st.result === 'function' ? st.result() : st.result; },
    setEvery: (fn, ms) => { st.timers.push({ fn, ms, live: true }); return st.timers.length - 1; },
    clearEvery: (h) => { st.timers[h].live = false; },
    ...over,
  });
  // Advance the clock in poll steps, firing the interval each step, as the browser would.
  st.advance = async (ms) => { for (let d = 0; d < ms; d += 5000) { st.t += 5000; for (const x of st.timers) if (x.live) await x.fn(); await Promise.resolve(); await Promise.resolve(); } };
  return { ar, st };
}

test('auto-refresh: polls every 5 s and refreshes once per interval, not before', async () => {
  const { ar, st } = mkAuto();
  ar.start(); ar.start();                                   // starting twice makes one timer
  assert.equal(st.timers.length, 1);
  assert.equal(st.timers[0].ms, 5000);
  await st.advance(295000);
  assert.equal(st.runs, 0);
  await st.advance(5000);
  assert.equal(st.runs, 1);
  await st.advance(295000);
  assert.equal(st.runs, 1);
  await st.advance(5000);
  assert.equal(st.runs, 2);
});

test('auto-refresh: interval 0 is off; the interval is read each time (a setting change applies)', async () => {
  const { ar, st } = mkAuto();
  st.every = 0; ar.start();
  await st.advance(900000);
  assert.equal(st.runs, 0);
  assert.equal(await ar.check(true), 'off');
  st.every = 60000;
  await st.advance(60000);
  assert.equal(st.runs, 1);
});

for (const [name, set, clear] of [
  ['an undo countdown is running', (st) => { st.busy = true; }, (st) => { st.busy = false; }],
  ['a sheet, menu or dialog is open', (st) => { st.busy = true; }, (st) => { st.busy = false; }],
  ['a drag is in progress', (st) => { st.busy = true; }, (st) => { st.busy = false; }],
  ['Select mode is active', (st) => { st.busy = true; }, (st) => { st.busy = false; }],
]) {
  test(`auto-refresh: skipped while ${name}, runs on the first check after it ends`, async () => {
    const { ar, st } = mkAuto();
    ar.start();
    set(st);
    await st.advance(600000);                               // two intervals blocked
    assert.equal(st.runs, 0);
    assert.equal(await ar.check(false), 'busy');
    clear(st);
    await st.advance(5000);                                 // next poll
    assert.equal(st.runs, 1);
    await st.advance(5000);
    assert.equal(st.runs, 1);                               // one catch-up, not one per missed cycle
  });
}

test('auto-refresh: not run while the tab is hidden; on return refreshes at once when the data is older than the interval', async () => {
  const { ar, st } = mkAuto();
  ar.start();
  st.hidden = true;
  await st.advance(900000);
  assert.equal(st.runs, 0);
  st.hidden = false;
  assert.equal(await ar.onVisible(), 'ok');                 // no waiting for the next poll
  assert.equal(st.runs, 1);
});

test('auto-refresh: returning to a tab whose data is still fresh does nothing', async () => {
  const { ar, st } = mkAuto();
  ar.start();
  await st.advance(100000);
  assert.equal(await ar.onVisible(), 'wait');
  assert.equal(st.runs, 0);
});

test('auto-refresh: returning while something is open waits, then runs when it ends', async () => {
  const { ar, st } = mkAuto();
  ar.start();
  st.hidden = true; await st.advance(400000); st.hidden = false;
  st.busy = true;
  assert.equal(await ar.onVisible(), 'busy');
  await st.advance(15000);
  assert.equal(st.runs, 0);
  st.busy = false;
  await st.advance(5000);
  assert.equal(st.runs, 1);
});

test('auto-refresh: a failed refresh retries one interval later, and the last good time stays', async () => {
  const { ar, st } = mkAuto();
  ar.start();
  const t0 = ar.lastOk();
  st.result = false;
  await st.advance(300000);
  assert.equal(st.runs, 1);
  assert.equal(ar.lastOk(), t0);                            // still the last good load
  await st.advance(295000);
  assert.equal(st.runs, 1);                                 // not hammering: next try after a full interval
  await st.advance(5000);
  assert.equal(st.runs, 2);
  st.result = true;
  await st.advance(300000);
  assert.equal(st.runs, 3);
  assert.ok(ar.lastOk() > t0);
});

test('auto-refresh: a run that throws counts as a failure and the timer keeps going; a run that did not start counts for nothing', async () => {
  const { ar, st } = mkAuto({ run: async () => { throw new Error('boom'); } });
  ar.start();
  await st.advance(300000);
  assert.equal(await ar.check(true), 'failed');
  const b = mkAuto({ run: async () => null });
  b.ar.start();
  await b.st.advance(300000);
  assert.equal(await b.ar.check(true), 'skipped');
  assert.equal(b.ar.lastOk(), 1000000);                     // nothing was loaded
});

test('auto-refresh: a manual load restarts the cycle; one refresh at a time', async () => {
  const { ar, st } = mkAuto();
  ar.start();
  await st.advance(250000);
  ar.note(true);                                            // user pressed Refresh
  await st.advance(250000);
  assert.equal(st.runs, 0);                                 // 250 s since the manual load
  await st.advance(50000);
  assert.equal(st.runs, 1);
  let release; const slow = mkAuto({ run: () => new Promise((r) => { release = r; }) });
  slow.ar.start();
  slow.st.t += 300000;
  const first = slow.ar.check(false);
  assert.equal(await slow.ar.check(true), 'running');
  release(true); assert.equal(await first, 'ok');
});

test('a failed load keeps the good data on screen; a good load replaces it', () => {
  const good = { connected: true, tasks: [1, 2], notebooks: { a: {} }, fetched_at: '2026-12-09T17:00:00Z', refresh_seconds: 300 };
  const down = { connected: false, error: 'Cannot reach Joplin at http://x. Is it running?' };
  const r = L.loadResult(good, down);
  assert.equal(r.data, good);                       // same object: tasks, notebooks and chips stay
  assert.equal(r.error, down.error);
  const fresh = { ...good, tasks: [3], fetched_at: '2026-12-09T17:05:00Z' };
  assert.deepEqual(L.loadResult(good, fresh), { data: fresh, error: null });
  assert.equal(L.loadResult(null, down).data, down);                            // first load failed: nothing to keep
  assert.equal(L.loadResult(down, down).data, down);
  assert.equal(L.loadResult(good, { connected: false }).error, 'Cannot reach Joplin.');
  assert.equal(L.loadResult(good, undefined).data, good);
});

test('connection status: green with fetched time; amber with last good time after a failed refresh; red when never loaded', () => {
  const clock = (iso) => iso.slice(11, 16);
  const good = { connected: true, joplin_host: 'plex:41184', fetched_at: '2026-12-09T17:05:00Z' };
  assert.deepEqual(L.connStatus({ data: good, error: null, fmtClock: clock }), { cls: 'ok', text: 'Connected · plex:41184 · fetched 17:05' });
  assert.deepEqual(L.connStatus({ data: good, error: 'x', fmtClock: clock }), { cls: 'warn', text: 'Refresh failed · last good 17:05' });
  assert.deepEqual(L.connStatus({ data: { connected: false }, error: 'x', fmtClock: clock }), { cls: 'bad', text: 'Not connected' });
  // Still loading is neutral, never red (v2.3.3 item 0: the red dot at 20:56 was the first load in flight).
  assert.deepEqual(L.connStatus({ data: null, error: null, fmtClock: clock }), { cls: 'wait', text: 'Connecting…' });
});

test('auto-refresh wiring: the page uses the server interval, 0 turns it off, and every busy condition is checked', () => {
  const app = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
  const blk = app.match(/const AR = L\.createAutoRefresh\(\{[\s\S]*?\}\);/)[0];
  assert.match(blk, /refresh_seconds/);
  for (const c of ['S.loading', 'Q.size()', "$('toast')", 'S.dragging', 'S.selecting', 'anySheetOpen()']) assert.ok(blk.includes(c), c);
  assert.match(blk, /document\.hidden/);
  assert.match(blk, /load\(true\)/);
  assert.match(app, /AR\.onVisible\(\)/);
  assert.match(app, /AR\.start\(\)/);
  assert.match(app, /anySheetOpen = [^\n]*sheetwrap:not\(\[hidden\]\)[^\n]*menu[^\n]*\$\('set'\)/);
});

// ── Server sync status and Sync now ──────────────────────────────────────────
const SYNC_ST = { available: true, pending: false, finished_at: '2026-12-09T18:38:01-05:00', started_at: '2026-12-09T18:37:58-05:00', reason: 'change', ok: true, fetched: 2, updated: 1, error: null };
const syncClock = (s) => s.slice(11, 19);   // HH:MM:SS
const AT = (s) => Date.parse(s);

// ── Header status tiles: color rules, labels, popover ────────────────────────
const HM = (s) => s.slice(11, 16), HMS = (s) => s.slice(11, 19);
const NOW_OK = AT('2026-12-09T18:38:13-05:00');
const JOPLIN_OK = { connected: true, joplin_host: 'joplin', fetched_at: '2026-12-09T18:38:00-05:00' };
const TS_LAST = { finished_at: '2026-12-09T18:37:00-05:00', ok: true, reason: 'timer', notes_written: 3, error: null };
const stModel = (o) => L.statusModel({ data: JOPLIN_OK, error: null, sync: { ...SYNC_ST, tasksync: TS_LAST }, nowMs: NOW_OK, fmtClock: HM, fmtClockSec: HMS, ...o });

test('syncState: none without a status file, wait before the first answer', () => {
  assert.equal(L.syncState({ available: false }, 0), null);
  assert.equal(L.syncState({ available: true, finished_at: 'junk' }, 0), null);
  assert.equal(L.syncState(null, 0), 'wait');
});

test('tile colors, Joplin: ok, retrying is stale (warn), unreachable is failed, loading is grey and never red', () => {
  assert.equal(stModel().tiles.joplin.state, 'ok');
  assert.equal(stModel({ error: 'timeout' }).tiles.joplin.state, 'warn');                        // data kept, refresh failed
  assert.equal(stModel({ data: { connected: false }, error: 'Cannot reach Joplin.' }).tiles.joplin.state, 'bad');
  assert.equal(stModel({ data: { connected: false } }).tiles.joplin.state, 'bad');
  const first = stModel({ data: null, error: null, sync: null });
  assert.equal(first.tiles.joplin.state, 'wait');
  assert.equal(first.tiles.sync.state, 'wait');
  assert.equal(first.tiles.joplin.label, 'Checking…');
  assert.equal(first.tiles.sync.label, 'Checking…');
});

test('tile colors, Sync: ok until 10 minutes, warn after, bad when the last sync errored, hidden when not set up', () => {
  const at = AT(SYNC_ST.finished_at);
  assert.equal(stModel({ nowMs: at + L.SYNC_STALE_MS }).tiles.sync.state, 'ok');
  assert.equal(stModel({ nowMs: at + L.SYNC_STALE_MS + 1000 }).tiles.sync.state, 'warn');
  assert.equal(stModel({ sync: { ...SYNC_ST, ok: false, error: 'Could not connect' } }).tiles.sync.state, 'bad');
  assert.equal(stModel({ sync: { available: false } }).tiles.sync, null);
  assert.equal(stModel({ syncing: true }).tiles.sync.state, 'wait');
  assert.equal(stModel({ syncing: true }).tiles.sync.label, 'Syncing…');
});

test('every state has a glyph and words besides its color', () => {
  assert.deepEqual(L.ST_GLYPH, { ok: '✓', warn: '!', bad: '✕', wait: '…' });
  const m = stModel({ sync: { ...SYNC_ST, ok: false, error: 'x' } });
  assert.equal(m.tiles.joplin.glyph, '✓');
  assert.equal(m.tiles.sync.glyph, '✕');
  assert.equal(m.tiles.sync.label, 'Sync 18:38');
  assert.equal(m.tiles.joplin.label, 'Joplin');
  assert.ok(m.line.every((p) => p.text.length));
});

test('desktop line: the detailed line, same labels and glyphs', () => {
  const m = stModel();
  assert.equal(m.line.map((p) => p.text).join(' · '), 'Joplin ✓ · fetched 18:38 · Server synced 18:38:01 · 12 s ago · Lists 18:37');
  const bad = stModel({ sync: { ...SYNC_ST, ok: false, tasksync: { ...TS_LAST, ok: false } } });
  assert.equal(bad.line.map((p) => p.text).join(' · '), 'Joplin ✓ · fetched 18:38 · Server sync failed 18:38:01 ✕ · 12 s ago · Lists 18:37 ✕');
  assert.deepEqual(bad.line.map((p) => p.state), ['ok', 'ok', 'bad', 'bad', 'bad']);
  const retry = stModel({ error: 'timeout' });
  assert.match(retry.line.map((p) => p.text).join(' · '), /^Joplin ! · refresh failed, last good 18:38/);
  assert.equal(stModel({ sync: { ...SYNC_ST } }).line.some((p) => /Lists/.test(p.text)), false);   // no Task Sync report: no Lists part
});

test('popover: Joplin host and last fetch, server sync time and reason, Lists time and notes, error text', () => {
  const m = stModel();
  assert.deepEqual(m.popover.map((p) => p.title), ['Joplin', 'Server sync', 'Lists']);
  assert.deepEqual(m.popover[0].lines, ['Host joplin', 'Last fetch 18:38:00', 'Connected']);
  assert.deepEqual(m.popover[1].lines, ['Server synced 18:38:01', 'Reason: a change in Joplin', '12 s ago', '2 fetched, 1 updated']);
  assert.deepEqual(m.popover[2].lines, ['Lists updated 18:37:00 (Task Sync)', '3 notes written']);
  const e = stModel({ error: 'HTTP 500', sync: { ...SYNC_ST, ok: false, error: 'Could not connect', tasksync: { ...TS_LAST, ok: false, notes_written: 1, error: 'boom' } } });
  assert.ok(e.popover[0].lines.includes('Error: HTTP 500'));
  assert.ok(e.popover[1].lines.includes('Error: Could not connect'));
  assert.equal(e.popover[1].lines[0], 'Server sync failed 18:38:01');
  assert.deepEqual(e.popover[2].lines, ['Lists update failed 18:37:00 (Task Sync)', '1 note written', 'Error: boom']);
  assert.ok(stModel({ nowMs: AT(SYNC_ST.finished_at) + L.SYNC_STALE_MS + 1000 }).popover[1].lines.includes('No sync for over 10 minutes'));
});

test('status tile tints: AA contrast text on tint in every shipped theme, tokens present', () => {
  const dir = path.join(__dirname, '..', 'static', 'themes');
  for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.json'))) {
    const t = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8')).tokens;
    for (const k of ['ok', 'warn', 'bad']) {
      const r = L.contrast(t[`st-${k}-ink`], t[`st-${k}-bg`]);
      assert.ok(r >= L.AA, `${f} st-${k}: ${r}`);
    }
    // the grey (loading) tile is the header button with header ink
    assert.ok(L.contrast(t['header-ink'], t['header-btn']) >= L.AA, `${f} grey tile`);
    assert.deepEqual(L.failingPairs(t), [], f);
  }
});

test('syncAdvanced: only a later finish time counts', () => {
  assert.equal(L.syncAdvanced('2026-12-09T18:30:00-05:00', SYNC_ST), true);
  assert.equal(L.syncAdvanced(SYNC_ST.finished_at, SYNC_ST), false);
  assert.equal(L.syncAdvanced('2026-12-09T23:39:00Z', SYNC_ST), false);   // same instant rule across offsets
  assert.equal(L.syncAdvanced(null, SYNC_ST), false);
  assert.equal(L.syncAdvanced('2026-12-09T18:30:00-05:00', { available: false }), false);
});

test('syncNowStep: done only when a sync started after the request and the trigger is gone', () => {
  const o = { requestedAt: '2026-12-09T18:37:58-05:00', startMs: 1000, nowMs: 5000 };
  assert.equal(L.syncNowStep({ ...o, status: SYNC_ST }), 'done');
  assert.equal(L.syncNowStep({ ...o, status: { ...SYNC_ST, pending: true } }), 'waiting');
  assert.equal(L.syncNowStep({ ...o, requestedAt: '2026-12-09T18:38:00-05:00', status: SYNC_ST }), 'waiting');  // older sync
  assert.equal(L.syncNowStep({ ...o, status: { available: false } }), 'waiting');
  assert.equal(L.syncNowStep({ ...o, nowMs: 1000 + L.SYNC_NOW_TIMEOUT_MS, status: { ...SYNC_ST, pending: true } }), 'timeout');
});

test('syncNowMessage: syncing, done, failed and timeout copy', () => {
  assert.equal(L.syncNowMessage('waiting'), 'Syncing…');
  assert.equal(L.syncNowMessage('done', SYNC_ST), 'Server synced');
  assert.equal(L.syncNowMessage('done', { ...SYNC_ST, ok: false, error: 'boom' }), 'Server sync failed: boom');
  assert.match(L.syncNowMessage('timeout'), /timed out after 60 s/);
});

test('autoRefreshMs: new syncs replace the timer; 0 still turns it off', () => {
  assert.equal(L.autoRefreshMs(undefined, false), 300000);
  assert.equal(L.autoRefreshMs(120, false), 120000);
  assert.equal(L.autoRefreshMs(300, true), 24 * 3600 * 1000);
  assert.equal(L.autoRefreshMs(0, true), 0);
  assert.equal(L.autoRefreshMs(0, false), 0);
});

test('syncAge: seconds under a minute, then minutes, hours, days; never negative', () => {
  assert.equal(L.syncAge(0), '0 s ago');
  assert.equal(L.syncAge(12400), '12 s ago');
  assert.equal(L.syncAge(59999), '59 s ago');
  assert.equal(L.syncAge(60000), '1 min ago');
  assert.equal(L.syncAge(3 * 60000 + 59000), '3 min ago');
  assert.equal(L.syncAge(59 * 60000), '59 min ago');
  assert.equal(L.syncAge(60 * 60000), '1 h ago');
  assert.equal(L.syncAge(26 * 3600000), '1 d ago');
  assert.equal(L.syncAge(-5000), '0 s ago');   // server clock slightly ahead
});

test('desktop line: relative age switches to minutes past 60 s', () => {
  const at = AT(SYNC_ST.finished_at);
  assert.ok(stModel({ nowMs: at + 3 * 60000 + 5000 }).line.some((p) => p.text === '3 min ago'));
});


// ── v2.3.3 phone round ──────────────────────────────────────────────────────
test('access: only an answer that states can_write changes it; a Joplin error never turns it read-only', () => {
  assert.equal(L.accessFrom(null, undefined), null);
  assert.equal(L.accessFrom(true, { connected: false, error: 'Joplin API timed out.' }), true);   // old server shape
  assert.equal(L.accessFrom(true, { connected: false, error: 'x', can_write: true }), true);
  assert.equal(L.accessFrom(true, { connected: true, can_write: false }), false);               // server says so
  assert.equal(L.accessFrom(false, { can_write: true }), true);
  assert.equal(L.accessFrom(true, null), true);                                                    // network error
});

test('settings rows: unknown reads Checking…, never Not connected / Read-only / not set', () => {
  const clock = (iso) => iso.slice(11, 16);
  const loading = L.settingsRows({ data: null, error: null, access: null, session: null, fmtClock: clock });
  assert.deepEqual([loading.joplin.value, loading.access.value, loading.calendar.value], ['Checking…', 'Checking…', 'Checking…']);
  const sess = { can_write: true, auth_required: true, joplin_host: 'joplin:80', calendar_configured: true, calendar_source: 'Google Calendar (iCal)' };
  const early = L.settingsRows({ data: null, error: null, access: true, session: sess, fmtClock: clock });
  assert.deepEqual([early.joplin.value, early.access.value, early.calendar.value], ['Checking…', 'Logged in', 'Set']);
  assert.equal(early.calendar.note, 'Google Calendar (iCal)');
  const good = { connected: true, joplin_host: 'joplin:80', fetched_at: '2026-12-09T20:55:00Z', calendar: { today: [1, 2, 3, 4, 5, 6, 7] } };
  const ok = L.settingsRows({ data: good, error: null, access: true, session: sess, fmtClock: clock });
  assert.deepEqual([ok.joplin.value, ok.calendar.value, ok.calendar.note], ['Connected', 'OK', 'Google Calendar (iCal) · 7 meetings today']);
  const blip = L.settingsRows({ data: good, error: 'Joplin API timed out.', access: true, session: sess, fmtClock: clock });
  assert.deepEqual([blip.joplin.value, blip.access.value, blip.calendar.value], ['Refresh failed', 'Logged in', 'OK']);
  const none = L.settingsRows({ data: good, error: null, access: true, session: { ...sess, calendar_configured: false }, fmtClock: clock });
  assert.equal(none.calendar.value, 'Not set');
  const calErr = L.settingsRows({ data: { ...good, calendar: { error: 'Calendar feed failed: timeout' } }, error: null, access: true, session: sess, fmtClock: clock });
  assert.deepEqual([calErr.calendar.value, calErr.calendar.note], ['Error', 'Calendar feed failed: timeout']);
  const down = L.settingsRows({ data: { connected: false, can_write: true, calendar_configured: true, calendar_source: 'x' }, error: 'Cannot reach Joplin', access: true, session: null, fmtClock: clock });
  assert.deepEqual([down.joplin.value, down.access.value, down.calendar.value], ['Not connected', 'Logged in', 'Set']);
  assert.equal(L.settingsRows({ data: null, error: null, access: false, session: sess, fmtClock: clock }).access.value, 'Read-only');
});

test('settings rows: a Cloudflare Access login names the account and offers Sign out', () => {
  const clock = (iso) => iso;
  const base = { auth_required: true, joplin_host: 'joplin:80', calendar_configured: true };
  const sso = (allowed) => ({ ...base, access: { email: 'jason@medtechcto.com', allowed, logout: '/cdn-cgi/access/logout' } });
  const row = (access, session) => L.settingsRows({ data: null, error: null, access, session, fmtClock: clock }).access;
  assert.deepEqual(row(true, sso(true)), { value: 'Logged in', note: 'Signed in as jason@medtechcto.com (Google via Cloudflare Access)', signout: '/cdn-cgi/access/logout' });
  const ro = row(false, sso(false));
  assert.equal(ro.value, 'Read-only');
  assert.equal(ro.note, 'Signed in as jason@medtechcto.com (Google via Cloudflare Access). This account cannot edit.');
  assert.equal(ro.signout, '/cdn-cgi/access/logout');
  // Key cookie on a device whose Access account is not allowed: the key login decides, no Access note.
  assert.deepEqual([row(true, sso(false)).value, row(true, sso(false)).signout], ['Logged in', undefined]);
  // Key login, no Access (LAN, dash.glithero.icu): exactly as before, no Sign out.
  assert.deepEqual(row(true, { ...base, access: null }), { value: 'Logged in', note: 'Log in once per device with your key link' });
  assert.deepEqual(row(false, { ...base, access: null }), { value: 'Read-only', note: 'Open your key link on this device to edit' });
  assert.equal(row(null, sso(true)).value, 'Checking…');
});

test('tap guard: the opening touch and anything that started before +300 ms never reaches the popup', () => {
  const t0 = 1000;
  assert.equal(L.tapAllowed({ openedAt: t0, downAt: t0 - 5 }), false);        // the touch that opened it
  assert.equal(L.tapAllowed({ openedAt: t0, downAt: t0 + 120 }), false);      // a finger bounce
  assert.equal(L.tapAllowed({ openedAt: t0, downAt: null }), false);          // click with no touch seen
  assert.equal(L.tapAllowed({ openedAt: t0, downAt: t0 + L.TAP_GUARD_MS }), true);
  assert.equal(L.tapAllowed({ openedAt: t0, downAt: t0 + 10, keyboard: true }), true);
  assert.equal(L.tapAllowed({ openedAt: null, downAt: null }), true);         // not a guarded popup
});

test('menu placement: never over the button that opened it, below when it fits, else above, else scrolls', () => {
  const vp = { w: 412, h: 780, top: 8, bottom: 72 };
  const m = { width: 190, height: 234 };
  const overlaps = (a, p, h) => p.top < a.bottom + L.MENU_GAP && p.top + h > a.top - L.MENU_GAP;
  for (let y = 60; y < 700; y += 7) {
    const a = { left: 300, top: y, bottom: y + 44, right: 344 };
    const p = L.menuPlace(a, m, vp);
    const h = p.maxHeight == null ? m.height : p.maxHeight;
    assert.ok(!overlaps(a, p, h), `button at ${y}: menu ${p.top}..${p.top + h}`);
    assert.ok(p.top >= vp.top && p.top + h <= vp.h - vp.bottom, `inside the band at ${y}`);
    assert.ok(p.left >= 8 && p.left + m.width <= vp.w - 8);
  }
  assert.equal(L.menuPlace({ left: 10, top: 100, bottom: 144 }, m, vp).top, 156);           // below
  assert.equal(L.menuPlace({ left: 10, top: 600, bottom: 644 }, m, vp).top, 600 - 12 - 234); // above
  const tight = L.menuPlace({ left: 10, top: 300, bottom: 344 }, { width: 190, height: 600 }, vp);
  assert.ok(tight.maxHeight > 0 && tight.maxHeight < 600);
});

test('quick dates: Tomorrow, Mon, Next week, No date', () => {
  const q = L.quickDates(L.parse('2026-12-09'));   // a Wednesday
  assert.deepEqual(q.map((x) => [x.label, x.iso]), [['Tomorrow', '2026-12-10'], ['Mon', '2026-12-14'], ['Next week', '2026-12-16'], ['No date', null]]);
  assert.equal(L.quickDates(L.parse('2026-12-14'))[1].iso, '2026-12-21');   // on a Monday: the next one
});

test('queue: undo after the write went out returns the item as committed, once', async () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 'orig' }]);
  h.fire();
  await h.q.idle();
  assert.deepEqual(h.sent, ['a:1']);
  assert.ok(h.q.canUndo());
  const back = h.q.undoLast();
  assert.equal(back.length, 1);
  assert.equal(back[0].committed, true);
  assert.equal(back[0].prev, 'orig');
  assert.deepEqual(h.q.undoLast(), []);
  assert.equal(h.q.canUndo(), false);
});

test('queue: beacon-flushed items stay undoable; a new change or expireUndo ends it', () => {
  const h = harness();
  h.q.push([{ id: 'a', value: 1, prev: 0 }]);
  h.q.flushNow(() => {});
  assert.ok(h.q.canUndo());
  h.q.expireUndo();
  assert.equal(h.q.canUndo(), false);
  h.q.push([{ id: 'b', value: 1, prev: 0 }]);
  h.fire();
  h.q.push([{ id: 'c', value: 1, prev: 0 }]);
  assert.deepEqual(h.q.undoLast().map((x) => x.id), ['c']);   // b is not undone by the undo for c
});

test('queue: a revert waits for the write still in flight', async () => {
  const order = [];
  let release;
  const q = L.createQueue({
    setTimer: (fn) => fn, clearTimer: () => {},
    send: (it) => new Promise((r) => { order.push('send ' + it.id); release = () => r({ ok: true }); }),
    onResult: () => order.push('sent'),
    revert: async (it) => { order.push('revert ' + it.id); return { ok: true }; },
    onRevert: (it, res) => order.push('reverted ' + res.ok),
  });
  q.push([{ id: 'a', prev: 0 }]);
  q.items()[0].timer();
  const [it] = q.undoLast();
  q.revert(it);
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(order, ['send a']);
  release();
  await q.idle();
  assert.deepEqual(order, ['send a', 'sent', 'revert a', 'reverted true']);
});

test('notebookRows: live roots A-Z, each followed by its live sub-notebooks in path order, indented by depth', () => {
  const nbs = { w: { label: 'Work', color: '#111111', enabled: true }, p: { label: 'Personal', enabled: false } };
  const subs = {
    h: { root: 'p', label: 'Health', path: 'Personal / Health', enabled: false },
    d: { root: 'p', label: 'Dentist', path: 'Personal / Health / Dentist', enabled: false },
    a: { root: 'p', label: 'Admin', path: 'Personal / Admin' },
    hb: { root: 'p', label: 'Health B', path: 'Personal / Health B', enabled: true },
    x: { root: 'gone', label: 'Orphan', path: 'Gone / Orphan', enabled: true },
    j: 'junk',
  };
  const live = { roots: ['w', 'p'], subs: ['h', 'd', 'a', 'hb', 'x', 'j'] };
  const rows = L.notebookRows(nbs, subs, live);
  assert.deepEqual(rows.map((r) => [r.id, r.kind, r.depth, r.enabled]), [
    ['p', 'root', 0, false],
    ['a', 'sub', 1, true],
    ['h', 'sub', 1, false],
    ['d', 'sub', 2, false],
    ['hb', 'sub', 1, true],
    ['w', 'root', 0, true],
  ]);
  assert.equal(rows[5].color, '#111111');
  assert.equal(rows[3].path, 'Personal / Health / Dentist');
  assert.equal(rows[3].root, 'p');
  assert.deepEqual([rows[0].subCount, rows[0].subOff], [4, 2]);
  assert.deepEqual([rows[5].subCount, rows[5].subOff], [0, 0]);
});

test('notebookRows: PapEasy, demoted under 99 Past Engagements, shows only there, even with a stale root entry', () => {
  const nbs = {
    past: { label: '99 Past Engagements', color: '#222222' },
    pap: { label: 'PapEasy', color: '#333333', enabled: false }, // stale root entry, not a live root
  };
  const subs = { pap: { root: 'past', label: 'PapEasy', path: '99 Past Engagements / PapEasy', enabled: true } };
  const rows = L.notebookRows(nbs, subs, { roots: ['past'], subs: ['pap'] });
  assert.deepEqual(rows.map((r) => [r.id, r.kind]), [['past', 'root'], ['pap', 'sub']]);
});

test('notebookRows: deleted notebooks stay hidden, no live list means no rows', () => {
  const nbs = { r: { label: 'R' }, gone: { label: 'Gone' } };
  const subs = { s: { root: 'r', path: 'R / S' }, old: { root: 'r', path: 'R / Old' } };
  assert.deepEqual(L.notebookRows(nbs, subs, { roots: ['r'], subs: ['s'] }).map((r) => r.id), ['r', 's']);
  assert.deepEqual(L.notebookRows(nbs, undefined, { roots: ['r'], subs: [] }).map((r) => r.id), ['r']);
  assert.deepEqual(L.notebookRows(nbs, subs, null), []);
  assert.deepEqual(L.notebookRows(nbs, subs, undefined), []);
  assert.deepEqual(L.notebookRows(undefined, undefined, { roots: ['r'] }), []); // live root with no entry yet
});

test('subSummary: count and how many are off', () => {
  assert.equal(L.subSummary(12, 7), '12 sub-notebooks, 7 off');
  assert.equal(L.subSummary(1, 0), '1 sub-notebook, 0 off');
  assert.equal(L.subSummary(2, 2), '2 sub-notebooks, 2 off');
});

test('nbOpenState / setNbOpen: closed by default, junk reads as closed', () => {
  assert.deepEqual(L.nbOpenState(undefined), {});
  assert.deepEqual(L.nbOpenState('x'), {});
  assert.deepEqual(L.nbOpenState(['a']), {});
  assert.deepEqual(L.nbOpenState({ a: true, b: false, c: 'yes' }), { a: true });
  let st = L.setNbOpen(undefined, 'a', true);
  assert.deepEqual(st, { a: true });
  st = L.setNbOpen(st, 'b', true);
  st = L.setNbOpen(st, 'a', false);
  assert.deepEqual(st, { b: true });
});

test('mergeCalendarLists: shown rows set or clear their entry, hidden notebooks keep theirs', () => {
  const saved = { a: ['old'], pap: ['papeasy'], gone: ['x'] };
  const out = L.mergeCalendarLists(saved, ['a', 'b', 'c'], { a: [], b: ['new'] });
  assert.deepEqual(out, { pap: ['papeasy'], gone: ['x'], b: ['new'] });
  assert.deepEqual(saved, { a: ['old'], pap: ['papeasy'], gone: ['x'] }); // not mutated
  assert.deepEqual(L.mergeCalendarLists(undefined, [], {}), {});
});

// ── v2.3.8: Tasks > Notebook subgroups and sub-notebook chips ────────────────
const TEACH = (id, title, path, extra) => ({
  id, title, done: false, due: null, owners: ['Jason'], notebook_id: 'teach', notebook_name: 'Teaching', notebook_color: '#111111',
  notebook_path_ids: path.map((p) => p[0]), notebook_path_titles: path.map((p) => p[1]), ...extra,
});
const T_ROOT = ['teach', 'Teaching'], T_MSM = ['msm', 'MSM - MSBT'], T_MSBT = ['msbt', 'MSBT'], T_UGA = ['uga', 'UGA'];
const teachTasks = () => [
  TEACH('r1', 'root one', [T_ROOT]),
  TEACH('m1', 'msm one', [T_ROOT, T_MSM], { owners: ['Katie'] }),
  TEACH('b1', 'msbt one', [T_ROOT, T_MSM, T_MSBT], { due: '2026-12-01' }),
  TEACH('b2', 'msbt two', [T_ROOT, T_MSM, T_MSBT]),
  TEACH('u1', 'uga one', [T_ROOT, T_UGA]),
  TEACH('u2', 'uga done', [T_ROOT, T_UGA], { done: true }),
  { id: 'w1', title: 'work one', done: false, due: null, owners: ['Jason'], notebook_id: 'work', notebook_name: 'Work', notebook_path_ids: ['work'], notebook_path_titles: ['Work'] },
];
const TDAY = new Date(2026, 11, 10);

test('tasksModel notebook: root section with total, then subgroups: root first, then paths below the root', () => {
  const m = L.tasksModel(teachTasks(), TDAY, { group: 'notebook' });
  assert.deepEqual(m.sections.map((s) => [s.key, s.name, s.count]), [['teach', 'Teaching', 5], ['work', 'Work', 1]]);
  const teach = m.sections[0];
  assert.deepEqual(teach.subs.map((g) => [g.key, g.name, g.count]), [
    ['teach', 'Teaching', 1],
    ['msm', 'MSM - MSBT', 1],
    ['msbt', 'MSM - MSBT / MSBT', 2],
    ['uga', 'UGA', 1],
  ]);
  assert.equal(teach.subs[2].overdue, 1);
  assert.deepEqual(teach.subs[2].tasks.map((t) => t.id), ['b1', 'b2']); // oldest due first
  assert.equal(teach.subs.reduce((a, g) => a + g.count, 0), teach.count);
});

test('tasksModel notebook: a root with one subgroup, and old tasks without path fields', () => {
  const m = L.tasksModel(teachTasks(), TDAY, { group: 'notebook' });
  assert.deepEqual(m.sections[1].subs.map((g) => [g.key, g.name, g.direct]), [['work', 'Work', true]]);
  const old = [{ id: 'x', title: 'x', done: false, owners: [], notebook_id: 'r', notebook_name: 'R' }];
  assert.deepEqual(L.tasksModel(old, TDAY, { group: 'notebook' }).sections[0].subs.map((g) => [g.key, g.name]), [['r', 'R']]);
  // Due and Person groupings get no subs.
  assert.equal(L.tasksModel(teachTasks(), TDAY, { group: 'due' }).sections[0].subs, undefined);
});

test('tasksModel notebook: subgroups follow the owner, search and sub-notebook filters', () => {
  const katie = L.tasksModel(teachTasks(), TDAY, { group: 'notebook', owner: 'Katie' });
  assert.deepEqual(katie.sections.map((s) => [s.key, s.count, s.subs.length]), [['teach', 1, 1]]);
  const sub = L.tasksModel(teachTasks(), TDAY, { group: 'notebook', nb: 'teach', sub: 'msm' });
  assert.equal(sub.total, 3);
  assert.deepEqual(sub.sections[0].subs.map((g) => g.key), ['msm', 'msbt']);
});

test('filterTasks: sub matches the whole subtree, together with root and owner', () => {
  const ids = (f) => L.filterTasks(teachTasks(), f).map((t) => t.id).sort();
  assert.deepEqual(ids({ nb: 'teach', sub: 'msm' }), ['b1', 'b2', 'm1']);
  assert.deepEqual(ids({ nb: 'teach', sub: 'msbt' }), ['b1', 'b2']);
  assert.deepEqual(ids({ nb: 'teach', sub: 'msm', owner: 'Katie' }), ['m1']);
  assert.deepEqual(ids({ nb: 'teach', sub: 'uga', hideDone: true }), ['u1']);
  assert.deepEqual(ids({ nb: 'teach' }).length, 6);
});

test('subChips: every level below the root with open tasks for the owner, in path order, with counts', () => {
  assert.deepEqual(L.subChips(teachTasks(), 'teach', null, null), [
    { id: 'msm', label: 'MSM - MSBT', count: 3 },
    { id: 'msbt', label: 'MSM - MSBT / MSBT', count: 2 },
    { id: 'uga', label: 'UGA', count: 1 }, // the done UGA task is not counted
  ]);
  assert.deepEqual(L.subChips(teachTasks(), 'teach', 'Katie', null), [{ id: 'msm', label: 'MSM - MSBT', count: 1 }]);
  // The selected chip stays, at 0, when the owner filter empties it; unknown selections do not appear.
  assert.deepEqual(L.subChips(teachTasks(), 'teach', 'Katie', 'uga').map((c) => [c.id, c.count]), [['msm', 1], ['uga', 0]]);
  assert.deepEqual(L.subChips(teachTasks(), 'teach', 'Katie', 'nope').map((c) => c.id), ['msm']);
  assert.deepEqual(L.subChips(teachTasks(), 'work', null, null), []);
  assert.deepEqual(L.subChips(teachTasks(), null, null, null), []);
});

test('closedList / toggleClosed / subSectionId: saved fold state survives bad storage', () => {
  assert.deepEqual(L.closedList(undefined), []);
  assert.deepEqual(L.closedList('notebook:teach'), []); // a string must not match by substring
  assert.deepEqual(L.closedList({ a: 1 }), []);
  assert.deepEqual(L.closedList(['due:today', 7, null, 'notebook:teach']), ['due:today', 'notebook:teach']);
  assert.equal(L.subSectionId('teach', 'msbt'), 'notebook:teach/msbt');
  let c = L.toggleClosed('junk', L.subSectionId('teach', 'msbt'));
  assert.deepEqual(c, ['notebook:teach/msbt']);
  c = L.toggleClosed(c, 'notebook:teach');
  c = L.toggleClosed(c, 'notebook:teach/msbt');
  assert.deepEqual(c, ['notebook:teach']);
});

// ── Joplin: 00 notes (Kanban): same routing fixture as joplin_common/test_views.py ──
const ROUTING = require('../joplin_common/fixtures/routing.json');

test('kanbanRouting follows the shared fixture', () => {
  for (const c of ROUTING.cases) {
    const r = L.kanbanRouting(ROUTING.notebooks, c.views);
    for (const [id, want] of Object.entries(c.expect)) {
      assert.deepEqual(r[id], { home: want.home, also: want.also }, `${c.name}: ${id}`);
    }
  }
});

test('kanbanRouteText says home, roll-ups or no notes', () => {
  const t = (id) => ({ fm: 'fractional MedTech', ae: 'Active Engagements', md: 'medara' }[id]);
  assert.equal(L.kanbanRouteText({ home: null, also: [] }, t), 'no 00 notes');
  assert.equal(L.kanbanRouteText({ home: 'md', also: [] }, t), 'home: medara');
  assert.equal(L.kanbanRouteText({ home: 'md', also: ['ae', 'fm'] }, t),
    'home: medara · also in: Active Engagements, fractional MedTech');
});

test('kanbanRemovals lists the views a save turns off', () => {
  const on = { task_list: true, kanban: true, weekly: false, include_subnotebooks: true };
  assert.deepEqual(L.kanbanRemovals({ a: on, b: on }, { a: { ...on, kanban: false } }),
    [{ id: 'a', views: ['Kanban'] }, { id: 'b', views: ['Task List', 'Kanban'] }]);
  assert.deepEqual(L.kanbanRemovals({ a: on }, { a: { ...on, include_subnotebooks: false, weekly: true } }), []);
});

// ── v2.4.2: Settings > Calendar sheet ────────────────────────────────────────
test('calendar sheet: off, env link, saved link, error; the link itself is never an input', () => {
  const when = (iso) => 'W' + iso.slice(11, 16);
  const off = L.calendarSheetModel({ set: false, source: null, env_fallback: false }, when);
  assert.deepEqual(off.rows, [['Status', 'Off'], ['Link', 'Not set']]);
  assert.equal(off.canRemove, false);
  const env = L.calendarSheetModel({ set: true, source: 'env', env_fallback: true, name: 'Jason Work', last_ok_at: '2026-12-11T09:30:00-05:00', events: 12, window_days: 14, error: null }, when);
  assert.deepEqual(env.rows, [['Status', 'Connected'], ['Calendar', 'Jason Work'], ['Link', 'Set in the server env file'], ['Last fetch', 'W09:30'], ['Events', '12 in the next 14 days']]);
  assert.equal(env.canRemove, false);
  assert.match(env.note, /server env file \(GCAL_ICAL_URL\)\. A link saved here replaces it/);
  const file = L.calendarSheetModel({ set: true, source: 'file', env_fallback: true, name: null, last_ok_at: null, events: null, error: null }, when);
  assert.deepEqual(file.rows.map((r) => r[1]), ['Not fetched yet', '(no name in the feed)', 'Set here', 'Never', 'Unknown']);
  assert.equal(file.canRemove, true);
  assert.equal(file.note, 'Remove link goes back to the link in the server env file.');
  const alone = L.calendarSheetModel({ set: true, source: 'file', env_fallback: false, last_ok_at: '2026-12-11T09:30:00Z', events: 1, error: 'Could not connect (ConnectionError).' }, when);
  assert.equal(alone.rows[0][1], 'Not connected');
  assert.deepEqual(alone.rows.at(-1), ['Last error', 'Could not connect (ConnectionError).']);
  assert.equal(alone.note, 'Remove link turns the calendar off.');
});

test('settings row: no calendar points at the Calendar sheet, not the env file', () => {
  const r = L.settingsRows({ data: null, error: null, access: true, session: { calendar_configured: false }, fmtClock: (x) => x });
  assert.deepEqual([r.calendar.value, r.calendar.note], ['Not set', 'No calendar link. Add one with Edit.']);
});

// ── v2.4.2: Joplin: 00 notes (Kanban) next pass ─────────────────────────────
test('kanban next pass: normal, missing, stale, failed run', () => {
  const clock = (iso) => iso.slice(11, 16);
  const now = Date.parse('2026-12-11T15:00:00Z');
  const st = { available: true, ok: true, finished_at: '2026-12-11T14:52:00Z', next_run_at: '2026-12-11T15:07:00Z' };
  assert.deepEqual(L.kanbanPassLines(st, now, clock), {
    last: 'Task Sync last ran 14:52.', fresh: true,
    next: 'Changes apply at the next pass, about 15:07.', saved: 'Saved. Applies at about 15:07.' });
  for (const missing of [null, undefined, { available: false }, { ...st, next_run_at: null }]) {
    const p = L.kanbanPassLines(missing, now, clock);
    assert.equal(p.fresh, false);
    assert.equal(p.next, "Task Sync hasn't reported recently.");
    assert.equal(p.saved, "Saved. Task Sync hasn't reported recently.");
  }
  assert.equal(L.kanbanPassLines(null, now, clock).last, null);   // nothing else to say when there is no status
  // Stale: next_run_at more than 5 minutes in the past. Exactly 5 minutes still counts as reporting.
  assert.equal(L.kanbanPassLines({ ...st, next_run_at: '2026-12-11T14:55:00Z' }, now, clock).fresh, true);
  const stale = L.kanbanPassLines({ ...st, next_run_at: '2026-12-11T14:54:59Z' }, now, clock);
  assert.deepEqual([stale.fresh, stale.last, stale.next], [false, 'Task Sync last ran 14:52.', "Task Sync hasn't reported recently."]);
  assert.equal(L.KV_STALE_MS, 5 * 60 * 1000);
  const failed = L.kanbanPassLines({ ...st, ok: false, error: 'Joplin API timed out' }, now, clock);
  assert.equal(failed.last, 'Task Sync last ran 14:52 (failed: Joplin API timed out).');
  assert.equal(failed.fresh, true);
});

test('task lists line: updated, failed, nothing yet', () => {
  const fmt = (iso) => iso.slice(11, 19);
  assert.equal(L.taskListsLine(null, fmt), 'Lists: no update reported yet.');
  const ok = { finished_at: '2026-12-14T12:27:25-05:00', reason: 'nudge', ok: true, notes_written: 3, error: null };
  assert.equal(L.taskListsLine(ok, fmt), 'Lists updated 12:27:25 · nudge · 3 notes written');
  assert.equal(L.taskListsLine({ ...ok, notes_written: 1, reason: 'manual' }, fmt), 'Lists updated 12:27:25 · manual · 1 note written');
  assert.equal(L.taskListsLine({ ...ok, reason: 'weird' }, fmt), 'Lists updated 12:27:25 · timer · 3 notes written');
  assert.equal(L.taskListsLine({ ...ok, ok: false, error: 'cannot reach Joplin' }, fmt), 'Lists update failed 12:27:25 · nudge · cannot reach Joplin');
});

test('task lists form check: bounds, whole numbers, trimmed text', () => {
  const b = { interval_minutes: [1, 60], min_gap_seconds: [10, 600], quiet_minutes: [0, 120] };
  const form = (o) => ({ interval_minutes: '5', nudge_enabled: true, min_gap_seconds: '30', quiet_minutes: '10', ...o });
  assert.deepEqual(L.taskListsCheck(form({}), b), { ok: true, settings: { interval_minutes: 5, nudge_enabled: true, min_gap_seconds: 30, quiet_minutes: 10 } });
  assert.deepEqual(L.taskListsCheck(form({ interval_minutes: ' 60 ', min_gap_seconds: '10', nudge_enabled: false, quiet_minutes: '0' }), b).settings,
    { interval_minutes: 60, nudge_enabled: false, min_gap_seconds: 10, quiet_minutes: 0 });
  for (const bad of [{ quiet_minutes: '-1' }, { quiet_minutes: '121' }, { quiet_minutes: '' }, { quiet_minutes: '2.5' }]) {
    assert.match(L.taskListsCheck(form(bad), b).error, /Leave-alone/);
  }
  for (const bad of [{ interval_minutes: '0' }, { interval_minutes: '61' }, { interval_minutes: '' }, { interval_minutes: '2.5' }, { interval_minutes: 'abc' }, { interval_minutes: '-1' }]) {
    const r = L.taskListsCheck(form(bad), b);
    assert.equal(r.ok, false, JSON.stringify(bad));
    assert.match(r.error, /Interval/);
  }
  for (const bad of [{ min_gap_seconds: '9' }, { min_gap_seconds: '601' }, { min_gap_seconds: '' }]) {
    assert.match(L.taskListsCheck(form(bad), b).error, /Minimum gap/);
  }
});

test('newVersionAvailable: only a different commit than the page loaded with', () => {
  assert.equal(L.newVersionAvailable('84584d9', { commit: '84584d9' }), false);
  assert.equal(L.newVersionAvailable('84584d9', { commit: '1111111' }), true);
  assert.equal(L.newVersionAvailable('dev', { commit: null }), false);       // a dev build reads "dev"
  assert.equal(L.newVersionAvailable('84584d9', { commit: null }), true);    // image replaced by one with no commit
  assert.equal(L.newVersionAvailable('', { commit: '1111111' }), false);     // page does not know its build
  assert.equal(L.newVersionAvailable('84584d9', null), false);
  assert.equal(L.newVersionAvailable('84584d9', undefined), false);
});

// ── Signed out (Cloudflare Access) and "Can't reach server" ──────────────────
test('classifyFetch: every way Access shows up is signed out, not offline', () => {
  const out = (o) => L.classifyFetch(o).kind;
  assert.equal(out({ threw: true, probe: 'redirect' }), 'signed-out');                                  // CORS failure, probe sees the redirect
  assert.equal(out({ status: 0, type: 'opaqueredirect', contentType: '' }), 'signed-out');
  assert.equal(out({ status: 200, redirected: true, type: 'cors', contentType: 'application/json' }), 'signed-out');
  assert.equal(out({ status: 200, contentType: 'text/html; charset=utf-8' }), 'signed-out');             // HTML instead of JSON
  assert.equal(out({ status: 403, contentType: 'text/html' }), 'signed-out');                           // Access denies
  assert.equal(out({ status: 401, contentType: 'text/html' }), 'signed-out');
});
test('classifyFetch: unreachable, our own JSON answers, ok', () => {
  assert.equal(L.classifyFetch({ threw: true, probe: 'network' }).kind, 'unreachable');
  assert.match(L.classifyFetch({ threw: true, aborted: true }).reason, /15 s/);
  assert.equal(L.classifyFetch({ status: 502, contentType: 'text/html' }).kind, 'unreachable');
  assert.match(L.classifyFetch({ status: 530, contentType: 'text/html' }).reason, /HTTP 530/);
  assert.equal(L.classifyFetch({ status: 403, contentType: 'application/json' }).kind, 'http');          // read-only: our own answer
  assert.equal(L.classifyFetch({ status: 500, contentType: 'application/json' }).kind, 'http');
  assert.equal(L.classifyFetch({ status: 200, contentType: 'application/json' }).kind, 'ok');
});
test('linkProblem: nothing until 10 s, then "cannot reach"; a set link always wins', () => {
  assert.equal(L.linkProblem(null, true, L.CHECKING_MAX_MS - 1), null);
  assert.deepEqual(L.linkProblem(null, true, L.CHECKING_MAX_MS), { kind: 'unreachable', reason: 'No answer from the server yet.', confirmed: false });
  assert.equal(L.linkProblem(null, false, 60000), null);                                                 // data on screen: not unknown
  assert.equal(L.linkProblem({ kind: 'signed-out', reason: 'x' }, false, 0).kind, 'signed-out');
});
test('status tiles: signed out says so, bad, one wide tile, tap signs in', () => {
  const m = stModel({ data: null, sync: null, link: { kind: 'signed-out', reason: 'The sign-in session ended.' }, waitedMs: 0 });
  assert.equal(m.tiles.joplin.state, 'bad');
  assert.equal(m.tiles.joplin.glyph, '✕');
  assert.equal(m.tiles.joplin.label, 'Signed out, tap to sign in');
  assert.equal(m.tiles.sync, null);
  assert.equal(m.action, 'signin');
  assert.deepEqual(m.popover, []);
  assert.equal(m.line[0].text, 'Signed out · tap to sign in');
  // signed out while data is on screen: still signed out
  assert.equal(stModel({ link: { kind: 'signed-out', reason: '' } }).tiles.joplin.label, 'Signed out, tap to sign in');
});
test('status tiles: still Checking after 10 s is "Can\'t reach server" (amber, Retry), never red without an error', () => {
  const first = stModel({ data: null, sync: null, waitedMs: 9000 });
  assert.equal(first.tiles.joplin.state, 'wait');
  assert.equal(first.action, null);
  const slow = stModel({ data: null, sync: null, waitedMs: 10000 });
  assert.equal(slow.tiles.joplin.state, 'warn');
  assert.equal(slow.tiles.joplin.label, "Can't reach server");
  assert.equal(slow.action, 'retry');
  assert.equal(slow.popover[0].retry, true);
  assert.match(slow.popover[0].lines[1], /^Reason: No answer/);
  const dead = stModel({ data: null, sync: null, link: { kind: 'unreachable', reason: 'No network, or the server is down.' }, waitedMs: 1000 });
  assert.equal(dead.tiles.joplin.state, 'bad');
  assert.match(dead.line[0].text, /^Can't reach server . No network/);
  assert.equal(stModel({ waitedMs: 600000 }).tiles.joplin.state, 'ok');                                  // data on screen: never
});
test('settings rows: Signed out / Can\'t reach in every row, with a button; unchanged when fine', () => {
  const clock = (s) => s.slice(11, 16);
  const out = L.settingsRows({ data: null, error: null, access: null, session: null, link: { kind: 'signed-out', reason: 'x' }, fmtClock: clock });
  for (const k of ['joplin', 'access', 'calendar']) { assert.equal(out[k].value, 'Signed out'); assert.ok(out[k].note); }
  assert.equal(out.link.button, 'Sign in');
  const slow = L.settingsRows({ data: null, error: null, access: null, session: null, waitedMs: 10000, fmtClock: clock });
  for (const k of ['joplin', 'access', 'calendar']) assert.equal(slow[k].value, "Can't reach");
  assert.equal(slow.joplin.note, 'No answer from the server yet.');
  assert.equal(slow.link.button, 'Retry');
  const early = L.settingsRows({ data: null, error: null, access: null, session: null, waitedMs: 3000, fmtClock: clock });
  assert.equal(early.joplin.value, 'Checking…');
  assert.equal(early.link, undefined);
});
