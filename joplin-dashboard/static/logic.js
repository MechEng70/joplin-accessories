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

  // Owner chips: ME first, then others by count, then Everyone.
  function ownerCounts(tasks, me) {
    const counts = {};
    tasks.forEach((t) => (t.owners || ['Unassigned']).forEach((o) => { counts[o] = (counts[o] || 0) + 1; }));
    const others = Object.keys(counts).filter((n) => n !== me).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
    return { counts, others, total: tasks.length };
  }

  // ── Pending-write queue ────────────────────────────────────────────────────
  // Changes show at once but are held for windowMs. Undo cancels a batch
  // (nothing is written). A later change to the same task replaces the earlier
  // one. Sends run one at a time so two writes to one note never race.
  function createQueue(opts) {
    const windowMs = opts.windowMs == null ? 4000 : opts.windowMs;
    const setT = opts.setTimer || ((fn, ms) => setTimeout(fn, ms));
    const clearT = opts.clearTimer || ((h) => clearTimeout(h));
    const pending = new Map(); // task id -> item
    let nextBatch = 1;
    let lastBatch = null;
    let chain = Promise.resolve();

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
      undoLast() { return lastBatch == null ? [] : this.undo(lastBatch); },
      lastBatch() { return lastBatch; },
      // Window closes now for everything: hand each item to `fn` (sendBeacon) and clear.
      flushNow(fn) {
        const items = [...pending.values()];
        items.forEach((it) => clearT(it.timer));
        pending.clear();
        items.forEach(fn);
        return items;
      },
      items() { return [...pending.values()]; },
      has(id) { return pending.has(id); },
      size() { return pending.size; },
      idle() { return chain; },
    };
  }

  const api = { iso, parse, add, diffDays, monday, nextMonday, firstOfNextMonth, bucket, dueForBucket, esc, mdInline, ownerCounts, createQueue };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Logic = api;
})(typeof window !== 'undefined' ? window : globalThis);
