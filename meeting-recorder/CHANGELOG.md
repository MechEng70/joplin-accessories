# Meeting Recorder changelog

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
