"""Verify warm-up matching and retain normal stream, admission and ownership checks."""
from types import SimpleNamespace
import pytest
from experiments.g5.gpu_fanout.registered_input.native_reader import checked_reader
from rclpy_hermos_gpu import descriptor_reader
from rclpy_hermos_gpu.endpoint import metadata
from rclpy_hermos_gpu.tensor import lease


def test_refuse_untyped_owner():
    with pytest.raises(TypeError):
        descriptor_reader.read(object())


def test_mismatch_stops_warmup(monkeypatch):
    report = {}
    monkeypatch.setattr(metadata, 'read_descriptor', lambda msg: dict(core=dict(uid=2)))
    monkeypatch.setattr(descriptor_reader, 'read', lambda owner: dict(core=dict(uid=3)))
    read = checked_reader(report, 2)
    with pytest.raises(ValueError, match='differ'):
        read(SimpleNamespace(_owner='cpu'))
    assert report['compared_descriptors'] == 0


def test_compare_warmup_only(monkeypatch):
    report, called = {}, []

    def original(msg):
        called.append(msg._owner)
        return {'value': msg._owner}

    monkeypatch.setattr(metadata, 'read_descriptor', original)
    monkeypatch.setattr(descriptor_reader, 'read', lambda owner: {'value': owner})
    read = checked_reader(report, 3)
    for i in range(8):
        assert read(SimpleNamespace(_owner=i)) == {'value': i}
    assert called == [0, 1, 2]
    assert report == {'descriptor_reads': 8, 'compared_descriptors': 3}


def test_one_export_on_validated_stream(monkeypatch):
    events = []
    native = SimpleNamespace(map=lambda *args: events.append(args))
    runtime = SimpleNamespace(device=0, _native=native, _check_admission=lambda: events.append('check'))
    message = lease.TensorLease('owner', runtime, 12)
    monkeypatch.setattr(lease, 'validate_torch_stream', lambda stream, device: stream)
    monkeypatch.setattr(lease, 'as_tensor', lambda f, **kw: f())
    message._as_tensor_with_reader(5, lambda value: {'source': value})
    assert events == ['check', ({'source': 'owner'}, 5, 12)]
    with pytest.raises(RuntimeError, match='only one'):
        message.as_tensor(stream=5)


def test_failed_read_does_not_map_or_consume_lease(monkeypatch):
    runtime = SimpleNamespace(device=0, _check_admission=lambda: None)
    message = lease.TensorLease('owner', runtime, 12)
    monkeypatch.setattr(lease, 'validate_torch_stream', lambda stream, device: stream)

    def reject(value):
        raise ValueError('mismatch')

    with pytest.raises(ValueError, match='mismatch'):
        message._as_tensor_with_reader(5, reject)
    assert not message._exported
