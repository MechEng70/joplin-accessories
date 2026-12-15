"""meeting_core.cli against a fake Joplin and a stubbed title model. All names and text are made up."""
import datetime
import json
import os
import stat
import sys
import types

import pytest

from meeting_core import cli, joplin, store, summarize


def ms(day):
    return datetime.datetime(2026, 11, day, 12, 0).timestamp() * 1000


class Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


class FakeJoplin:
    def __init__(self):
        self.notebooks = [
            {"id": "nb1", "title": "Clients", "parent_id": ""},
            {"id": "nb2", "title": "Acme", "parent_id": "nb1"},
            {"id": "nb3", "title": "Inbox", "parent_id": ""},
            {"id": "nb4", "title": "BeeKeeping", "parent_id": ""},
            {"id": "nb5", "title": "Hive notes", "parent_id": "nb4"},
            {"id": "nb6", "title": "Personal", "parent_id": ""},
        ]
        self.notes = {}
        self.writes = []          # (method, note id or None, json)
        self.page_size = 2

    def add(self, nid, title, day, body="**Date:** 2026-11-03\n\n## Summary\nMade up notes.\n", parent="nb2"):
        self.notes[nid] = {"id": nid, "title": title, "body": body, "parent_id": parent, "created_time": ms(day)}

    def install(self, monkeypatch):
        monkeypatch.setattr(joplin.requests, "get", self.get)
        monkeypatch.setattr(joplin.requests, "put", self.put)
        monkeypatch.setattr(joplin.requests, "post", self.post)
        return self

    def get(self, url, params=None, timeout=None):
        path = url.split("41184", 1)[1]
        if path == "/folders":
            return Resp({"items": self.notebooks, "has_more": False})
        if path == "/notes":
            ordered = sorted(self.notes.values(), key=lambda n: -n["created_time"])
            p, size = params["page"], self.page_size
            chunk = ordered[(p - 1) * size: p * size]
            items = [{k: n[k] for k in ("id", "title", "parent_id", "created_time")} for n in chunk]
            return Resp({"items": items, "has_more": p * size < len(ordered)})
        note = self.notes[path.rsplit("/", 1)[1]]
        return Resp({k: note[k] for k in params["fields"].split(",")})

    def put(self, url, params=None, json=None, timeout=None):
        nid = url.rsplit("/", 1)[1]
        self.writes.append(("PUT", nid, json))
        self.notes[nid].update(json)
        return Resp({})

    def post(self, url, params=None, json=None, timeout=None):
        self.writes.append(("POST", None, json))
        return Resp({"id": "new1"})


@pytest.fixture
def jop(monkeypatch):
    j = FakeJoplin().install(monkeypatch)
    j.add("n1", "Meeting Notes - 2026-11-03 09:00", 3)
    j.add("n2", "Meeting Notes - 2026-11-04 10:30", 4, parent="nb1")
    j.add("n3", "Quarterly plan", 5)                              # not an old title
    j.add("n4", "Meeting Notes - 2026-11-06 14:00", 6, body="no date line here\n")
    j.add("n5", "Meeting Notes - 2026-11-07 14:00 (copy)", 7)     # not exactly the old pattern
    j.add("n6", "2026-11-08 - Acme - Already titled", 8)
    j.add("n7", "Meeting Notes - 2026-13-45 08:00", 2, body="no date line here\n")   # no usable date anywhere
    return j


@pytest.fixture
def model(monkeypatch):
    """A stub for the title model. model.titles maps note body marker to the reply; calls are counted."""
    class M:
        calls = []
        reply = staticmethod(lambda body, date: f"{date} - Acme - Test topic")

    def propose(body, date, parts=(), generics=()):
        M.calls.append(date)
        M.parts.append(list(parts))
        return M.reply(body, date)

    M.calls = []
    M.parts = []
    monkeypatch.setattr(summarize, "propose_title", propose)
    return M


def run(argv, answers=()):
    lines, answers = [], list(answers)
    code = cli.main(argv, out=lines.append, input_fn=lambda prompt: answers.pop(0))
    return code, "\n".join(lines)


# finding notes
def test_only_exact_old_titles_are_found_newest_first(jop, model):
    code, text = run(["reprocess", "--retitle"])
    assert code == 0
    assert text.index("Meeting Notes - 2026-11-06 14:00") < text.index("Meeting Notes - 2026-11-04 10:30") < text.index("Meeting Notes - 2026-11-03 09:00")
    assert "Quarterly plan" not in text and "(copy)" not in text and "Already titled" not in text


def test_limit_since_and_notebook_narrow_the_list(jop, model):
    _, text = run(["reprocess", "--retitle", "--limit", "1"])
    assert "Found 1 note" in text and "2026-11-06 14:00" in text
    _, text = run(["reprocess", "--retitle", "--since", "2026-11-04"])
    assert "Found 2 note" in text and "2026-11-03 09:00" not in text
    _, text = run(["reprocess", "--retitle", "--notebook", "clients / acme"])
    assert "Found 3 note" in text and "2026-11-03 09:00" in text and "2026-11-04 10:30" not in text


def test_paging_through_many_notes(jop, model):
    for i in range(10, 25):
        jop.add(f"x{i}", f"Meeting Notes - 2026-11-{i} 08:00", i if i < 28 else 28)
    jop.page_size = 3
    _, text = run(["reprocess", "--retitle", "--limit", "50"])
    assert "Found 19 note" in text


# dry run
def test_dry_run_prints_old_new_and_notebook_and_writes_nothing_to_joplin(jop, model, tmp_path):
    code, text = run(["reprocess", "--retitle"])
    assert "1. Meeting Notes - 2026-11-06 14:00" in text
    assert "-> 2026-11-03 - Acme - Test topic" in text          # date from the body's Date line
    assert "in Clients / Acme" in text and "in Clients\n" in text
    assert "no proposal: no meeting date found" in text         # n7: no Date line and a title date that is not a date
    assert jop.writes == []
    assert "Nothing in Joplin was changed" in text


def test_the_old_title_date_is_the_fallback_when_the_body_has_none(jop, model):
    run(["reprocess", "--retitle", "--limit", "1"])
    assert model.calls == ["2026-11-06"]


def test_dry_run_saves_a_private_proposal_file(jop, model):
    run(["reprocess", "--retitle"])
    (f,) = list(cli.retitle_dir().glob("proposal-*.json"))
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(f.parent).st_mode) == 0o700
    data = json.loads(f.read_text(encoding="utf-8"))
    assert {e["old_title"] for e in data} == {"Meeting Notes - 2026-11-03 09:00", "Meeting Notes - 2026-11-04 10:30",
                                              "Meeting Notes - 2026-11-06 14:00", "Meeting Notes - 2026-13-45 08:00"}
    assert all(set(e) == {"id", "old_title", "new_title", "notebook"} for e in data)


def test_a_title_naming_the_user_or_malformed_gets_no_proposal(jop, model):
    replies = iter(["2026-11-03 - Jason Glithero - Chat", "just prose", "2026-11-03 - Acme - Fine"])
    model.reply = staticmethod(lambda body, date: next(replies))
    _, text = run(["reprocess", "--retitle"])
    assert text.count("no proposal: the model's title did not pass the title rules") == 2
    assert "-> 2026-11-03 - Acme - Fine" in text


def test_an_api_error_on_one_note_does_not_stop_the_list(jop, model):
    def flaky(body, date):
        if date == "2026-11-03":                       # n1 and n2 (their bodies say 2026-11-03)
            raise RuntimeError("api down")
        return f"{date} - Acme - Topic here"

    model.reply = staticmethod(flaky)
    _, text = run(["reprocess", "--retitle"])
    assert "no proposal: error: RuntimeError" in text and "-> 2026-11-06 - Acme - Topic here" in text


def test_no_old_notes_makes_no_api_calls(jop, model):
    for n in ("n1", "n2", "n4", "n7"):
        del jop.notes[n]
    _, text = run(["reprocess", "--retitle"])
    assert "No notes with an old" in text and model.calls == []


def test_reprocess_needs_retitle_and_sane_options(jop, model):
    assert run(["reprocess"])[0] == 2
    assert run(["reprocess", "--retitle", "--since", "tomorrow"])[0] == 2
    assert run(["reprocess", "--retitle", "--limit", "0"])[0] == 2
    assert run(["reprocess", "--retitle", "--apply", "a", "--undo", "b"])[0] == 2
    assert jop.writes == []


# apply
def make_proposal(jop, model):
    run(["reprocess", "--retitle"])
    (f,) = list(cli.retitle_dir().glob("proposal-*.json"))
    return f


def test_apply_without_typing_yes_changes_nothing(jop, model):
    f = make_proposal(jop, model)
    code, text = run(["reprocess", "--retitle", "--apply", str(f)], answers=["no"])
    assert "Cancelled" in text and jop.writes == []


def test_apply_sends_only_the_title_field_and_never_a_body(jop, model):
    f = make_proposal(jop, model)
    bodies = {k: v["body"] for k, v in jop.notes.items()}
    parents = {k: v["parent_id"] for k, v in jop.notes.items()}
    code, text = run(["reprocess", "--retitle", "--apply", str(f)], answers=["yes"])
    assert code == 0 and "Retitled 3" in text
    assert jop.writes and all(m == "PUT" and set(j) == {"title"} for m, _, j in jop.writes)
    assert {k: v["body"] for k, v in jop.notes.items()} == bodies          # bodies untouched
    assert {k: v["parent_id"] for k, v in jop.notes.items()} == parents    # notebooks untouched
    assert jop.notes["n1"]["title"] == "2026-11-03 - Acme - Test topic"
    assert jop.notes["n4"]["title"] == "2026-11-06 - Acme - Test topic"    # title date used: its body has no Date line
    assert jop.notes["n7"]["title"] == "Meeting Notes - 2026-13-45 08:00"   # no proposal: left alone
    assert jop.notes["n3"]["title"] == "Quarterly plan"


def test_apply_skips_a_note_renamed_since_the_dry_run(jop, model):
    f = make_proposal(jop, model)
    jop.notes["n1"]["title"] = "My own title"
    _, text = run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert "skipped (title changed" in text
    assert jop.notes["n1"]["title"] == "My own title"
    assert sorted(w[1] for w in jop.writes) == ["n2", "n4"]


def test_apply_ignores_entries_for_notes_that_never_had_an_old_title(jop, model):
    f = make_proposal(jop, model)
    data = json.loads(f.read_text(encoding="utf-8"))
    data.append({"id": "n3", "old_title": "Quarterly plan", "new_title": "2026-11-03 - Acme - Hijack", "notebook": ""})
    data.append({"id": "n6", "old_title": "Meeting Notes - 2026-11-08 08:00", "new_title": "bad\\nline", "notebook": ""})
    f.write_text(json.dumps(data), encoding="utf-8")
    run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert jop.notes["n3"]["title"] == "Quarterly plan"
    assert all(w[1] != "n3" for w in jop.writes)


def test_apply_refuses_an_edited_title_that_names_the_user(jop, model):
    f = make_proposal(jop, model)
    data = json.loads(f.read_text(encoding="utf-8"))
    data[0]["new_title"] = "2026-11-03 - Jason - Chat"
    f.write_text(json.dumps(data), encoding="utf-8")
    run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert all(w[1] != data[0]["id"] for w in jop.writes)


def test_a_deleted_line_in_the_proposal_skips_that_note(jop, model):
    f = make_proposal(jop, model)
    data = [e for e in json.loads(f.read_text(encoding="utf-8")) if e["id"] != "n1"]
    f.write_text(json.dumps(data), encoding="utf-8")
    run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert jop.notes["n1"]["title"] == "Meeting Notes - 2026-11-03 09:00"


def test_a_bad_proposal_file_is_reported(jop, model, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    code, text = run(["reprocess", "--retitle", "--apply", str(bad), "--yes"])
    assert code == 1 and "Could not read" in text and jop.writes == []


# undo
def test_undo_restores_old_titles_and_skips_renamed_notes(jop, model):
    f = make_proposal(jop, model)
    _, text = run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    (undo,) = list(cli.retitle_dir().glob("undo-*.json"))
    assert stat.S_IMODE(os.stat(undo).st_mode) == 0o600
    jop.notes["n2"]["title"] = "Renamed by hand"
    jop.writes.clear()
    code, text = run(["reprocess", "--retitle", "--undo", str(undo), "--yes"])
    assert code == 0 and "Restored 2; skipped 1" in text
    assert jop.notes["n1"]["title"] == "Meeting Notes - 2026-11-03 09:00"
    assert jop.notes["n2"]["title"] == "Renamed by hand"
    assert all(set(j) == {"title"} for _, _, j in jop.writes)


# summarize command
@pytest.fixture
def fake_anthropic(monkeypatch):
    calls = []
    reply = {"text": "TITLE: 2026-11-03 - Acme - Test topic\n\n**Date:** 2026-11-03\n\n**Attendees:**\n- Dana\n\n## Action Items\nNone\n\n## Open Questions\n- q\n"}

    class Client:
        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=lambda **kw: (calls.append(kw), types.SimpleNamespace(
                content=[types.SimpleNamespace(text=reply["text"])]))[1])

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    return types.SimpleNamespace(calls=calls, reply=reply)


def test_summarize_is_a_dry_run_and_uses_the_entry_date_and_attendees(jop, fake_anthropic):
    store.append_history_entry("recording_20261103_090000.wav", "made up transcript", "2026-11-03T09:00:00", "Dana Lee")
    code, text = run(["summarize"])
    assert code == 0 and "TITLE: 2026-11-03 - Acme - Test topic" in text
    assert "attendees: Dana Lee" in text and "meeting date 2026-11-03" in text
    assert "action items check: ok" in text and "dry run: nothing was written to Joplin" in text
    prompt = fake_anthropic.calls[0]["messages"][0]["content"]
    assert "Known attendees" in prompt and "Dana Lee" in prompt and "The meeting date is 2026-11-03" in prompt
    assert jop.writes == []


def test_summarize_parts_and_overrides(jop, fake_anthropic):
    store.append_history_entry("a.wav", "t")
    _, text = run(["summarize", "--parts", "title,actions", "--attendees", "", "--meeting-date", "2026-10-01"])
    assert "TITLE: " in text and "## Action Items\nNone" in text and "Open Questions" not in text
    assert "The meeting date is 2026-10-01" in fake_anthropic.calls[0]["messages"][0]["content"]
    assert "Attendees are unknown" in fake_anthropic.calls[0]["messages"][0]["content"]


def test_summarize_shows_the_fallback_when_the_reply_has_no_title(jop, fake_anthropic):
    fake_anthropic.reply["text"] = "I cannot produce notes."
    store.append_history_entry("recording_20261103_090000.wav", "t")
    _, text = run(["summarize", "--parts", "title"])
    assert "Meeting Notes - 2026-11-03 09:00   (fallback" in text


def test_summarize_save_files_the_note_in_the_named_notebook(jop, fake_anthropic):
    store.append_history_entry("a.wav", "t")
    code, text = run(["summarize", "--save", "--notebook", "clients / acme"])
    assert code == 0 and "Saved to notebook" in text
    (w,) = jop.writes
    assert w[0] == "POST" and w[2]["parent_id"] == "nb2" and w[2]["title"] == "2026-11-03 - Acme - Test topic"
    assert run(["summarize", "--save"])[0] == 2
    assert run(["summarize", "--save", "--notebook", "Nope"])[0] == 1


def test_summarize_with_an_empty_history_or_bad_index(jop, fake_anthropic):
    assert run(["summarize"])[0] == 1
    store.append_history_entry("a.wav", "t")
    assert run(["summarize", "--history", "5"])[0] == 1
    assert run(["summarize", "--profile", "nope"])[0] == 2


# propose_title itself
def test_propose_title_validates_the_model_reply(monkeypatch):
    class Client:
        reply = "TITLE: 2026-11-03 - Acme - Test topic"
        seen = {}

        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=self._c)

        def _c(self, **kw):
            Client.seen = kw
            return types.SimpleNamespace(content=[types.SimpleNamespace(text=Client.reply)])

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    assert summarize.propose_title("x" * 20000, "2026-11-03") == "2026-11-03 - Acme - Test topic"
    prompt = Client.seen["messages"][0]["content"]
    assert len(prompt) < 8000 and "Use 2026-11-03 as the date" in prompt and Client.seen["max_tokens"] == 100
    Client.reply = "Sure! Here is a title."
    assert summarize.propose_title("x", "2026-11-03") is None
    Client.reply = "TITLE: 2026-11-03 - Jason Glithero - Chat"
    assert summarize.propose_title("x", "2026-11-03") is None


def test_note_meeting_date():
    assert summarize.note_meeting_date("**Date:** 2026-11-03\nx", "Meeting Notes - 2026-12-01 10:00") == "2026-11-03"
    assert summarize.note_meeting_date("no date", "Meeting Notes - 2026-12-01 10:00") == "2026-12-01"
    assert summarize.note_meeting_date("**Date:** 2026-13-45", "Meeting Notes - 2026-12-01 10:00") == "2026-12-01"
    assert summarize.note_meeting_date("no date", "Quarterly plan") is None


# exclusions
def add_excluded(jop):
    jop.add("e1", "Meeting Notes - 2026-11-09 08:00", 9, parent="nb4")
    jop.add("e2", "Meeting Notes - 2026-11-10 08:00", 10, parent="nb5")      # sub-notebook of BeeKeeping
    jop.add("e3", "Meeting Notes - 2026-11-11 08:00", 11, parent="nb6")


def test_notes_in_excluded_notebooks_and_their_sub_notebooks_are_never_proposed(jop, model):
    add_excluded(jop)
    code, text = run(["reprocess", "--retitle"])
    assert "Skipped 3 note(s) in excluded notebooks (beekeeping, personal)" in text
    assert "2026-11-09 08:00" not in text.split("\n\n", 1)[1] and "2026-11-10 08:00" not in text.split("\n\n", 1)[1]
    assert len(model.calls) == 3          # n1, n2, n4 (n7 has no usable date); none of the excluded notes
    (f,) = list(cli.retitle_dir().glob("proposal-*.json"))
    assert not {"e1", "e2", "e3"} & {e["id"] for e in json.loads(f.read_text(encoding="utf-8"))}


def test_excluded_notes_do_not_count_toward_the_limit(jop, model):
    add_excluded(jop)
    _, text = run(["reprocess", "--retitle", "--limit", "2"])
    assert "Found 2 note(s)" in text


def test_exclude_option_adds_to_the_list(jop, model):
    _, text = run(["reprocess", "--retitle", "--exclude", "clients"])
    assert "Skipped 4 note(s)" in text and "No notes with an old" in text      # every old note is under Clients
    assert model.calls == []


def test_settings_json_list_replaces_the_default(jop, model):
    add_excluded(jop)
    store.update_settings(retitle_exclude_notebooks=["Personal"])
    _, text = run(["reprocess", "--retitle"])
    assert "Skipped 1 note(s) in excluded notebooks (personal)" in text and "Found 6 note(s)" in text


def test_settings_default_and_bad_values(jop):
    assert store.get_retitle_excludes() == ["Beekeeping", "Personal"]
    store.update_settings(retitle_exclude_notebooks="Personal")
    assert store.get_retitle_excludes() == ["Beekeeping", "Personal"]   # not a list: default
    store.update_settings(retitle_exclude_notebooks=[])
    assert store.get_retitle_excludes() == []


def test_apply_refuses_an_entry_whose_note_is_now_in_an_excluded_notebook(jop, model):
    f = make_proposal(jop, model)
    jop.notes["n1"]["parent_id"] = "nb5"                              # moved into BeeKeeping / Hive notes since
    _, text = run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert "refused (note is in an excluded notebook)" in text and "refused (excluded notebook) 1" in text
    assert jop.notes["n1"]["title"] == "Meeting Notes - 2026-11-03 09:00"
    assert all(w[1] != "n1" for w in jop.writes)


def test_apply_refuses_a_hand_added_entry_in_an_excluded_notebook(jop, model):
    add_excluded(jop)
    f = make_proposal(jop, model)
    data = json.loads(f.read_text(encoding="utf-8"))
    data.append({"id": "e1", "old_title": "Meeting Notes - 2026-11-09 08:00", "new_title": "2026-11-09 - Acme - Hive check", "notebook": "BeeKeeping"})
    f.write_text(json.dumps(data), encoding="utf-8")
    run(["reprocess", "--retitle", "--apply", str(f), "--yes"])
    assert jop.notes["e1"]["title"] == "Meeting Notes - 2026-11-09 08:00"


# notebook path as a hint for the who
GENERIC = ["00 - fractional MedTech", "01 Active Engagements", "Random Engagements", "Inbox"]


def test_path_hint_names_the_most_specific_meaningful_part():
    p = summarize.build_retitle_prompt("made up note", "2026-11-03",
                                       ["00 - fractional MedTech", "01 Active Engagements", "OrthoPreserve"], GENERIC)
    assert "This note is filed in OrthoPreserve." in p
    assert "most specific meaningful part of that path as the who" in p
    assert "Use Unknown only when neither the note nor the path names one" in p
    assert "Never use a generic container name" in p and "'01 Active Engagements'" in p
    assert "Never put the user, Jason Glithero, in <who>" in p           # the guard stays


def test_path_hint_drops_generic_containers_and_is_omitted_when_nothing_is_left():
    p = summarize.build_retitle_prompt("n", "2026-11-03", ["Inbox"], GENERIC)
    assert "This note is filed in" not in p
    p = summarize.build_retitle_prompt("n", "2026-11-03", ["random engagements", "Acme", "Phase 2"], GENERIC)
    assert "filed in Acme / Phase 2." in p


def test_a_generic_container_as_the_who_is_rejected(monkeypatch):
    class Client:
        reply = "TITLE: 2026-11-03 - 01 Active Engagements - Weekly sync"

        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=lambda **kw: types.SimpleNamespace(
                content=[types.SimpleNamespace(text=Client.reply)]))

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    assert summarize.propose_title("n", "2026-11-03", ["01 Active Engagements"], GENERIC) is None
    Client.reply = "TITLE: 2026-11-03 - Jason - Weekly sync"
    assert summarize.propose_title("n", "2026-11-03", ["Acme"], GENERIC) is None


def test_who_comes_from_the_path_for_a_note_that_names_nobody(jop, monkeypatch):
    """Whole path: fake Joplin, stub model that follows the hint the way the prompt asks."""
    import re
    seen = {}

    class Client:
        def __init__(self, api_key):
            self.messages = types.SimpleNamespace(create=self._c)

        def _c(self, **kw):
            prompt = kw["messages"][0]["content"]
            seen["prompt"] = prompt
            m = re.search(r"filed in (.*?)\.", prompt)
            who = m.group(1).split(" / ")[-1] if m else "Unknown"
            return types.SimpleNamespace(content=[types.SimpleNamespace(text=f"TITLE: 2026-11-03 - {who} - Weekly sync")])

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    jop.notebooks += [{"id": "g1", "title": "01 Active Engagements", "parent_id": ""},
                      {"id": "g2", "title": "OrthoPreserve", "parent_id": "g1"}]
    jop.notes.clear()
    jop.add("p1", "Meeting Notes - 2026-11-03 09:00", 3, parent="g2")
    _, text = run(["reprocess", "--retitle"])
    assert "-> 2026-11-03 - OrthoPreserve - Weekly sync" in text
    assert "filed in OrthoPreserve." in seen["prompt"] and "filed in 01 Active" not in seen["prompt"]
