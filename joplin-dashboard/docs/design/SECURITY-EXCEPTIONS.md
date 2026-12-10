# Security exceptions

Open high or critical scanner findings that were reviewed and accepted, with the reason. Re-check each entry when the
code it names changes.

## Snyk Code: Path Traversal in `api_background_file` (HIGH, false positive)

- **Finding:** `addb6b7d-b670-4d88-b07e-866987c67024`, `joplin_dashboard.py`, route `GET /api/themes/bg/<name>`
  ("unsanitized input from an HTTP parameter flows into path concatenation").
- **Why it is safe:** the file is read only when `name` matches `themes.BG_NAME_RE`
  (`^bg-[0-9a-f]{16}\.(jpg|png|webp)$`): no `/`, `\`, `..` or other characters can pass, so the path is always a direct
  child of `THEMES_DIR`. The check runs before `is_file()` and `read_bytes()` (short-circuit `or`). Flask's
  `<name>` converter also refuses `/`. The response is served with `nosniff` and a sandbox CSP.
- **First seen:** before 2026-12-09 (present on the commit before the server sync round; recorded on 2026-12-09).
- **Revisit if:** `BG_NAME_RE` or this route changes.
