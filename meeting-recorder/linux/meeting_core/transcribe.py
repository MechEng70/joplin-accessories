"""meeting_core.transcribe: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

from meeting_core.config import CONFIG
from meeting_core.recorder import get_audio_duration


def is_cuda_oom(exc: Exception) -> bool:
    """Return True if exception is a CUDA out-of-memory error."""
    msg = str(exc).lower()
    return "out of memory" in msg or "cuda error" in msg or "cudaerroroutofmemory" in msg

# Transcription
def transcribe(audio_path: str, progress_cb=None) -> str:
    """
    Transcribe with faster-whisper (large-v3, CUDA).
    progress_cb(fraction, seg_end, duration) fires per segment.
    Falls back to CPU int8 if CUDA unavailable.
    """
    from faster_whisper import WhisperModel

    try:
        model = WhisperModel(
            CONFIG["whisper_model"],
            device=CONFIG["whisper_device"],
            compute_type=CONFIG["whisper_compute_type"],
        )
    except Exception:
        model = WhisperModel(CONFIG["whisper_model"], device="cpu", compute_type="int8")

    duration = get_audio_duration(audio_path)
    raw_segments, info = model.transcribe(audio_path, beam_size=5)

    if duration is None and info.duration:
        duration = info.duration

    segments = []
    for seg in raw_segments:
        segments.append(seg)
        if progress_cb and duration and duration > 0:
            fraction = min(seg.end / duration, 1.0)
            progress_cb(fraction, seg.end, duration)

    return " ".join(seg.text.strip() for seg in segments)
