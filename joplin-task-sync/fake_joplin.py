"""In-memory stand-in for the Joplin Data API, for tests only."""

import time


class FakeJoplin:
    def __init__(self):
        self.notebooks = {"nb1": {"id": "nb1", "title": "Work", "parent_id": ""}}
        self.notes: dict[str, dict] = {}
        self.writes: list[tuple[str, str]] = []   # (note_id, body) for every update_note
        self.fail_writes: set[str] = set()        # note ids whose update_note raises
        self.fail_listing = False                 # get_live_note_ids raises (a page failed)
        self.unreadable: set[str] = set()         # note ids whose get_note answers 5xx (NoteUnreadable)
        # drop(op, note_id) -> True: Joplin stops answering at that call (JoplinUnreachable).
        # op is get_note, get_all_notes, get_live_note_ids, update_note, delete_note, search.
        self.drop = None
        self.write_answers_no_time = False         # update_note answers without updated_time
        self.reads: list[str] = []                 # note ids read one by one (get_note)
        self._next = 0

    # -- test helpers -------------------------------------------------------
    def _new_id(self) -> str:
        """32 hex characters, like Joplin's ids (roll-up links match on that form)."""
        self._next += 1
        return f"{self._next:032x}"

    def add_notebook(self, title: str, parent_id: str = "") -> str:
        nb = self._new_id()
        self.notebooks[nb] = {"id": nb, "title": title, "parent_id": parent_id}
        return nb

    def add(self, title: str, body: str, parent_id: str = "nb1") -> str:
        nid = self._new_id()
        self.notes[nid] = {"id": nid, "title": title, "body": body,
                           "parent_id": parent_id, "updated_time": self._now()}
        return nid

    def edit(self, nid: str, body: str) -> None:
        """A user edit: newer than any run that already happened."""
        self.notes[nid]["body"] = body
        # Strictly newer than the note's last time: two real edits never share a millisecond.
        self.notes[nid]["updated_time"] = max(self._now() + 1000, self.notes[nid]["updated_time"] + 1)

    def body(self, nid: str) -> str:
        return self.notes[nid]["body"]

    def arrive_late(self, nid: str, body: str, minutes_ago: int = 60) -> None:
        """A desktop edit that reaches headless Joplin after a pass: Joplin sync keeps the
        desktop's edit time, so updated_time is older than the last run."""
        self.notes[nid]["body"] = body
        self.notes[nid]["updated_time"] = self._now() - minutes_ago * 60_000

    def add_late(self, title: str, body: str, parent_id: str = "nb1", minutes_ago: int = 60) -> str:
        nid = self.add(title, body, parent_id)
        self.notes[nid]["updated_time"] = self._now() - minutes_ago * 60_000
        return nid

    def by_title(self, title: str, parent_id: str = None) -> str:
        return next(n["id"] for n in self.notes.values() if n["title"] == title
                    and (parent_id is None or n["parent_id"] == parent_id))

    def find(self, title: str, parent_id: str):
        """The note with this title directly in this notebook, or None."""
        return next((n["id"] for n in self.notes.values()
                     if n["title"] == title and n["parent_id"] == parent_id), None)

    def written_ids(self) -> set[str]:
        return {nid for nid, _ in self.writes}

    def trash(self, nid: str) -> None:
        """Joplin's trash: the note stays readable by id with deleted_time set, and drops out of
        the notes listing. updated_time is left alone (a restore must not need a sweep)."""
        self.notes[nid]["deleted_time"] = self._now()

    def restore(self, nid: str) -> None:
        self.notes[nid]["deleted_time"] = 0

    def _live(self) -> list[dict]:
        return [n for n in self.notes.values() if not n.get("deleted_time")]

    @staticmethod
    def _now() -> int:
        return int(time.time() * 1000)

    def _maybe_drop(self, op: str, nid: str = "") -> None:
        if self.drop is not None and self.drop(op, nid):
            from joplin_task_sync import JoplinUnreachable
            raise JoplinUnreachable(f"{op}: ConnectionError (test)")

    # -- JoplinClient surface ----------------------------------------------
    def ping(self) -> bool:
        return True

    def get_note(self, nid: str) -> dict:
        from joplin_task_sync import NoteNotFound, NoteUnreadable
        self._maybe_drop("get_note", nid)
        self.reads.append(nid)
        if nid in self.unreadable:
            raise NoteUnreadable(f"{nid}: HTTP 500 (test)")
        if nid not in self.notes:
            raise NoteNotFound(nid)
        return {"deleted_time": 0, **self.notes[nid]}

    def get_live_notes(self) -> dict[str, int]:
        self._maybe_drop("get_live_note_ids")
        if self.fail_listing:
            raise ConnectionError("notes listing failed on page 2")
        return {n["id"]: n["updated_time"] for n in self._live()}

    def get_live_note_ids(self) -> set[str]:
        return set(self.get_live_notes())

    def update_note(self, nid: str, body: str):
        self._maybe_drop("update_note", nid)
        if nid in self.fail_writes:
            raise ConnectionError(f"write to {nid} failed")
        self.writes.append((nid, body))
        self.notes[nid]["body"] = body
        self.notes[nid]["updated_time"] = self._now()
        return None if self.write_answers_no_time else self.notes[nid]["updated_time"]

    def create_note(self, title: str, body: str, parent_id: str) -> dict:
        nid = self.add(title, body, parent_id)
        return dict(self.notes[nid])

    def get_all_notebooks(self) -> list[dict]:
        return [dict(nb) for nb in self.notebooks.values()]

    def get_all_notes(self, since_ms=None) -> list[dict]:
        self._maybe_drop("get_all_notes")
        notes = sorted(self._live(), key=lambda n: n["updated_time"], reverse=True)
        if since_ms is not None:
            notes = [n for n in notes if n["updated_time"] > since_ms]
        return [dict(n) for n in notes]

    def search_notes_by_title(self, title: str) -> list[dict]:
        self._maybe_drop("search")
        # Includes trashed notes, with deleted_time: callers must filter.
        return [{"deleted_time": 0, **n} for n in self.notes.values() if n["title"] == title]

    def delete_note(self, nid: str) -> None:
        self._maybe_drop("delete_note", nid)
        self.notes.pop(nid, None)
