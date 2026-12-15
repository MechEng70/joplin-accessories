# Meeting Recorder redesign plan v2 (from v2.1)

Status: draft for review. No code changed by this document.
Base: v2.1 (`meeting-recorder/linux/meeting_gui.py`, commit `58f5e62`). Line numbers below refer to that commit.
Replaces the plan drafted from v1.11. Written so a fresh session can pick up any phase cold.

## 0. Decisions already made

- Stay in Python. Split a tested core from a thin GTK front end, so a Rust or Tauri front end stays possible later.
- Summaries stay on the Anthropic API. Client and MedHive meetings both go into Joplin.
- Calendar: no Google sign-in. Use the secret ICS feed the dashboard already holds, by asking the dashboard's server for
  events, so the secret lives in one place. Skip Reclaim habit and task blocks.
- Flow: at Start (or Import, using the file's time) offer the calendar event happening now, with title, organizer and
  attendees. One click confirms, or "Not on calendar" with free text.
- Notebook choice: while transcription runs, show a searchable list of the whole Joplin notebook tree (sub-notebooks
  included) with the best guess preselected: past choices for this event series, organizer or domain, then the
  dashboard's `calendar_keywords` and `calendar_domains`, and Inbox when nothing matches. One review screen at the end:
  title, notebook, tags, attendees, Save.
- Tags only from the existing Joplin tag list, always including "meeting".
- The Anthropic key stays where and how it is stored now. This plan never prints, logs or commits it.

New items from the v2.1 review (all in Phase 1):

- Dates must use the meeting date, not the current date (affects imports, history re-summarize and Resume Pending), for
  both the TITLE date and due dates.
- Resume Pending must carry attendees: store them in the sidecar.
- No commitment said means no action item; write "None". ("Owner defaults to Jason" made filler items on show-and-tell calls.)
- The TITLE "who" is the main outside person or organization, or the other attendees' first names when there is no
  organization. Never the user.

## 1. Status of the eight problems in v2.1

| # | Problem | v2.1 | Where, and what is left |
|---|---|---|---|
| 1 | Titles are "Meeting Notes - timestamp" | Partly fixed | `split_title` L1158, `summarize_note` L1235, title used in `_pick_notebook_and_save` (~L2938). Left: the "who" can name the user; the title date is `now()` (L1221), not the meeting date; other profiles keep the timestamp title on purpose. |
| 2 | Attendees guessed | Partly fixed | Free-text field `_attendees_entry` on the main window and the import dialog, `attendees_context` L1135, passed in the job tuple `(audio, profile, attendees)`. Left: not stored in the sidecar, so Resume Pending (`_show_pending_picker`, `_resume_from_transcript` L2979) and history re-summarize (`_on_resummarize_copy` L2569) run with attendees unknown; no calendar source. |
| 3 | No context in the prompt | Partly fixed | `USER_CONTEXT` L488 states who the user is. Left: nothing about who was invited, the event title or what the meeting was for. |
| 4 | Filing is manual | Open | `NotebookPicker` L1866 opens only after the summary is done, nothing selected. It does list every notebook with sub-notebooks (`build_display_tree` L1261 sorts by full path and indents with an arrow), so sub-notebooks are visible. No search, no best guess, no Inbox default. |
| 5 | No tags | Open | No tag code at all. `create_joplin_note` L1288 posts only title, body and `parent_id`. |
| 6 | Action-item format | Fixed for the two meeting profiles | `ACTION_ITEM_RULES` L499, `action_item_problems` L1186. Left: the filler-item rule, and "forward from the current date" must become the meeting date. |
| 7 | Mic and call mixed in both channels | Open | `start_recording` L378, filter at L405 (`amerge` then `pan=stereo\|c0<c0+c2\|c1<c1+c3`). `transcribe` L450 hands the file to faster-whisper, which downmixes to mono, and returns plain text with no timestamps and no speaker. |
| 8 | One large GUI file | Open | 3328 lines. Pure functions start at L70, GTK classes at L1310, the whole pipeline lives in `MeetingRecorderWindow._process` (L2634). Tests only reach the pure helpers through an `ast` extraction (`tests/test_meeting_text.py`) because importing the file starts GTK and logging. |

## 2. What the dashboard offers today (read only)

Checked in `joplin-dashboard/` (`joplin_dashboard.py`, `calendar_feed.py`, `cf_access.py`, `docs/DEPLOY.md`).

**Calendar events.** No endpoint serves what the recorder needs.
- `GET /api/data` returns `calendar.week_events`, keyed by date, with only `title`, `start_h`, `end_h` (hours as decimals), a
  colour, `color_key` (the matched notebook id) and `all_day`. No organizer, attendees, UID, time zone or description. The
  window is today plus 14 days (`CAL_WINDOW_DAYS`), so an import of an older file finds nothing.
- `GET /api/calendar` returns feed status (name, source, event count), not events. It needs the key cookie.
- The parsed events do hold what we need: `event_email_domains` already reads `ATTENDEE` and `ORGANIZER`.

**Authentication.**
- Reads are open. `/api/data`, `/api/summary` and `GET /api/settings` need no login. The dashboard binds to localhost
  behind a proxy and is reachable on the LAN at the `dash.` hostname. A second hostname sits behind Cloudflare Access.
- Writes need `DASHBOARD_KEY` (cookie plus same-origin header) or an allowed Cloudflare Access login.
- The Cloudflare Access hostname cannot be used from the recorder without a service token. The LAN hostname needs nothing.
- The feed link: a link saved in Settings > Calendar (`/data/secrets/calendar.json`, mode 600) wins over `GCAL_ICAL_URL`.
  So "the secret lives in one place" is the dashboard server either way.

**Routing hints are already served.** `GET /api/settings` returns `calendar_keywords` and `calendar_domains`, both keyed by
notebook id (the same ids the local Joplin uses, because it is the same synced library). It is an open read. One side
effect to know: that handler heals the settings against Joplin and may save them. Read only use is fine.

**Smallest new endpoint.** `GET /api/calendar/events?at=<ISO 8601 with offset>&before=<min>&after=<min>`:
- Returns events that overlap `[at - before, at + after]`: `uid`, `series_id` (the recurring base UID), `title`, `start`
  and `end` (ISO with offset), `all_day`, `organizer {name, email}`, `attendees [{name, email, status}]`, `location`, and
  `description` cut to 1000 characters.
- Expands recurrence on its own window against the already parsed calendar, without touching the shared 14-day cache
  (`_cal_parsed["window"]`), so an import of an old file does not make the dashboard re-expand.
- Auth: a new read-only bearer token in a new env var (checked with `hmac.compare_digest`). Unset means the route
  returns 404. Attendee emails are more sensitive than the titles `/api/data` serves, so it should not be an open read.
- Logging: the existing `safe_err` and the feed redaction already keep the link out of errors. The new route must never
  echo the link, and the tests must prove it.
- The event parsing goes in a new pure module (`calendar_events.py`, no Flask) with its own tests, like `calendar_feed.py`.

## 3. What v2.0 already gives us

| v2.0 feature | Where | Effect on the old plan |
|---|---|---|
| Transcript history, last 50 entries, `transcript_history.jsonl` | `load_history` L1016, `append_history_entry` L1028 (called right after Whisper in `_process`) | The old "transcript store" phase is gone. We extend this store instead. It records only audio name, a timestamp (the transcription time, not the meeting start) and the text. No attendees, event, profile or meeting date. New fields are added with a `v` marker; old entries stay readable. |
| Re-summarize a history entry with another profile, no re-transcribing | `_on_resummarize_copy` L2569 | The old "re-run summary" phase is gone. It works, but it passes no attendees and uses today's date. Fixed in Phase 1. It also still files through the notebook picker, so it gets the review screen for free in Phase 4. |
| Transcript cache and Resume Pending | `_process`, `list_pending` L158, `_show_pending_picker` | Kept. The sidecar gets a schema version and the new fields. |
| `settings.json` (theme only today) | `load_settings` L305 | Reused for the dashboard address and routing memory. No new settings file. |

Not covered by v2.0: no tag handling, no calendar, no speaker or channel information anywhere, and the history keeps
client transcripts in plain text (50 entries). The model id is hard-coded (`claude-sonnet-4-6`, L1209 area).

## 4. Module split

A package `meeting_core/` sits next to `meeting_gui.py`. Core modules never import `gi`, GTK or `GLib`; a test enforces it.
`meeting_gui.py` stays the entry point the launcher runs, so the launch script does not change. The install step copies the
package folder as well as `meeting_gui.py` (see section 7).

| Module | Holds | Today's functions (v2.1) |
|---|---|---|
| `recorder.py` | Capture, pending queue, sidecars, crash recovery. Platform bits behind a small interface. | `pending_dir`, `write_sidecar`, `pid_file_for`, `write_pid_file`, `kill_orphan_ffmpeg`, `kill_all_orphan_ffmpeg`, `save_pending`, `list_pending`, `discard_pending`, `_update_sidecar_status`, `get_default_sink_monitor`, `start_recording`, `stop_recording`, `get_audio_duration` |
| `transcribe.py` | Whisper, OOM detection. Later: per-channel passes and merge. | `transcribe`, `is_cuda_oom`, whisper keys of `CONFIG` |
| `context.py` | `MeetingContext` (start, attendees, event, organizer, series id, source), meeting-date rules, event picking, the dashboard client (HTTP behind an injected fetch function). | `attendees_context` L1135, `USER_CONTEXT` L488, new code |
| `profiles.py` | Built-in and custom profiles, prompt pieces. | `BUILTIN_PROFILES` L522, `load_profiles`, `save_profiles`, `_write_profiles`, `profile_to_form`, `form_to_prompts`, `TITLE_INSTRUCTION`, `ACTION_ITEM_RULES`, `ATTENDEES_*` |
| `summarize.py` | Prompt build, API call, parse and check the reply. | `build_prompt` L1141, `split_title` L1158, `action_item_problems` L1186, `summarize` L1209, `summarize_note` L1235 |
| `route.py` | Pure routing: rank notebooks for a meeting, choose tags, remember choices. | New. Uses `build_display_tree` L1261 (moves here) |
| `joplin.py` | The Joplin Web Clipper client. | `get_notebooks`, `create_joplin_note`, `joplin_is_reachable`, new `get_tags`, `tag_note` |
| `store.py` | History and settings files. One addition to your list; see open question 1. | `load_history`, `append_history_entry`, `_format_history_label`, `load_settings`, `save_settings`, `_write_settings`, `HISTORY_*` |
| `pipeline.py` | The job orchestration now inside `_process`, `_resume_from_transcript` and `_on_resummarize_copy`, written against a `Reporter` interface (status, progress, ask-funds, ask-retry, done). One addition to your list. | The logic of `_process` L2634, `_resume_from_transcript` L2979, `_on_resummarize_copy` L2569, the worker loop |
| `cli.py` | `python -m meeting_core summarize --history -1 --attendees "..."`: dry runs and re-summarize with no GUI and no Joplin write unless `--save`. Replaces my throwaway dry-run script. | New |
| GUI (`meeting_gui.py`) | Only GTK: windows, dialogs, CSS, timers, the `Reporter` implementation. | `InfoDialog` L1310, `PendingPicker`, `ProfileEditorWindow`, `ProfileManagerWindow`, `NotebookPicker` (replaced by the review window), `MeetingRecorderWindow`, `MeetingRecorderApp`, `main` |

`MeetingContext` is the one object carried through every step: queue, sidecar, history entry, prompt, routing, review screen.
That is what removes the three places that lose attendees today.

## 5. Phases

Each phase ends with a working app and its own commit(s). Sizes are rough: S under 150 changed lines, M 150 to 500,
L over 500 (Phase 1's moved code does not count as new lines). I stop after each phase for your review.

### Phase 1: Core split, meeting-date fix, sidecar attendees, two prompt rules

Recommended commit order, with a pause for you after 1.2 because everything after it builds on the split.

1. **1.1 Extract the pure modules, no behavior change.** Move code verbatim into `recorder`, `transcribe`, `profiles`,
   `summarize`, `joplin`, `store`. `meeting_gui.py` imports them. Replace the `ast` test hack with real imports.
2. **1.2 `pipeline.py` with a `Reporter`.** Move the orchestration out of the three GUI methods. Retries, funds dialog and
   OOM handling stay as they are, expressed as `Reporter` calls.
3. **1.3 Meeting date and sidecar fields.** Add `meeting_start` and `attendees` to the sidecar (schema `v: 2`; a missing
   `v` means old). Date sources:
   - Recording: the start time, written when recording begins (today the sidecar time is rewritten on each write; the
     WAV name also carries it).
   - Import: the file's creation time from `ffprobe` (`format.tags.creation_time`), else its modified time, never the
     copy time. The import dialog shows it and lets you edit it.
   - History re-summarize: the new `meeting_start` field; for old entries parse `recording_YYYYMMDD_HHMMSS`, else the
     entry timestamp.
   - `build_prompt` takes `meeting_date`. The TITLE date and the base for due dates both use it. The wording changes from
     "current date" to "the meeting date".
   - Resume Pending reads attendees and date from the sidecar. History entries store them too.
4. **1.4 Prompt rules.**
   - Action items: add an item only when someone said they would do something or was asked to. If nobody committed to
     anything, write `None` under Action Items. Owner is Jason only when a commitment is clear and the owner is not. The
     built-in Medical Device prompt says to omit Action Items when empty; that sentence changes to match.
   - TITLE: the "who" is the main outside person or organization, or the other attendees' first names when there is no
     organization, never the user.
   - Code guard: a title whose "who" part names the user (`Jason`, `Glithero`) counts as malformed and falls back to the
     timestamp title. `action_item_problems` and a new section checker accept `None`.
5. **1.5 `cli.py`** for summarize-from-history and dry runs.

- **Files:** new `meeting_core/` (about 11 files), `meeting_gui.py` (shrinks by about 1500 lines), `profiles.json` mirror,
  `CHANGELOG.md`, `tests/`.
- **Tests:** the existing 14 move over unchanged. New: sidecar round trip with and without `v`; meeting-date resolution for
  each source; `build_prompt` uses the meeting date; title guard (user named, `Jason` inside another word is fine);
  `None` accepted, filler rejected; `pipeline` with fake transcribe, summarize and a recording `Reporter` (happy path, API
  error then retry, OOM saves pending, empty transcript); a test that importing `meeting_core` never imports `gi`.
- **Size:** L, mostly mechanical. 1.1 and 1.2 are about 1 to 2 sessions; 1.3 to 1.5 about 1 session.
- **You test by hand:** record 30 seconds and file it (same note as before); import an old file and see its own date in the
  dialog and in the note; type attendees, kill the app during summarizing, Resume Pending keeps the attendees; re-summarize
  an old history entry and see its date, not today's; run a show-and-tell style transcript and get `None`; the title never
  names you.

### Phase 2: Dashboard events endpoint and the recorder's calendar client

- **Dashboard (separate deploy):** new `calendar_events.py` (pure parse of one event into the JSON above), the
  `GET /api/calendar/events` route, a new env var row in `docs/DEPLOY.md` and `.env.example`, and a `docs/HANDOFF.md` deploy
  record. You run the server steps; I give the exact commands (no root-container workaround).
- **Recorder:** `context.py` gets `fetch_events(at)` (injected HTTP function), `pick_event(events, at)` (overlap, then
  closest start, skips all-day and no-other-attendee events by default), and `store` keys for the dashboard address.
  The token comes from the environment, the same way the other tokens reach the app. I do not read the launcher; you add
  the variable there yourself.
- **Tests:** dashboard: event parsing (recurring, all-day, no organizer, long description, names with commas, time zones),
  auth (no token 404 or 403, wrong token 403), and a test that no response or log line contains the feed link.
  Recorder: `pick_event` cases (back-to-back meetings, early start, no match), client with a fake fetch, timeout and
  server-down give "no events" and never block recording.
- **Size:** M on the dashboard, S to M on the recorder.
- **You test by hand:** run one curl I provide (with the token from your shell, never pasted into chat) and see your current
  meeting; the same call with no token is refused; the dashboard still renders as before.
- **App state:** the recorder is unchanged for the user until Phase 3. Safe to deploy alone.

### Phase 3: Calendar step in the GUI

- At Start (and at Import, using the file's meeting date) show a small panel: the event happening now with title,
  organizer and attendees, **Use this**, **Not on calendar**, and a list if several overlap. "Not on calendar" keeps today's
  free-text field.
- The confirmed event fills `MeetingContext` (stored in the sidecar and history entry). Attendees go into the prompt as
  names, plus the event title and a trimmed purpose line. The existing "Known attendees" wording stays.
- If the dashboard is unreachable the panel says so and falls back to the free-text field in under 2 seconds. Recording
  never waits for it.
- **Files:** `meeting_gui.py` (panel), `context.py`, `summarize.py` (`build_prompt` takes the context), `profiles.py`
  (context block in the two prompts), `tests/`.
- **Tests:** `build_prompt` with and without an event (the unknown-attendees wording still appears when there is none);
  free text merged with calendar names (dedupe by name); purpose trimming strips links and dial-in numbers; sidecar and
  history carry the event.
- **Size:** M.
- **You test by hand:** Start during a real meeting and see it offered; Start with no event; unplug the network and Start;
  Import an old recording and see the event from that day offered; the summary names the people from the invite and the
  title "who" is the outside organization.

### Phase 4: Notebook routing, tags and the review screen

- `route.py`: rank notebooks by, in order, a past choice for the same event series, then organizer address, then domain,
  then `calendar_keywords` (title match), then `calendar_domains`, then Inbox. Hints come from `GET /api/settings`
  (cached, with a fallback to the last good copy). Past choices are saved in `settings.json`, keyed by series id,
  organizer and domain.
- `joplin.py`: `get_tags`, `tag_note`. Tags only from the existing list; "meeting" always included (see open question 3).
- GUI: a review window replaces `NotebookPicker`. It opens as soon as transcription starts, with a searchable list of the
  whole tree (sub-notebooks shown as `Parent / Child`), the guess preselected, tag chips, title and attendees editable.
  **Save** is enabled once the summary is ready; the window can stay open while the summary arrives. It is also used by
  Resume Pending and history re-summarize.
- **Files:** `route.py`, `joplin.py`, `meeting_gui.py` (review window), `store.py`, `tests/`.
- **Tests:** ranking order and ties; a deep sub-notebook is findable by typing its parent or child name; Inbox fallback when
  no notebook matches (and a missing Inbox gives no preselection); tags never invented, "meeting" always present;
  `joplin` client against a fake HTTP server (pagination, tag attach); the remembered choice wins next time.
- **Size:** L (the GTK review window is most of it).
- **You test by hand:** a meeting from a known series lands preselected in its notebook; a new client with a known domain
  lands in the right sub-notebook; an unknown meeting goes to Inbox; search finds a sub-notebook; the saved note has
  the right tags; Save before the summary is ready waits instead of failing.

### Phase 5: Mic and call on separate channels

- `recorder.py`: record the mic on the left channel and the call on the right in one stereo WAV (replace the `amerge` and
  `pan` mix at L405 with a channel map), keeping one file per meeting so sidecars and crash recovery stay as they are.
- `transcribe.py`: transcribe each channel separately with timestamps, merge by time, and label turns `Me:` and `Them:`.
  The history stores the labeled transcript with a `v` marker. Old plain transcripts still work.
- Prompt rule in the meeting profiles: lines marked `Me:` are the user's; do not attribute `Them:` lines to the user and
  do not name a person for `Them:` unless the transcript or attendees say so.
- Imported files that are mono or already mixed keep the current single-pass path.
- **Risks to settle by trying:** echo of the call into the mic if you use speakers instead of headphones (duplicate lines
  on both channels), and roughly double GPU time (two passes). A silence gate on the mic channel can drop the leakage.
- **Tests:** the merge and label logic on fixture segments (overlap, ties, an empty channel); an ffmpeg channel-map
  command builder test (no ffmpeg run); a short generated stereo fixture through the pipeline with a fake Whisper.
- **Size:** M to L. The real-audio checks are manual.
- **You test by hand:** a 2 minute test call with headphones, then with speakers; check that your lines are `Me:` and the
  summary stops crediting you with their statements; check GPU time and that crash recovery still finds the WAV.

### Later, not scheduled

Make the model a setting (it is hard-coded, and a newer model may do better on these prompts; compare with the CLI before
switching); an age cap on history; a Rust or Tauri front end against `meeting_core` through the CLI.

## 6. Cross-cutting rules

- No secrets, tokens, feed links, client names or transcript text in the repo, logs, tests or this document. Test
  fixtures use invented people and "a client".
- Core modules have no GTK, no `GLib`, no module-level side effects (logging setup and `mkdir` move behind functions).
- Sidecar, history and settings formats get a `v` field; readers accept missing or older versions.
- Each phase updates `CHANGELOG.md`, bumps `APP_VERSION`, and keeps `profiles.json` in step with `BUILTIN_PROFILES`.
- `meeting_gui_win.py` (Windows) is not touched by any phase.

## 7. Install (from Phase 1 on)

`~/Applications/MeetingGui/` is a plain folder, not a git clone, and the launcher runs `meeting_gui.py` from it. From Phase 1
the install copies `meeting_gui.py` and the new `meeting_core/` folder, after backing up both (`meeting_gui.py.v<old>.bak`
and `meeting_core.v<old>.bak`). The launch script and everything else stay untouched. Each phase hands over the exact
commands; I never run them.

## 8. Open questions

One line each, with my recommended answer.

1. Add `store.py` and `pipeline.py` to your module list (history/settings, and the job orchestration)? **Yes.** Without
   `pipeline.py` the logic in `_process` stays untestable, which is problem 8.
2. Ship the core as a `meeting_core/` folder next to `meeting_gui.py`? **Yes.** The launcher needs no change; install copies one more folder.
3. If the Joplin tag "meeting" does not exist, create it? **Yes, only that one.** Every other tag must already exist.
4. Dashboard auth for the events route: new read-only bearer token, reuse `DASHBOARD_KEY`, or a Cloudflare service token?
   **New read-only token.** `DASHBOARD_KEY` also allows writes; a service token adds Cloudflare setup for no gain on the LAN.
5. Which dashboard address does the recorder use? **The LAN `dash.` hostname**, falling back to manual entry when unreachable.
6. How to skip Reclaim habit and task blocks? **Show only events with at least one other attendee**, plus anything matching a
   `calendar_keywords` entry, and always keep "Not on calendar". I will confirm against your real feed in Phase 2.
7. What goes to the model from the invite? **Names, the email domains (they help name the organization) and the event
   title; not full email addresses, links or dial-in details.**
8. Use the invite description as the meeting purpose? **Yes, first 500 characters, with links and numbers removed.**
9. Is the Inbox notebook named exactly "Inbox"? **Look it up by title, ignoring case; with no match, preselect nothing and say so.**
10. Channel layout: one stereo WAV (mic left, call right) or two files? **One stereo WAV**, so sidecars, recovery and import stay simple.
11. Accept about double GPU time for per-channel transcription? **Yes for now**; revisit after measuring.
12. Migrate old history entries and sidecars? **No.** Readers tolerate old shapes; new fields appear only on new entries.
13. Editable meeting date in the import dialog? **Yes**, defaulting to the file's own date.
14. Add the meeting-recorder tests to the repo's `check.sh` in Phase 1 (currently it skips this app)? **Yes**, pytest only; I
    need your OK because `check.sh` is outside this app's folder.
15. If the title guard rejects a title that names you, fall back to the timestamp title or compose one from the calendar
    event? **Timestamp title in Phase 1, calendar-composed title once Phase 3 exists.**
