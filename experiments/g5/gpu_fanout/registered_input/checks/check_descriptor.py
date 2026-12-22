"""Directly exercise the two optimized operations using the public contract."""
from contextlib import contextmanager
from types import SimpleNamespace as NS
import sys
import pytest

from rclpy_hermos_gpu.tensor import export
from rclpy_hermos_gpu.endpoint.metadata import fill_descriptor, read_descriptor


@pytest.mark.parametrize('device,live,want,switched', [
    (0, 7, 7, False), (0, 0, 0, False), (1, 7, 7, True), (0, 8, 7, True)])
def test_stream_negotiation(monkeypatch, device, live, want, switched):
    steps = []

    @contextmanager
    def enter(kind):
        steps.append(kind)
        yield
        steps.append(kind + ' exit')

    cuda = NS(current_device=lambda: device, current_stream=lambda: NS(cuda_stream=live),
              device=lambda _: enter('device'), stream=lambda _: enter('stream'))

    def consume(value, copy):
        assert copy is False
        return value.__dlpack__(stream=want or 1)
    torch = NS(cuda=cuda, utils=NS(dlpack=NS(from_dlpack=consume)))
    monkeypatch.setitem(sys.modules, 'torch', torch)
    monkeypatch.setattr(export, 'validate_torch_stream', lambda *_: want)
    token = export.as_tensor(lambda: NS(dlpack=lambda n: n), device=0, stream=NS(cuda_stream=want))
    assert token == (want or 1)
    assert steps == (['device', 'stream', 'stream exit', 'device exit'] if switched else [])


def test_scalar_paths_skip_repeated_introspection():
    from pathlib import Path
    import runpy
    source = Path.cwd() / 'rclpy_hermos_gpu/test/api/metadata/conftest.py'
    message, value = runpy.run_path(str(source))['metadata_case'].__wrapped__()
    fill_descriptor(message, value)
    owner = message._owner
    owner.events.clear()
    assert read_descriptor(message) == value
    assert sum(event[0] == 'info' for event in owner.events) <= 6
    assert owner.exports == 0
