from meeting_core.transcribe import is_cuda_oom


def test_cuda_oom_detection():
    assert is_cuda_oom(RuntimeError("CUDA out of memory. Tried to allocate"))
    assert is_cuda_oom(RuntimeError("CUDA error: something"))
    assert not is_cuda_oom(RuntimeError("connection reset"))
