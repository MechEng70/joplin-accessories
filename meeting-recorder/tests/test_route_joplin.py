from meeting_core import joplin
from meeting_core.route import build_display_tree

NOTEBOOKS = [
    {"id": "1", "title": "Zeta", "parent_id": ""},
    {"id": "2", "title": "Alpha", "parent_id": ""},
    {"id": "3", "title": "Child", "parent_id": "2"},
    {"id": "4", "title": "Grandchild", "parent_id": "3"},
    {"id": "5", "title": "Orphan", "parent_id": "missing"},
]


def test_tree_shows_sub_notebooks_sorted_by_path_with_depth():
    tree = build_display_tree(NOTEBOOKS)
    assert [(n["title"], n["depth"]) for n in tree] == [
        ("Alpha", 0), ("Child", 1), ("Grandchild", 2), ("Orphan", 0), ("Zeta", 0),
    ]


def test_tree_survives_a_parent_cycle():
    tree = build_display_tree([
        {"id": "a", "title": "A", "parent_id": "b"},
        {"id": "b", "title": "B", "parent_id": "a"},
    ])
    assert {n["id"] for n in tree} == {"a", "b"}


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def test_get_notebooks_follows_pages(monkeypatch):
    pages = {1: {"items": [{"id": "1"}], "has_more": True}, 2: {"items": [{"id": "2"}], "has_more": False}}
    monkeypatch.setattr(joplin.requests, "get", lambda url, params, timeout: _Resp(pages[params["page"]]))
    assert [n["id"] for n in joplin.get_notebooks()] == ["1", "2"]


def test_create_note_posts_title_body_parent(monkeypatch):
    seen = {}

    def fake_post(url, params, json, timeout):
        seen.update(url=url, json=json)
        return _Resp({"id": "note1"})

    monkeypatch.setattr(joplin.requests, "post", fake_post)
    assert joplin.create_joplin_note("T", "B", "nb") == "note1"
    assert seen["url"].endswith("/notes")
    assert seen["json"] == {"title": "T", "body": "B", "parent_id": "nb"}


def test_joplin_unreachable_is_false(monkeypatch):
    def boom(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(joplin.requests, "get", boom)
    assert joplin.joplin_is_reachable() is False
