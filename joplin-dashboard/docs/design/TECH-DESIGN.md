# Round 2: themes, owners, People tab, phone rules

Branch `redesign`. Builds on T1-T10 (see `docs/dash-redesign-runbook.md`). Flask backend, plain JS frontend (`static/app.js`, pure logic in `static/logic.js`), tests via `python -m unittest` and `node --test`, gate is `./check.sh`.

## Decisions already made by the brief
Tokens in CSS custom properties, themes as JSON, three shipped themes, background modes (solid default / gradient / image), glass off by default on phone, owner rewrite at the source in Joplin, one confirm before any bulk write, undo from a log.

## A. Theme system (item 0)

**Tokens.** Flat JSON, keys are CSS custom property names without `--`. Required groups:
- color: `bg`, `panel`, `card`, `ink`, `body`, `mute`, `rule`, `accent`, `accent-ink`, `red`, `amber`, `ok`, `header-bg`, `header-ink`
- type: `font-text`, `font-display`, `font-num`, `display-weight`
- shape: `radius-card`, `radius-panel`, `radius-chip`, `border-w`, `shadow-card`, `shadow-panel`, `glow` (accent glow used on borders/focus)
- glass: `glass-bg` (panel fill, rgba), `glass-blur` (px, used only when glass on), `glass-border`
- background defaults: `bg-solid`, `bg-grad-a`, `bg-grad-b`

Theme file: `{"name": "...", "id": "...", "scheme": "light|dark", "tokens": {...}}`. Built-ins in `static/themes/` (brand-light, brand-dark, orbit). Custom: any `*.json` in `/data/themes/` (env `THEMES_DIR`, default `./data/themes` for laptop).

**Server** (`themes.py`, pure): `validate_theme(obj) -> (theme|None, warnings)`. Checks required keys, value shapes (hex/rgba for colors, length units, safe font stacks, no `url(`, `;`, `{`, `}` in any value so a theme can never inject CSS). `GET /api/themes` returns built-ins + valid custom + `warnings: [{file, problem}]`. Bad file: skipped, warning shown in Appearance, logged, page unaffected.

**Client.** `theme.js` (new, thin DOM) applies tokens with `documentElement.style.setProperty`. Pure helpers go in `logic.js`: `contrast(a,b)`, `readableText(bg)`, `effectiveTokens(theme, prefs)`. No hard-coded colors left in `app.css`/`app.js` (grep check in `check.sh`: fails on `#[0-9a-f]{3,8}` or `rgb(` outside `static/themes/` and the `:root` fallback block).

**Contrast.** Pairs tested against WCAG AA 4.5:1: ink/bg, body/bg, ink/card, body/card, mute/bg (mute must hit 4.5 too), accent-ink/accent. Unit test loads every JSON in `static/themes/` and asserts. For a user-picked background: compute contrast of theme `ink` against the picked color; if below 4.5, the picker shows a warning and text tokens switch to light or dark automatically (`readableText`). Gradient: check both stops. Image: check against theme bg color, since tint blends the image toward it; hint shown when tint < 40%.

**Background.** One fixed `#bgLayer` (position:fixed; inset:0; z-index:-1) holds solid, gradient or image. No `background-attachment: fixed` anywhere (iOS). Image mode adds a tint overlay in the same layer: `linear-gradient(rgb(bg / tint), rgb(bg / tint))` over the image, optional `filter: blur(12px)` on the image child only. Default: solid, theme's `bg-solid`. Nothing is loaded unless the user picks an image.

**Upload.** `POST /api/themes/background` (write auth, same-origin check). Accept jpg/png/webp by magic bytes, not by extension or declared MIME. Max 3 MB (checked while reading, `MAX_CONTENT_LENGTH` for that route). Saved as `/data/themes/bg-<sha256[:16]>.<ext>`; `GET /api/themes/bg/<name>` serves it (name regex `^bg-[0-9a-f]{16}\.(jpg|png|webp)$`, no path traversal). `DELETE /api/themes/background/<name>`. Phone file input uses `accept="image/*"`; jpg/png/webp enforced server side (HEIC is rejected with a clear message).

**Per-device prefs** (localStorage `dashPrefs`): `theme`, `accent`, `bgMode`, `bgSolid`, `bgGradA/B`, `bgImage`, `tint` (70), `blurImg`, `glass` (off|low|high; default low desktop, off phone when unset), `density`, `nav` (tabs|sidebar), plus existing `zoom`, `hide`. Auto theme (follow OS) stays as an option and picks Brand Light/Dark.

**Glass.** `backdrop-filter` only on major panels: header, sidebar, settings panel, sheets, Today hero and KPI strip. Never on cards. `[data-glass=off]` and `prefers-reduced-motion` set `--glass-blur:0px` and use an opaque `--panel` fill so text contrast does not depend on the backdrop. Low = blur 8px, high = 18px.

**Density.** `[data-density=compact]` scales `--pad`, `--gap`, card padding tokens.

**Sidebar.** `>1000px` and `nav=sidebar`: left rail with Today, Board, Plan, People; top tabs hidden. CSS-only switch via `data-nav`, so phone can never show it.

## B. Owners (items 1-3, 5-7)

**Bug 1 hypotheses** (to be reproduced with a failing test first, T15): (a) Today only lists tasks due today, so any owner whose tasks are later shows empty; phone Board opens on the Today bucket; (b) Plan shows Backlog + current week only, so tasks due after Sunday appear nowhere; (c) chip counts ignore the notebook filter; (d) `owner_key` collapses "Jason & Katie" to Jason, so Katie loses shared tasks. Fix target: pure function `Logic.partition(tasks, today)` returns every open task in exactly one of overdue / today / tomorrow / week / later / nodate; chip counts and every view use it. Proposed view behavior (needs your OK): Board is complete. Plan gets a "Later" lane after Sunday. Today shows Overdue + due today for the selected owner, with a footer "N later, see Board".

**Owner model.** Server returns `owners` (display names after alias map) and `owners_raw` per task. Split on `&`, `/`, ` and `. Shared owner "Jason & Katie" counts for both. Jason key stays "Jason" (any token equal to Jason). Hidden owners (settings.json `hidden_owners`) are removed from chips only. Alias map (`owner_aliases`, name -> canonical, case-insensitive) applied at read time only.

**Chips.** Everyone, Jason, Unassigned, top 8 others by open count, More...

**Unassigned** is its own owner: no `Owner:` field, or an empty one. Task shape on write: `(Owner: Name, due: ...)`. Assign writes `Owner: Name` first inside the existing parenthetical, or appends `(Owner: Name)` if none, keeping `due:` and tid. Prefix-style owners (`**Name:**`, `Name:`) are read-only sources; they cannot be merged by rewriting and are handled by the alias map instead (flag in preview).

**Write path.** Everything reuses `_task_write_locked` (re-read note, verify line, 409, SQLITE_BUSY retry, write lock). New ops in `task_edit.py`: `set_owner(line, name)`, `replace_owner_token(line, old_names, new)`. Single Assign goes through the pending queue (4 s undo, 409 refresh).

**Bulk.** Server never writes a bulk in one request. Flow:
1. `POST /api/owners/plan` `{from:[...], to}` or `{assign_to, task_ids}` returns `{merge_id, lines, notes, examples[3], items:[{note_id, note_title, count}]}`. No writes.
2. Client confirm sheet. On confirm it loops `POST /api/owners/apply` `{merge_id, note_id}` one note at a time (progress bar). Server re-reads the note, rewrites only matching lines, logs each, returns `{changed, skipped:[{line, reason}]}`.
3. Skipped lines listed at the end.
4. `POST /api/owners/undo` `{merge_id?}` (default: last) replays the log in reverse per note, only where the line still equals `new_line`; otherwise skipped and listed.

Plans are re-derived server-side from `merge_id` + note (plan stored in memory with TTL, or recomputed from the same params; apply never trusts line text from the client).

**Log.** `/data/owner_changes.jsonl`, one JSON per line: `{merge_id, kind: merge|assign|undo, ts, note_id, old_line, new_line}`. Append and fsync per line. Rotation not needed at this size.

**Merge token rule.** Inside `(Owner: A & B, due: ...)` split into tokens, compare case-insensitively and trimmed, replace matching tokens, rejoin with the original separators, drop duplicates ("Katie & Katie Pitz" -> "Katie Pitz"). Open and done lines both, including `- [x]`. Scope is every note the task source reads (same exclusions as today).

## C. Views (items 4, 5, 6, 8)

- **Open in Joplin.** Card title / ↗ icon. Desktop: `joplin://x-callback-url/openNote?id=<id>`. Phone: read-only sheet from `GET /api/note/<id>` (title, body, line number of the task by tid or text), highlighted line, "Copy Joplin link". Body is rendered as text (escaped), never as HTML.
- **People tab.** Open tasks not owned by Jason, grouped person > notebook; Unassigned first; sorted overdue first then oldest due. Group header "Name · Notebook · N open (M overdue)". Pure `Logic.peopleGroups(tasks, today)`. Phone: collapsed list of people with counts, tap to expand.
- **Person header** (Today/Board/Plan): "Katie Pitz · 8 open, 2 overdue" when a person chip is active.
- **Today.** Greeting + live clock (1 s tick, paused when tab hidden) + date; KPI strip (Due today, This week, Overdue, Done today, Unassigned) each clickable and applying a view+filter; Highest-impact card for Jason (oldest overdue, then due today, then soonest) with Done and Defer. `Logic.highestImpact(tasks, today)`.

## D. Phone (<700px)
Per brief. Card actions: Done and +1 day inline; ⋯ menu holds Mon, Defer..., Assign..., Open in Joplin. Settings > Appearance, Settings > People, Assign picker and every confirm are full-screen sheets (reuse the notebook-colors sheet component). KPI strip is a horizontal scroller marked `data-noswipe`. Tabs in one row (4 equal). All targets >= 44px. Verified at 390px in Brand Light and Orbit (dark) via Chrome tools, screenshots in `docs/design/shots/`.

## E. Risks
- Bulk writes to real notes. Mitigated: preview first, one note at a time, verify before write, log, undo. Tests use a fake Joplin.
- Theme JSON is user input. Mitigated by value whitelist, no raw CSS.
- Image upload: magic-byte sniff, size cap, hash name, fixed dir, same auth as other writes.
- Backdrop-filter cost on low-end phones: off by default there.
- Cormorant Garamond must be downloaded and vendored (OFL license file alongside, like Inter). Needs network once.

## F. Open questions (defaults used unless you object)
1. Today/Plan semantics for non-Jason owners (A, bug 1). Default: as proposed above.
2. Prefix-style owners cannot be merged by rewriting. Default: alias map only, noted in preview.
3. Gate: this repo uses `./check.sh` (no npm, no Prettier/ESLint/Snyk today). Default: keep `check.sh`, add the no-hard-coded-color grep, add `snyk code test` only if the CLI is installed.
