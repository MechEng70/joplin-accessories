'use strict';
// v2.4.2: the two notebook rows in Settings say which product they configure (the dashboard or Joplin's 00 notes).
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const html = fs.readFileSync(path.join(__dirname, '..', 'static', 'index.html'), 'utf8');
const text = (s) => s.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
const rowOf = (btnId) => {
  const m = html.match(new RegExp(`<div class="row">(?:(?!</div>).)*id="${btnId}"(?:(?!</div>).)*</div>`));
  assert.ok(m, `row with #${btnId}`);
  return m[0];
};

test('Settings rows: new names and small text', () => {
  const nb = rowOf('nbedit');
  assert.match(nb, /<span>Dashboard: notebooks and colors<small>Which notebooks show on the dashboard, their colors, calendar matching<\/small><\/span>/);
  const kv = rowOf('kvEdit');
  assert.match(kv, /<span>Joplin: 00 notes \(Kanban\)<small>Which notebooks get 00 Task List, Kanban and Weekly notes in Joplin<\/small><\/span>/);
});

test('Sheet headings name the dialogs (aria-labelledby points at them)', () => {
  assert.match(html, /aria-labelledby="nbh">\s*<header>\s*<h2 id="nbh">Dashboard: notebooks and colors<\/h2>/);
  assert.match(html, /aria-labelledby="kvh">\s*<header>\s*<h2 id="kvh">Joplin: 00 notes \(Kanban\)<\/h2>/);
});

test('Old names are gone from the page', () => {
  assert.doesNotMatch(text(html), /Notebook configuration and colors|Kanban configuration|Notebook colors/);
});
