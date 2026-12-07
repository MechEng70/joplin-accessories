# WBS, round 2

Files touched per task. New files marked +.

- T11: `static/app.css`, `static/index.html`, `static/app.js` (theme hook), `static/logic.js` (contrast), + `themes.py`, + `static/theme.js`, + `static/themes/brand-light.json`, + `brand-dark.json`, `joplin_dashboard.py` (/api/themes, THEMES_DIR), + `test_themes.py`, `jstests/logic.test.js`, `check.sh`
- T12: + `static/themes/orbit.json`, + `static/fonts/cormorant-*.woff2`, + `Cormorant.LICENSE`, `static/app.css`
- T13: `static/index.html` (Appearance sheet), `static/app.js`, `static/theme.js`, `joplin_dashboard.py` (upload/serve/delete), `test_themes.py` / `test_dashboard.py`
- T14: `static/app.css`, `static/index.html`, `static/app.js`
- T15: `static/logic.js` (`partition`), `static/app.js`, `jstests/logic.test.js`, maybe `task_edit.py` (`normalize_owners`)
- T16: `task_parser.py`/`task_edit.py` (token split), `joplin_dashboard.py` (settings keys, alias at read), `static/app.js`, tests both sides
- T17: `task_edit.py`, `joplin_dashboard.py` (`/api/task/owner`), `static/app.js`, `test_task_edit.py`, `test_dashboard.py`
- T18: `joplin_dashboard.py` (`/api/note/<id>`), `static/app.js`, `static/app.css`
- T19: `static/logic.js` (`peopleGroups`), `static/index.html`, `static/app.js`, `jstests/logic.test.js`
- T20: + `owner_merge.py` (pure token replace + plan), `joplin_dashboard.py` (endpoints, log), `static/app.js`, + `test_owner_merge.py`
- T21: `static/logic.js` (`highestImpact`, KPI counts), `static/index.html`, `static/app.js`, `jstests/logic.test.js`
- T22: `static/app.css`, `static/app.js`, `static/index.html`, + `docs/design/shots/`
- T23: `README.md`, `docs/dash-redesign-runbook.md`

Dependencies: T11 -> T12 -> T13 -> T14. T15 before T16. T16 before T17, T19, T20. T17 and T20 share the bulk apply flow (build in T17, reuse in T20). T21 needs T15 (`partition`). T22 last before T23.
