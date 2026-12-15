"""meeting_core must stay free of GTK and of import-time side effects."""
import pkgutil
import subprocess
import sys
from pathlib import Path

import meeting_core

LINUX = str(Path(meeting_core.__file__).resolve().parents[1])
MODULES = [m.name for m in pkgutil.iter_modules(meeting_core.__path__)]


def _run(code, home):
    return subprocess.run(
        [sys.executable, "-c", code],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONPATH": LINUX},
        capture_output=True, text=True,
    )


def test_modules_are_found():
    assert {"recorder", "transcribe", "summarize", "profiles", "joplin", "store", "config", "route", "notify"} <= set(MODULES)


def test_core_imports_without_gtk(tmp_path):
    # sys.modules[name] = None makes any "import gi" raise ImportError.
    code = (
        "import sys\n"
        "for n in ('gi', 'gi.repository'): sys.modules[n] = None\n"
        + "".join(f"import meeting_core.{m}\n" for m in MODULES)
        + "assert not any(n == 'gi' or n.startswith('gi.') for n, m in sys.modules.items() if m is not None)\n"
    )
    r = _run(code, tmp_path)
    assert r.returncode == 0, r.stderr


def test_core_import_creates_no_files(tmp_path):
    code = "".join(f"import meeting_core.{m}\n" for m in MODULES)
    r = _run(code, tmp_path)
    assert r.returncode == 0, r.stderr
    assert list(tmp_path.rglob("*")) == [], "importing meeting_core wrote to the home folder"
