"""In-memory stand-in for the Joplin Data API, for tests only."""

import time


class FakeJoplin:
    def __init__(self):
        self.notebooks = {"nb1": {"id": "nb1", "title": "Work", "parent_id": ""}}
        self.notes: dict[str, dict] = {}
        self.writes: list[tuple[str, str]] = []   # (note_id, body) for every update_note
        self.fail_writes: set[str] = set()        # note ids whose update_note raises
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
        self.notes[nid]["updated_time"] = self._now() + 1000

    def body(self, nid: str) -> str:
        return self.notes[nid]["body"]

    def by_title(self, title: str, parent_id: str = None) -> str:
        return next(n["id"] for n in self.notes.values() if n["title"] == title
                    and (parent_id is None or n["parent_id"] == parent_id))

    def find(self, title: str, parent_id: str):
        """The note with this title directly in this notebook, or None."""
        return next((n["id"] for n in self.notes.values()
                     if n["title"] == title and n["parent_id"] == parent_id), None)

    def written_ids(self) -> set[str]:
        return {nid for nid, _ in self.writes}

    @staticmethod
    def _now() -> int:
        return int(time.time() * 1000)

    # -- JoplinClient surface ----------------------------------------------
    def ping(self) -> bool:
        return True

    def get_note(self, nid: str) -> dict:
        if nid not in self.notes:
            raise KeyError(nid)
        return dict(self.notes[nid])

    def update_note(self, nid: str, body: str) -> None:
        if nid in self.fail_writes:
            raise ConnectionError(f"write to {nid} failed")
        self.writes.append((nid, body))
        self.notes[nid]["body"] = body
        self.notes[nid]["updated_time"] = self._now()

    def create_note(self, title: str, body: str, parent_id: str) -> dict:
        nid = self.add(title, body, parent_id)
        return dict(self.notes[nid])

    def get_all_notebooks(self) -> list[dict]:
        return [dict(nb) for nb in self.notebooks.values()]

    def get_all_notes(self, since_ms=None) -> list[dict]:
        notes = sorted(self.notes.values(), key=lambda n: n["updated_time"], reverse=True)
        if since_ms is not None:
            notes = [n for n in notes if n["updated_time"] > since_ms]
        return [dict(n) for n in notes]

    def search_notes_by_title(self, title: str) -> list[dict]:
        return [dict(n) for n in self.notes.values() if n["title"] == title]

    def delete_note(self, nid: str) -> None:
        self.notes.pop(nid, None)
