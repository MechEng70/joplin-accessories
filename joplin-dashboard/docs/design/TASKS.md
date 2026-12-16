# Tasks, round 2

One task at a time. Commit as `T<n>: ...`, run `./check.sh`, stop with a summary and what to click. Test-first for logic. Each task says where to look so a fresh session can start cold. Read `TECH-DESIGN.md` first.

| ID | Item | Task | Done when |
|---|---|---|---|
| T11 | 0 | Tokenize CSS. Move every color/font/radius/shadow/border/blur into `:root` tokens; Brand Light and Brand Dark as `static/themes/*.json`; `themes.py` validate + `/api/themes`; `theme.js` applier; no-hard-coded-color check in `check.sh`. Look identical to today. | Visual parity both schemes; theme validation tests pass |
| T12 | 0 | Orbit theme, vendored Cormorant Garamond (+OFL), glass on major panels, glow borders, `[data-glass]`, reduced-motion fallback | Orbit selectable; blur only on panels; contrast test passes for all 3 |
| T13 | 0 | Appearance sheet: theme picker w/ live preview, accent, glass, density, background (solid/gradient/image), tint, blur, upload/list/delete endpoints, contrast warning + auto text, custom themes from `/data/themes/` with warnings | All prefs persist per device; bad theme file skipped with warning; upload rejects >3 MB and non-images |
| T14 | 0 | Desktop sidebar nav (>1000px, setting), tab bar stays on phone | Sidebar toggles; hidden at <=1000px |
| T15 | 1 | Reproduce owner-count bug with failing test; `Logic.partition`; fix views and counts; Plan "Later" lane | Chip count == tasks visible in Board; tests |
| T16 | 2, 6, 7-hide | Owner model: split tokens, alias map at read, hidden owners; chip order; person header | Chip order matches; hidden owners only under Everyone |
| T17 | 3 | `task_edit.set_owner`, `/api/task/owner`, Assign picker (people, New name...), queue + undo + 409; "Assign all shown to..." via bulk flow | Owner written, due/tid kept; bulk confirm lists counts and notes |
| T18 | 4 | Open in Joplin: desktop link, phone read-only note sheet with highlight and Copy link; `/api/note/<id>` | Works on both widths |
| T19 | 5 | People tab, `Logic.peopleGroups`, Unassigned first, phone accordion, same card actions | Groups, counts, order as spec |
| T20 | 7 | Merge: plan/apply/undo endpoints, `owner_changes.jsonl`, preview + progress + skipped list UI, Undo last merge; Settings > People with hide list | Tests: token replace, shared owners, preview counts, 409 skip, undo from log |
| T21 | 8 | **Done.** Today: greeting with date, KPI strip (due today, overdue, due this week, unassigned; each opens the Board), Highest-impact card with a one-line reason. Live clock dropped (not in the latest brief). | KPI counts equal Board counts under the same filters; ranking rule tested |
| T22 | 9 | **Done.** Phone pass for three tabs: compact header with tile row, bottom nav, one filter row with a ⋯ menu, one-row Board toolbar plus filter sheet, Overdue pill fix, card ⋯ menu and swipe actions, 44px targets, sheets and keyboard, glass Off on phone, screenshots at 390x844 and 360x780 | `docs/screenshots/phone/` |
| T23 | all | **Done.** README rewrite, settings migration (Orbit to Frost, Plan keys) with fixtures, `docs/DEPLOY.md`, Dockerfile fix (missing modules), secret check, phone fixes (4-col tiles and pills, Board pill padding and fade, short week title, no Expand week in sheet) with a 360px browser test | `./check.sh` green; README updated |

Review order: T11 first because it changes all styling. Stop for your review after T11 and again after T14.

# Tasks, v2.4.2

Read `TECH-DESIGN.md` section J first. One commit per task (`T<n>: ...`), `./check.sh` green before each.

| ID | Task | Done when |
|---|---|---|
| T24 | Rename the two Settings rows, sheet headings, small text, aria, tests, current docs and comments | Row and heading text match the spec; phone test uses the new names |
| T25 | `calendar_feed.py` (allow-list, URL check, secret file, guarded fetch, name, redaction) and the four `/api/calendar*` endpoints; resolve the link per use; logging filter | Tests: precedence, guards, replace and remove without restart, URL in no response, page or log |
| T26 | Settings > Calendar row and sheet | Status, test, save, remove work against the stub; phone header test passes |
| T27 | Kanban sheet next-pass line and the Save note (`Logic.kanbanPassLines`) | Tests: normal, missing, stale |
| T28 | Docs (README, DEPLOY v2.4.2 notes, `.env.example`, ROADMAP), Dockerfile copies `calendar_feed.py`, ignore rules for `secrets/`, root `./check.sh`, tag `v2.4.2` | Check green; deploy prepared to the rsync stop |

# Tasks, v2.5.0

| ID | Task | Done when |
|---|---|---|
| T29 | Task lists follow a change: Task Sync timing from `/shared/tasksync-settings.json` (re-read every loop), nudge trigger `/shared/tasksync-now` with minimum gap, dashboard writes the trigger after task writes, headless loop nudges after fetched items and Sync now, no ping-pong, `last-tasksync.json`, Settings > Task lists with Update lists now | Tests: settings bounds and live re-read, nudge with gap, collapse, no ping-pong, settings round trip; root `./check.sh` green; deployed |

# Tasks, v2.6.0

| ID | Task | Done when |
|---|---|---|
| T30 | Cloudflare Access login (dashboard.medtechcto.com): `cf_access.py` checks `Cf-Access-Jwt-Assertion` (fallback `CF_Authorization` cookie): RS256 against the cached JWKS (refetch on unknown kid, at most once a minute), iss, aud, exp/nbf with 30 s leeway. Allowed email (`access_allowed_emails` in `settings.json`, default `jason@medtechcto.com`) = edit access like the key cookie; other email = read-only; key login and `/api/summary` unchanged. Settings > Edit access names the Access account with Sign out. `CF_ACCESS_ENABLED`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`; PyJWT and cryptography pinned | Tests with local keys: valid, wrong aud, wrong iss, expired, bad signature, unknown kid then refresh, not allowed, spoofed header, key cookie; root `./check.sh` green; deployed |
| T31 | Header status tiles: phone row 3 is two tiles (Joplin, Sync HH:MM) plus the three icon buttons, tinted ok/stale/failed/loading with a glyph and words (never color alone), AA in every theme (new optional tokens `st-*`); tap opens a popover (Joplin host and last fetch, server sync time and reason, Lists time and notes written, errors) under the ghost-tap guard. Desktop keeps one detailed line with the same labels, colors and glyphs and the same popover. `/api/sync-status` also carries Task Sync's last pass (`tasksync`). v2.7.0 | Unit: tile color rules (ok/stale/failed/loading), popover contents, tint contrast per theme; Chrome: 360 and 412 px fit with all five items, tile height equals the count tiles, popover by touch, desktop line; root `./check.sh` green; deployed |
| T32 | New versions load on a normal reload (Android Chrome has no hard refresh): HTML is `no-cache`; our scripts and styles are requested as `?v=<commit>` and served `immutable` only when that commit is the running build (stale or missing `?v=` revalidates); no service worker (none added); a tap-to-reload bar appears when `/api/version` names another commit than the page's `app-build` meta, checked at start, on tab return and every 5 min. v2.7.1 | Python: headers, URL versioning, next build changes every URL, immutable only for the matching `?v=`, dev build never cached hard; unit: `newVersionAvailable`; Chrome: versioned requests, bar on version change, reload picks up the new build; root `./check.sh` green; deployed |
| T33 | Signed out and unreachable states (stale Cloudflare Access session left the tile on Checking, Settings blank, no Sync now). `Logic.classifyFetch` reads a redirect, a CORS failure (probed with `redirect: manual`), HTML instead of JSON and a 401/403 HTML page as signed out; a 15 s fetch limit; after 10 s of Checking the tile reads Can't reach server (amber, red once an error is known) with the reason and Retry. Tile, desktop line and Settings (Joplin, Edit access, Calendar, plus a Sign in / Retry row) show the same state; Sign in is a full navigation to the page. v2.7.2 | Unit: classifyFetch, linkProblem, tile and Settings rows; Chrome with a fake Access proxy (redirect, 403 HTML, HTML 200, hang): reproduced on v2.7.1 (stuck on Checking), fixed; root `./check.sh` green; deployed |
