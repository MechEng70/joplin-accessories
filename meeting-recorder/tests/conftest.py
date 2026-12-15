import sys
from pathlib import Path

# meeting_core lives next to meeting_gui.py in linux/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
