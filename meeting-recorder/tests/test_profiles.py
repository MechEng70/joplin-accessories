import json
from pathlib import Path

from meeting_core import profiles

MIRROR = Path(__file__).resolve().parents[1] / "profiles.json"


def test_repo_mirror_matches_builtin_profiles():
    assert json.loads(MIRROR.read_text(encoding="utf-8")) == profiles.BUILTIN_PROFILES


def test_only_the_two_meeting_profiles_have_title_line():
    flagged = {p["id"] for p in profiles.BUILTIN_PROFILES if p.get("title_line")}
    assert flagged == {"medical_device_meeting", "general_meeting"}


def test_load_profiles_creates_file_and_keeps_custom(tmp_path, monkeypatch):
    f = tmp_path / "profiles.json"
    monkeypatch.setattr(profiles, "PROFILES_FILE", f)
    first = profiles.load_profiles()
    assert f.exists() and [p["id"] for p in first] == [p["id"] for p in profiles.BUILTIN_PROFILES]
    custom = {"id": "mine", "name": "Mine", "builtin": False, "system": "s", "prompt": "{transcript}"}
    profiles.save_profiles(first + [custom])
    again = profiles.load_profiles()
    assert again[-1]["id"] == "mine" and len(again) == len(profiles.BUILTIN_PROFILES) + 1


def test_saved_copy_of_a_builtin_never_overrides_code(tmp_path, monkeypatch):
    f = tmp_path / "profiles.json"
    monkeypatch.setattr(profiles, "PROFILES_FILE", f)
    stale = [dict(profiles.BUILTIN_PROFILES[0], prompt="old prompt {transcript}")]
    f.write_text(json.dumps(stale), encoding="utf-8")
    assert profiles.load_profiles()[0]["prompt"] == profiles.BUILTIN_PROFILES[0]["prompt"]


def test_corrupt_profiles_file_falls_back_to_builtins(tmp_path, monkeypatch):
    f = tmp_path / "profiles.json"
    f.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(profiles, "PROFILES_FILE", f)
    assert len(profiles.load_profiles()) == len(profiles.BUILTIN_PROFILES)


def test_form_to_prompts_has_placeholders():
    system, prompt = profiles.form_to_prompts({"focus": "x", "sections": ["summary", "action_items"]})
    assert "{transcript}" in prompt and "{date}" in prompt and "Action Items" in prompt


def test_no_builtin_prompt_says_current_date():
    for p in profiles.BUILTIN_PROFILES:
        assert "current date" not in p["prompt"], p["id"]
    _, generated = profiles.form_to_prompts({"focus": "x", "sections": ["summary"]})
    assert "current date" not in generated
