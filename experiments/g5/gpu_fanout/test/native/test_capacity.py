"""No delivered frame rate claim can hide warmup holes, retries or a slow sender."""

import pytest

from experiments.g5.gpu_fanout.native.capacity import outcome
from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.run import protocol


def records():
    case = matrix(dict(protocol(rates=(50,), repeats=1, subscribers=(2,), warmup=1, samples=10),
                       capacity=True, arms=['C11']))[0]
    starts = [i * case['period_ns'] for i in range(11)]
    pub = dict(samples=[[i, t, t+1, t+2] for i, t in enumerate(starts)], pool_full=[])
    subs = [dict(samples=[[i, t+3, t+4] for i, t in enumerate(starts)]) for _ in range(2)]
    result = dict(case=case, complete=True, observed_send_hz=50, lost=0,
                  all_subscribers_received_ids=list(range(1, 11)))
    return result, pub, subs


def test_capacity_requires_full_delivery_and_actual_nominal_rate():
    result, pub, subs = records()
    stats = outcome(result, pub, subs)
    assert stats['sustained']
    assert stats['completed_hz'] == 50
    assert stats['reader_mib_s'] == 2 * 50 * result['case']['size'] / (1 << 20)
    result['observed_send_hz'] = 48
    assert not outcome(result, pub, subs)['sustained']


def test_capacity_counts_failed_borrows_even_when_retried_successfully():
    result, pub, subs = records()
    pub['pool_full'] = [[1, 18_000_000]]
    stats = outcome(result, pub, subs)
    assert not stats['sustained'] and stats['pool_full'] == 1
    pub['pool_full'] = [[1, 25_000_000]]
    with pytest.raises(ValueError):
        outcome(result, pub, subs)


def test_missing_warmup_prevents_sustained_result():
    result, pub, subs = records()
    subs[0]['samples'].pop(0)
    stats = outcome(result, pub, subs)
    assert not stats['sustained'] and stats['lost_warmup'] == 1


def test_late_reader_completion_limits_sustained_rate():
    result, pub, subs = records()
    subs[1]['samples'][-1][-1] += 60_000_000
    stats = outcome(result, pub, subs)
    assert stats['completed_hz'] < 42
    assert not stats['sustained']


def test_capacity_never_yields_a_latency_speedup():
    cases = matrix(protocol(rates=(60,), subscribers=(1,), repeats=1) |
                   dict(arms=['A', 'C11'], capacity=True))
    records = [dict(case=case, complete=True, observed_send_hz=60,
                    all_subscribers_completion_ns=dict(p50=2, p95=2, p99=2)) for case in cases]
    assert comparisons(records)[0]['vanilla_speedup'] == {}
