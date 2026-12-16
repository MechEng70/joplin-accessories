# Meeting Recorder changelog

## 2.3 (no undated tasks)
- A checkbox now needs both an owner the speakers named and a due date:
  `- [ ] Text (Owner: Name, due: YYYY-MM-DD)`. Since v2.1 the due date was left out when none was said and an unclear
  owner became Jason, and Task Sync and the dashboard turn every checkbox into a task.
- Everything else goes under `## Proposed (needs a date or owner)` as a plain bullet: `- Text (Owner: Name or not
  stated)`. Jason is never the default owner.
- Dates come from the meeting date: the prompt carries a three-week calendar; "by Friday" is the first Friday after
  the meeting, "this week" and "next week" are that week's Friday. A date before the meeting date is not valid.
  Vague timing ("late January", "Q1") goes to Proposed with the words kept.
- Checked in code after the model replies (`meeting_core/actions.py`), not only asked for in the prompt: a checkbox
  without a stated owner (not "not stated", "Not identified", "TBD", "Speaker 2" and the like) and a real date on or
  after the meeting date moves to Proposed. No item is dropped; a section left empty says None. Runs for new
  recordings, Resume Pending, history re-summarize and `python -m meeting_core summarize`.
- Profiles: Medical Device Meeting, General Meeting, Client Call and Technology and IP Assessment (Recommended Next
  Steps). BeeKeeping - Hive Inspection is unchanged. Custom profiles are not touched: the two in use
  (BeeKeeping - Club Meeting, BeeKeeping - Learning Session) can still write checkboxes without a date.
- The notebook picker shows what the note adds, for example "4 tasks, 6 proposed", and so does the Note created
  message. The CLI prints the same line and the Proposed section with `--parts actions`.
- `action_item_problems` and `action_section_problems` now require the due date.
- New profiles made from the profile form with an Action Items or Recommended Next Steps section get the same rules
  and the code check (in form and advanced mode). Saved custom profiles are not changed.

## 2.2 (Phase 1 of docs/REDESIGN-PLAN.md)
- Core split: everything that is not a window moved verbatim into `linux/meeting_core/` (recorder, transcribe, summarize,
  profiles, joplin, store, config, notify, route). `meeting_gui.py` keeps only GTK. No behavior change. Install now
  copies the `meeting_core/` folder as well as `meeting_gui.py`.
- The Anthropic model id is now the `model` key in `settings.json`, default `claude-sonnet-4-6` (unchanged behavior).
  A blank or odd value falls back to the default.
- Fix: switching the theme rewrote `settings.json` from the theme alone; it now changes only `theme`, so other
  settings (like `model`) survive.
- Pipeline: the job logic that lived in the window (`_process`, `_resume_from_transcript`, the worker loop) moved to
  `meeting_core/pipeline.py`, which talks to the window only through a `Reporter`. Same retries, dialogs and clean-up.
  One difference: after "Save & Quit" on a persistent API error the transcript is now saved before the job ends
  (before, the dialog saved it in parallel with the job's own clean-up).
- Meeting date: the summary, the title date, due dates and the Meeting Notes fallback title now use the date of the
  meeting, not the day the summary is run. Live recordings write their start time into the sidecar. Imports use the
  file's creation tag (else its modified time) and the import dialog shows it for you to correct. History re-summarize
  and Resume Pending use the stored date (old history entries: the recording's file name, else the entry time). The
  built-in prompts say "The meeting date is" instead of "The current date is".
- Attendees now live in the sidecar (written at Stop and Import) and in new history entries, so Resume Pending and
  history re-summarize keep them. Sidecars and history entries get `v: 2`, `meeting_start`, `attendees`; old ones still
  work. Saving a failed job no longer drops these keys.
- Prompt rules (Medical Device Meeting and General Meeting):
  - The TITLE line always comes first, even for small talk, a very short recording or a non-meeting (seen: a casual
    conversation got a prose reply with no TITLE and the timestamp title). Nothing to name: `Unknown`; no clear topic:
    describe what was said ("Casual conversation").
  - The title's "who" is the main outside person or organization, or the other attendees' first names; never the
    user. A title whose "who" names Jason or Glithero is rejected and the timestamp title is used.
  - No commitment said, no action item: the section says `None`. The owner is Jason only when a commitment is clear and
    its owner is not. The Medical Device header no longer says to omit an empty Action Items section.
  - New check `action_section_problems` for a whole Action Items section (used by tests and the CLI).
- Command line: `python -m meeting_core summarize` (summary step on a stored transcript, dry run unless `--save`) and
  `python -m meeting_core reprocess --retitle` (run from the folder that holds `meeting_core`). The retitle dry run
  lists old "Meeting Notes - <timestamp>" notes with a proposed new title and the notebook, changes nothing in Joplin
  and saves an editable proposal file in the data folder. `--apply FILE` (typed confirmation, or `--yes`) updates the
  title field only, skips notes renamed since, and writes an undo file; `--undo FILE` puts the old titles back.
- `reprocess --retitle` leaves some notebooks alone: notes under a top-level notebook named in `retitle_exclude_notebooks`
  in settings.json (default Beekeeping and Personal; case-insensitive, sub-notebooks included) are never proposed,
  and `--apply` refuses any entry whose note is now in one. `--exclude NOTEBOOK` (repeatable) adds to the list for one
  run. The dry run prints how many notes were skipped. The setting is read from settings.json when present; nothing
  writes it for you.
- `reprocess --retitle` passes the note's notebook path to the model as a hint for the title's who, minus generic
  containers (`retitle_generic_notebooks`, default "00 - fractional MedTech", "01 Active Engagements",
  "Random Engagements", "Inbox"). A title whose who is a generic container is rejected. Retitle only; the live
  recording flow is unchanged.
- Tests: 171 in `tests/`, run by `meeting-recorder/check.sh` (also called from the repo's `check.sh`).
- Fix: one corrupt line in `transcript_history.jsonl` no longer hides the whole history or loses it on the next
  transcript. Bad lines are skipped with a logged warning (line number only, never the text). A new transcript is
  normally just appended. The file is rewritten only to trim it past 50 entries or to drop a bad line; before that the
  current file is copied to `transcript_history.jsonl.bak` (only the last backup is kept) and the new file is swapped in
  atomically. An unreadable file is never overwritten. "Clear Transcripts" also deletes the backup.

## 2.1
- Medical Device Meeting and General Meeting: the model's first line is now
  `TITLE: YYYY-MM-DD - <main person or org> - <topic>`. It is parsed, stripped
  from the note and used as the Joplin note title. A missing or malformed line
  falls back to `Meeting Notes - <timestamp>`. Other profiles are unchanged.
- Those two prompts require action items as
  `- [ ] Text (Owner: Name, due: YYYY-MM-DD)`. No due date means no `due`.
  Owner defaults to Jason. No semicolons, "Not identified" or "TBD".
- Due-date rule: `due` is added only when the speakers named one specific day
  ("next Friday", "December 9", "the 9th"), counted from the meeting date.
  Vague timing ("late January", "Q1", "soon") stays in the item text with no
  `due`. The model must never pick a date the speakers did not say.
- New optional Attendees field on the main window (read at Stop) and the
  import dialog. Free text, not saved. Empty means the prompt says attendees
  are unknown and must not be guessed.
- Both prompts carry a fixed context line about the user.
- Known gap: Resume Pending does not carry attendees yet (they are not stored
  in the pending sidecar), so a resumed job is summarized with attendees unknown.
- Tests: `meeting-recorder/tests/` covers split_title and the action item
  format check. Run `python3 -m pytest meeting-recorder/tests`.

## 2.0
- Import of the installed app into git (it had been untracked since Oct 22).
  Adds app settings (theme), transcript history with copy and re-summarize,
  and the refreshed built-in profile list. No behavior change in the import
  commit itself.
