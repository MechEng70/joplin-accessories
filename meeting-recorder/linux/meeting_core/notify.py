"""meeting_core.notify: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import subprocess


# Notifications
def notify(title: str, body: str):
    try:
        subprocess.run(["notify-send", "-a", "Meeting Recorder", title, body], check=False)
    except FileNotFoundError:
        pass
