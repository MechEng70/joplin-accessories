// Applies a theme (a map of design tokens) to :root as CSS custom properties.
// Loaded in <head> so the last-used theme paints with the first frame.
// Needs Logic (logic.js) for the theme id rule. Exposes window.Theme.
(function (root) {
  'use strict';
  const el = document.documentElement;
  const CACHE = 'dashThemeCache';
  // Old saved prefs are migrated here first (theme.js runs before app.js), e.g. Orbit becomes Frost.
  const prefs = () => {
    try {
      const m = root.Logic.migratePrefs(JSON.parse(localStorage.getItem('dashPrefs')));
      if (m.changed) localStorage.setItem('dashPrefs', JSON.stringify(m.prefs));
      return m.prefs;
    } catch (_) { return {}; }
  };
  const dark = () => matchMedia('(prefers-color-scheme: dark)').matches;
  let list = [];
  let warnings = [];
  let appliedKeys = [];
  let current = null;

  function apply(theme) {
    appliedKeys.forEach((k) => { if (!(k in theme.tokens)) el.style.removeProperty('--' + k); });
    appliedKeys = Object.keys(theme.tokens);
    appliedKeys.forEach((k) => el.style.setProperty('--' + k, theme.tokens[k]));
    el.style.colorScheme = theme.scheme;
    el.dataset.scheme = theme.scheme;
    el.dataset.themeId = theme.id;
    current = theme;
    applyAppearance();
    try { localStorage.setItem(CACHE, JSON.stringify(theme)); } catch (_) { /* private mode */ }
    document.dispatchEvent(new CustomEvent('themechange', { detail: theme }));
  }

  // Glass intensity: off | low | high. Unset means low on desktop, off on phones.
  const phone = matchMedia('(max-width:700px)');
  function setGlass(pref) {
    el.dataset.glass = pref === 'off' || pref === 'low' || pref === 'high' ? pref : (phone.matches ? 'off' : 'low');
  }
  setGlass(prefs().glass);
  phone.addEventListener('change', () => setGlass(prefs().glass));

  // ── Appearance: accent, page text and background layer from the per-device prefs
  let appKeys = [];
  let appWarnings = [], appIssues = [], appKey = '';
  function paintLayer(layer) {
    const box = document.getElementById('bgLayer');
    if (!box) return;
    box.style.background = layer.background;
    box.classList.toggle('image', !!layer.image);
    box.classList.toggle('blur', !!layer.blur);
    box.classList.toggle('glow', !!layer.glow);
    ['glow-1', 'glow-2', 'glow-3'].forEach((k, i) => { if (layer.glow) box.style.setProperty('--' + k, layer.glow['g' + (i + 1)]); else box.style.removeProperty('--' + k); });
    box.querySelector('.bgimg').style.backgroundImage = layer.image ? `url("/api/themes/bg/${layer.image}")` : '';
    box.querySelector('.bgtint').style.opacity = String(layer.tint);
  }
  function applyAppearance() {
    if (!current) return [];
    const p = prefs();
    const a = root.Logic.appearance(current, { ...p, phone: phone.matches });
    appKeys.forEach((k) => { if (!(k in a.vars)) el.style.removeProperty('--' + k); });
    appKeys = Object.keys(a.vars);
    appKeys.forEach((k) => el.style.setProperty('--' + k, a.vars[k]));
    el.dataset.nav = p.nav === 'sidebar' ? 'sidebar' : 'tabs';
    el.dataset.density = p.density === 'compact' ? 'compact' : 'comfortable';
    setGlass(p.glass);
    appWarnings = a.warnings; appIssues = a.issues; appKey = a.colorKey;
    const go = () => paintLayer(a.layer);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go, { once: true }); else go();
    return a.warnings;
  }

  // First paint: reuse the cached theme if it is the one the prefs ask for.
  try {
    const c = JSON.parse(localStorage.getItem(CACHE));
    if (c && c.tokens && c.id === root.Logic.themeIdFor(prefs().th || '', dark())) apply(c);
  } catch (_) { /* no cache yet */ }

  // Choose by preference. Falls back to the matching Brand theme if the id is gone.
  function use(pref) {
    const want = root.Logic.themeIdFor(pref || '', dark());
    const t = list.find((x) => x.id === want) ||
      list.find((x) => x.id === (dark() ? 'brand-dark' : 'brand-light')) || list[0];
    if (t && (!current || current.id !== t.id || current.tokens !== t.tokens)) apply(t);
  }

  async function load() {
    try {
      const r = await fetch('/api/themes', { cache: 'no-cache' });
      const j = await r.json();
      list = j.themes || [];
      warnings = j.warnings || [];
    } catch (_) { /* keep whatever is applied */ }
    use(prefs().th || '');
  }

  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (!prefs().th) use(''); });

  root.Theme = { load, use, apply, setGlass, refresh: applyAppearance, appWarnings: () => appWarnings, issues: () => appIssues, colorKey: () => appKey, list: () => list, warnings: () => warnings, current: () => current };
})(window);
