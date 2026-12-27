"""Verify isolation, execution evidence and eligibility of follow-up pairs."""

from pathlib import Path

import pytest

from experiments.g5.gpu_fanout.native.fastpath.build import kernel, roots
from experiments.g5.gpu_fanout.native.fastpath.runtime import publisher_environment, checked_objects
from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.run import protocol


def group():
    return matrix(dict(protocol(rates=(30,), repeats=1), arms=['A', 'C11', 'W', 'D'],
                       serial_close=True, fast_id='01', packed_sum=True, blocking=True))


def test_only_the_worker_pair_overlays_the_publisher():
    a, c, w, d = group()
    assert all(case['packed_sum'] and case['blocking'] for case in (a, c, w, d))
    assert all(case['mapping_cache'] and case['native_rx'] for case in (c, w, d))
    assert publisher_environment(a) == publisher_environment(c) == {}
    prefix = roots('01')[1] / 'rclpy_hermos'
    for case, flag in ((w, '0'), (d, '1')):
        env = publisher_environment(case)
        assert env['HERMOS_G5_DIRECT_TX'] == flag
        assert Path(env['PYTHONPATH'].split(':')[0]).is_relative_to(prefix)
        assert 'LD_PRELOAD' not in env


def test_paired_deltas_require_matched_rates_and_identical_gpu_work():
    data = [dict(case=case, complete=True, observed_send_hz=30,
                 all_subscribers_completion_ns=dict.fromkeys(('p50', 'p95', 'p99'), ns))
            for case, ns in zip(group(), [5100, 101, 102, 100])]
    result, = comparisons(data)
    assert result['vanilla_speedup']['D']['p50'] == 51
    assert result['caller_minus_worker_ns']['p50'] == -2
    data[3]['observed_send_hz'] = 28
    assert comparisons(data)[0]['caller_minus_worker_ns'] is None
    data[3]['observed_send_hz'] = 30
    data[0]['case']['packed_sum'] = False
    assert not any(result['vanilla_speedup'] for result in comparisons(data))


@pytest.mark.parametrize('options', [dict(arms=['W']), dict(arms=['D']), dict(packed_sum=True)])
def test_optional_compiled_work_requires_a_pinned_fast_build(options):
    with pytest.raises(ValueError):
        matrix(protocol() | options)


def test_packed_consumer_evidence_requires_exact_binary_and_every_receipt():
    case = group()[0]
    record = dict(role='subscriber', loaded_objects=['production', str(kernel('01'))],
                  samples=[1, 2], packed_calls=2, blocking_wait=True)
    assert checked_objects(record, case)['loaded_objects'] == ['production']
    for change in (dict(packed_calls=1), dict(blocking_wait=False),
                   dict(loaded_objects=[str(kernel('02'))])):
        with pytest.raises(ValueError):
            checked_objects(record | change, case)


def test_publish_counters_cover_warmup_and_cannot_swap_paths():
    case = group()[-1]
    record = dict(role='publisher', loaded_objects=[], samples=[1, 2], publisher_counts=[0, 2])
    checked_objects(record, case)
    for counts in ([2, 0], [0, 1], [1, 2], None):
        with pytest.raises(ValueError):
            checked_objects(record | dict(publisher_counts=counts), case)
