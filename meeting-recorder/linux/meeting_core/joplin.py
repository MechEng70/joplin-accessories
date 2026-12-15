"""meeting_core.joplin: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import requests
from meeting_core.config import CONFIG


# Joplin API
def get_notebooks() -> list[dict]:
    notebooks, page = [], 1
    while True:
        resp = requests.get(
            f"{CONFIG['joplin_host']}/folders",
            params={"token": CONFIG["joplin_token"], "fields": "id,title,parent_id", "limit": 100, "page": page},
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
        notebooks.extend(data.get("items", []))
        if not data.get("has_more", False):
            break
        page += 1
    return notebooks

def create_joplin_note(title: str, body: str, notebook_id: str) -> str:
    resp = requests.post(
        f"{CONFIG['joplin_host']}/notes",
        params={"token": CONFIG["joplin_token"]},
        json={"title": title, "body": body, "parent_id": notebook_id},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()["id"]

def joplin_is_reachable() -> bool:
    try:
        requests.get(f"{CONFIG['joplin_host']}/ping", params={"token": CONFIG["joplin_token"]}, timeout=3).raise_for_status()
        return True
    except Exception:
        return False


# ── Reading and retitling notes (Phase 1.5) ─────────────────────────────────

def _params(**extra) -> dict:
    return {"token": CONFIG["joplin_token"], **extra}


def list_notes(page_limit: int = 100):
    """
    Yield every note as a dict with id, title, parent_id and created_time (no bodies), newest
    first, one request per page. Callers can stop early.
    """
    page = 1
    while True:
        resp = requests.get(
            f"{CONFIG['joplin_host']}/notes",
            params=_params(fields="id,title,parent_id,created_time", order_by="created_time",
                           order_dir="DESC", limit=page_limit, page=page),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        yield from data.get("items", [])
        if not data.get("has_more", False):
            return
        page += 1


def get_note(note_id: str, fields: str = "id,title,body,parent_id,created_time") -> dict:
    resp = requests.get(f"{CONFIG['joplin_host']}/notes/{note_id}", params=_params(fields=fields), timeout=10)
    resp.raise_for_status()
    return resp.json()


def update_note_title(note_id: str, title: str) -> None:
    """Change a note's title and nothing else: the request body carries only {"title": ...}."""
    resp = requests.put(f"{CONFIG['joplin_host']}/notes/{note_id}", params=_params(),
                        json={"title": title}, timeout=10)
    resp.raise_for_status()


def folder_chain(notebooks: list[dict], folder_id: str) -> list[str]:
    """Notebook titles from the top-level notebook down to this one; [] when the id is unknown."""
    by_id = {nb["id"]: nb for nb in notebooks}
    parts, seen = [], set()
    while folder_id in by_id and folder_id not in seen:
        seen.add(folder_id)
        parts.append(by_id[folder_id]["title"])
        folder_id = by_id[folder_id].get("parent_id") or ""
    return list(reversed(parts))


def folder_path(notebooks: list[dict], folder_id: str) -> str:
    """'Parent / Child' for a notebook id, or '' when unknown."""
    return " / ".join(folder_chain(notebooks, folder_id))


def find_notebook(notebooks: list[dict], wanted: str) -> dict | None:
    """A notebook by id, or by its full 'Parent / Child' path (case-insensitive), or None."""
    wanted_l = wanted.strip().lower()
    for nb in notebooks:
        if nb["id"] == wanted.strip() or folder_path(notebooks, nb["id"]).lower() == wanted_l:
            return nb
    return None
