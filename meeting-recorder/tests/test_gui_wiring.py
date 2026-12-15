"""
The GTK window must still have every method the GuiReporter calls, with matching arguments.
Importing meeting_gui needs GTK, so this runs in the system Python (HOME pointed at a temp folder so the
import's logging setup writes nothing real) and is skipped when that Python has no GTK.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LINUX = Path(__file__).resolve().parents[1] / "linux"
SYSTEM_PY = "/usr/bin/python3"

SCRIPT = r"""
import inspect, sys
sys.path.insert(0, sys.argv[1])
import meeting_gui as g

calls = {  # reporter method -> (window method, number of arguments the reporter passes)
    "_set_status": 2, "_show_progress": 1, "_start_gpu_polling": 0, "_update_progress": 3, "_stop_pulse": 0,
    "_stop_gpu_polling": 0, "_reload_history": 0, "_refresh_resume_button": 0, "_pick_notebook_and_save": 2,
    "_show_funds_dialog": 2, "_show_api_error_dialog": 3, "_show_error_dialog": 2, "_show_oom_dialog": 0,
}
bad = []
for name, n in calls.items():
    fn = getattr(g.MeetingRecorderWindow, name, None)
    if fn is None:
        bad.append(name + " missing"); continue
    params = [p for p in inspect.signature(fn).parameters.values() if p.name != "self"]
    required = [p for p in params if p.default is p.empty]
    if not (len(required) <= n <= len(params)):
        bad.append(f"{name} takes {len(required)}..{len(params)}, reporter passes {n}")
for name in ("status notify progress_start progress progress_end history_changed pending_changed note_ready "
             "ask_funds ask_server_retry error oom").split():
    assert hasattr(g.GuiReporter, name), name
assert issubclass(g.GuiReporter, g.Reporter)
print("BAD:" + "; ".join(bad) if bad else "OK")
"""


def test_gui_reporter_matches_window_methods(tmp_path):
    if not Path(SYSTEM_PY).exists() or subprocess.run([SYSTEM_PY, "-c", "import gi"], capture_output=True).returncode:
        pytest.skip("system Python has no GTK")
    r = subprocess.run(
        [SYSTEM_PY, "-c", SCRIPT, str(LINUX)],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == "OK", r.stdout
