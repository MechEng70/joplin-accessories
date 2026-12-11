"""Which notebooks the dashboard shows. Pure: no Flask, no Joplin calls, no file I/O.

Visibility is set in the GUI (Settings > Notebook configuration and colors) and stored in settings.json:

- settings["notebooks"][root_id]["enabled"]       root notebooks (also hold color and label)
- settings["subnotebooks"][folder_id]["enabled"]  every notebook below a root (no color)

A task shows only when its root AND every notebook on its path are enabled.

The only hard exclusion is the root title list from the EXCLUDED_NOTEBOOKS env variable, "Trash" by default.
Those notes are never read at all. Everything else is the GUI's job.
"""

DEFAULT_EXCLUDED_NOTEBOOKS = ("Trash",)

# Sub-notebooks that start hidden the first time the dashboard sees them (root title, child title, lower case).
# The notebook itself and everything below it.
HIDDEN_BY_DEFAULT = (("personal", "health"), ("personal", "finance"))


def parse_excluded(raw):
    """Root titles from the EXCLUDED_NOTEBOOKS env value. Unset (None) means Trash only.
    Set but empty means nothing is excluded."""
    if raw is None:
        return set(DEFAULT_EXCLUDED_NOTEBOOKS)
    return {n.strip() for n in raw.split(",") if n.strip()}


def default_enabled(path_titles):
    """Whether a newly seen sub-notebook starts on. path_titles runs from the root down to the notebook."""
    low = tuple(t.strip().lower() for t in path_titles)
    return not any(low[:len(p)] == p for p in HIDDEN_BY_DEFAULT)


def reconcile_root_moves(settings, chains):
    """Move settings between settings["notebooks"] and settings["subnotebooks"] for notebooks that changed level.
    Returns True if anything changed. Run before reconcile_stale_notebooks and sync_subnotebooks.

    chains: folder id -> list of folder dicts from the root down (see folder_chains).

    - Demoted (a root entry whose notebook now has a parent): the entry leaves settings["notebooks"]. An existing
      sub entry keeps its own "enabled" (that switch already decided visibility); with no sub entry the root's
      "enabled" moves onto a new one. The root's color is kept as "former_color" (unused while it is a sub).
      calendar_keywords and calendar_domains for it stay in settings, unused.
    - Promoted (a sub entry whose notebook is now a root): it gets a root entry with its "enabled", and its
      "former_color" when it has one (otherwise get_notebooks assigns the next color). The sub entry is removed.
      An existing root entry wins.
    - Notebooks no longer in Joplin at all are left alone.
    """
    roots = settings.get("notebooks")
    if not isinstance(roots, dict):
        roots = {}
        settings["notebooks"] = roots
    subs = settings.get("subnotebooks")
    changed = False

    for rid in [r for r in roots if len(chains.get(r) or []) > 1]:
        conf = roots.pop(rid)
        conf = conf if isinstance(conf, dict) else {}
        if not isinstance(subs, dict):
            subs = {}
            settings["subnotebooks"] = subs
        sub = subs.get(rid)
        if not isinstance(sub, dict):
            sub = {}
            subs[rid] = sub
        if not isinstance(sub.get("enabled"), bool):
            sub["enabled"] = conf.get("enabled") is not False
        if "color" in conf:
            sub["former_color"] = conf["color"]
        changed = True

    if isinstance(subs, dict):
        for sid in [s for s in subs if len(chains.get(s) or []) == 1]:
            sub = subs.pop(sid)
            changed = True
            if sid in roots:
                continue
            sub = sub if isinstance(sub, dict) else {}
            conf = {"enabled": sub.get("enabled") is not False, "label": chains[sid][0]["title"]}
            if sub.get("former_color"):
                conf["color"] = sub["former_color"]
            roots[sid] = conf
    return changed


def live_ids(chains):
    """The notebooks Joplin has now: {"roots": [...], "subs": [...]}, each sorted. The Settings sheet shows only
    these, so entries settings.json keeps for deleted notebooks stay hidden."""
    roots = sorted(fid for fid, chain in chains.items() if len(chain) == 1)
    subs = sorted(fid for fid, chain in chains.items() if len(chain) > 1)
    return {"roots": roots, "subs": subs}


def sync_subnotebooks(settings, chains):
    """Make settings["subnotebooks"] hold one entry per live sub-notebook. Returns True if anything changed.

    chains: folder id -> list of folder dicts from the root down (see folder_chains).
    New sub-notebooks get default_enabled. An existing entry keeps its "enabled" flag; label, path and root
    follow Joplin. When Joplin gives a notebook a new ID (resync), an entry whose ID is gone and whose path
    matches exactly one live notebook moves onto the new ID with its flag. Other stale entries are left alone,
    like stale root entries, so a notebook that comes back keeps its setting.
    """
    subs = settings.get("subnotebooks")
    changed = False
    if not isinstance(subs, dict):
        subs = {}
        settings["subnotebooks"] = subs
        changed = True

    live = {fid: chain for fid, chain in chains.items() if len(chain) > 1}

    # Stale entries move by path onto a live ID that has no entry yet. Skip paths held by two live notebooks.
    ids_by_path, dup = {}, set()
    for fid, chain in live.items():
        p = " / ".join(f["title"] for f in chain)
        if p in ids_by_path:
            dup.add(p)
        ids_by_path[p] = fid
    for p in dup:
        ids_by_path.pop(p, None)
    for sid in [s for s in subs if s not in live]:
        conf = subs[sid]
        target = ids_by_path.get(conf.get("path") if isinstance(conf, dict) else None)
        if target and target not in subs:
            subs[target] = conf
            del subs[sid]
            changed = True

    for fid, chain in live.items():
        titles = [f["title"] for f in chain]
        want = {"label": titles[-1], "path": " / ".join(titles), "root": chain[0]["id"]}
        conf = subs.get(fid)
        if not isinstance(conf, dict):
            subs[fid] = {"enabled": default_enabled(titles), **want}
            changed = True
            continue
        if not isinstance(conf.get("enabled"), bool):
            conf["enabled"] = default_enabled(titles)
            changed = True
        for k, v in want.items():
            if conf.get(k) != v:
                conf[k] = v
                changed = True
    return changed


def enabled_folder_ids(settings, chains):
    """IDs of the live notebooks switched on, roots and sub-notebooks alike."""
    roots = settings.get("notebooks") or {}
    subs = settings.get("subnotebooks") or {}
    out = set()
    for fid, chain in chains.items():
        if not chain:
            continue
        if len(chain) == 1:
            conf = roots.get(fid)
            on = conf.get("enabled", True) if isinstance(conf, dict) else True
        else:
            conf = subs.get(fid)
            on = conf.get("enabled") if isinstance(conf, dict) and isinstance(conf.get("enabled"), bool) \
                else default_enabled([f["title"] for f in chain])
        if on is not False:
            out.add(fid)
    return out


def task_path_ids(task):
    """Notebook IDs from the root down to the task's notebook. Falls back to the root alone."""
    ids = task.get("path_ids")
    if ids is None:
        ids = [task["root_id"]] if task.get("root_id") else []
    return ids


def is_visible(task, enabled_ids):
    """A task shows when it sits in a notebook and every notebook on its path is enabled."""
    ids = task_path_ids(task)
    return bool(ids) and all(i in enabled_ids for i in ids)
