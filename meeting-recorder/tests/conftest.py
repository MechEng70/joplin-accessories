import sys
from pathlib import Path

import pytest

# meeting_core lives next to meeting_gui.py in linux/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))


@pytest.fixture(autouse=True)
def _isolated_data_folder(tmp_path, monkeypatch):
    """No test may read or write the real ~/.local/share/meeting-recorder."""
    from meeting_core import profiles, recorder, store

    data = tmp_path / "data"
    monkeypatch.setattr(store, "SETTINGS_FILE", data / "settings.json")
    monkeypatch.setattr(store, "HISTORY_FILE", data / "history.jsonl")
    monkeypatch.setattr(profiles, "PROFILES_FILE", data / "profiles.json")
    monkeypatch.setattr(recorder, "PENDING_DIR", data / "pending")
