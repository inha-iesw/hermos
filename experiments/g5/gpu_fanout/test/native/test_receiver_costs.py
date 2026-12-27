"""Keep optional receiver clocks separate from the six-arm latency results."""

import pytest

from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.run import peer_command, protocol
from experiments.g5.gpu_latency.costs.peer import NativeRuntimeProxy, Recorder


def test_costs_measure_only_hermos_receivers_and_disable_comparisons():
    settings = protocol(subscribers=(1,), rates=(5,), repeats=1) | {'timing_diagnostics': True}
    cases = matrix(settings)
    assert {item['arm'] for item in cases} == {'B', 'C00', 'C10', 'C01', 'C11'}
    for case in cases:
        assert case['timing_diagnostics'] and not case['headline_eligible']
        assert 'experiments.g5.gpu_latency.peer:factory' in peer_command(case, 'publisher', 'in', 'out')
        assert 'experiments.g5.gpu_latency.costs.peer:factory' in peer_command(case, 'subscriber', 'in', 'out')
    results = [dict(case=c, complete=True, observed_send_hz=5,
                    all_subscribers_completion_ns=dict.fromkeys(('p50', 'p95', 'p99'), 100))
               for c in cases]
    result, = comparisons(results)
    assert not result['factorial_valid'] and not result['vanilla_speedup']
    assert result['effects_ns'] is result['target_ns'] is None


def test_native_snapshot_is_timed_once_without_retaining_or_changing_the_return_value():
    class Target:
        def _snapshot_lease(self, value):
            return value

    record = Recorder(clock=iter([10, 40]).__next__)
    runtime = NativeRuntimeProxy(Target(), record)
    value = object()
    record.begin()
    assert runtime._snapshot_lease(value) is value
    record.end(7)
    assert record.samples == [dict(sequence=7, events=[
        dict(stage='descriptor_decode', started_ns=10, finished_ns=40, failed=False)])]


def test_sidecar_must_cover_every_actual_receipt():
    from experiments.g5.gpu_fanout.native.costs import receiver_costs

    case = dict(samples=1, warmup=0, timing_diagnostics=True, headline_eligible=False)
    stages = ('descriptor_decode', 'map', 'tensor_export_total', 'gpu_completion_wait')
    events = [dict(stage=stage, started_ns=a, finished_ns=b, failed=False)
              for stage, a, b in zip(stages, (2, 5, 1, 9), (3, 6, 7, 11))]
    sidecar = dict(version=1, config=case, timing_diagnostics=True, headline_eligible=False,
                   role='subscriber', samples=[dict(sequence=0, events=events)])
    assert receiver_costs(case, sidecar, [[0, 0, 12]])['stages']['map']['calls'] == 1
    with pytest.raises(ValueError):
        receiver_costs(case, sidecar, [[1, 0, 12]])
    with pytest.raises(ValueError):
        receiver_costs(case, sidecar | {'headline_eligible': True}, [[0, 0, 12]])
    events.pop()
    with pytest.raises(ValueError):
        receiver_costs(case, sidecar, [[0, 0, 12]])
