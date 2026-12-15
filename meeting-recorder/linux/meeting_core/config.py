"""meeting_core.config: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import os


# Configuration
CONFIG = {
    "joplin_token":         os.environ.get("JOPLIN_TOKEN", ""),
    "anthropic_api_key":    os.environ.get("ANTHROPIC_API_KEY", ""),
    "joplin_host":          "http://localhost:41184",
    "whisper_model":        "large-v3",
    "whisper_device":       "cuda",
    "whisper_compute_type": "float16",
}

def missing_env_vars() -> list[str]:
    labels = {"joplin_token": "JOPLIN_TOKEN", "anthropic_api_key": "ANTHROPIC_API_KEY"}
    return [labels[k] for k in labels if not CONFIG[k]]
