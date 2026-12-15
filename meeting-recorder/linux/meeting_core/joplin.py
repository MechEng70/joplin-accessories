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
