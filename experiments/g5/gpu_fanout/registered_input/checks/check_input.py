"""Non-device rejection must release a DLPack source exactly once."""
import gc
import weakref
import pytest
import torch
from rclpy_hermos_gpu import _native


def test_cpu_rejection_releases_source_and_preserves_runtime():
    runtime = _native.Runtime(4, 921600, 0, 8, 921600)
    value = torch.empty((48, 64, 3), dtype=torch.uint8)
    ref = weakref.ref(value)
    capsule = torch.utils.dlpack.to_dlpack(value)
    del value
    with pytest.raises(ValueError, match='RGB8'):
        runtime._bind_rgb(capsule, 1, 1)
    with pytest.raises(ValueError):
        runtime._bind_rgb(capsule, 1, 1)
    del capsule
    gc.collect()
    assert ref() is None
    assert runtime.stats['active_owners'] == 0
