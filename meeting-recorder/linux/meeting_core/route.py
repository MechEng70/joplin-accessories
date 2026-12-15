"""meeting_core.route: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""




def build_display_tree(notebooks: list[dict]) -> list[dict]:
    by_id = {nb["id"]: nb for nb in notebooks}

    def depth(nb):
        d, cur, vis = 0, nb, set()
        while cur.get("parent_id"):
            pid = cur["parent_id"]
            if pid in vis or pid not in by_id:
                break
            vis.add(pid); cur = by_id[pid]; d += 1
        return d

    def sort_path(nb):
        parts, cur, vis = [], nb, set()
        while True:
            parts.append(cur["title"].lower())
            pid = cur.get("parent_id")
            if not pid or pid not in by_id or pid in vis:
                break
            vis.add(pid); cur = by_id[pid]
        return "/".join(reversed(parts))

    return sorted(
        [{"id": nb["id"], "title": nb["title"], "depth": depth(nb), "_sort": sort_path(nb)} for nb in notebooks],
        key=lambda x: x["_sort"],
    )
