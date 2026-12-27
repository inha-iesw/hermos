"""Matched-load acceptance and the latency budget for all-reader GPU completion."""

import pytest

from experiments.g5.gpu_fanout.analysis import analyze_fanout, paired_effects, report
from experiments.g5.gpu_fanout.run import matrix, protocol


@pytest.mark.parametrize('size', [65536, 1 << 20, 4 << 20, 16 << 20, 24883200, 32 << 20, 64 << 20])
def test_native_controls_have_complete_alternating_pairs(size):
    cases = matrix(protocol(size=size, subscribers=(1, 2, 4, 8), rates=(1, 2, 5, 30), repeats=2))
    assert len(cases) == 64
    for first, second in zip(cases[::2], cases[1::2]):
        assert {first['transport'], second['transport']} == {'hermos', 'vanilla'}
        for key in ('size', 'subscribers', 'rate_hz', 'period_ns', 'dtype', 'depth', 'samples', 'warmup'):
            assert first[key] == second[key]


def observations(transport, latency=100, period=200_000_000):
    config = protocol(subscribers=(2,), rates=(5,), samples=3, warmup=1, repeats=1)
    case = next(item for item in matrix(config) if item['transport'] == transport)
    starts = [index * period for index in range(4)]
    pub = dict(time_namespace='host', samples=[
        [i, start, start+10, start+12] for i, start in enumerate(starts)])
    readers = [dict(time_namespace='host', samples=[
        [i, start+20+j, start+(latency if i > 0 else 1000000)-j*10]
        for i, start in enumerate(starts)]) for j in (0, 1)]
    return case, pub, readers


def test_first_callback_and_completion_can_belong_to_different_readers():
    result = analyze_fanout(*observations('hermos'))
    assert result['all_subscribers_completion_ns']['p95'] == 100
    assert result['publish_to_last_callback_ns']['p50'] == 11
    assert result['publish_to_last_done_ns']['p50'] == 90
    assert result['first_callback_to_first_done_ns']['p50'] == 70
    assert result['completion_spread_ns']['p50'] == 10
    assert result['adjacent_completion_gap_ns']['count'] == 3


def test_reader_count_must_match_configuration():
    case, pub, readers = observations('hermos')
    with pytest.raises(ValueError, match='reader'):
        analyze_fanout(case, pub, readers[:1])


@pytest.mark.parametrize('delay,ratio,exceeds', [(100, 50, False), (50, 100, True)])
def test_budget_is_vanilla_divided_by_50_and_threshold_is_strict(delay, ratio, exceeds, tmp_path):
    results = [analyze_fanout(*observations('vanilla', 5000)),
               analyze_fanout(*observations('hermos', delay))]
    effect, = paired_effects(results)
    assert effect['valid']
    for metric in ('p50', 'p95', 'p99'):
        assert effect['speedup'][metric] == ratio
        assert effect['target_ns'][metric] == 100
        assert effect['exceeds_50x'][metric] is exceeds
    report(results, tmp_path, {'samples': 3})
    assert 'p50' in (tmp_path / 'report.md').read_text()


@pytest.mark.parametrize('interval', [190_000_000, 210_000_000])
def test_full_receipts_with_sender_drift_cannot_establish_speedup(interval):
    baseline = analyze_fanout(*observations('vanilla', period=interval))
    proposed = analyze_fanout(*observations('hermos'))
    effect, = paired_effects([baseline, proposed])
    assert not effect['valid'] and 'rate' in effect['reason']
    assert 'speedup' not in effect


def test_paired_rates_must_also_match_each_other():
    baseline = analyze_fanout(*observations('vanilla', period=198_500_000))
    proposed = analyze_fanout(*observations('hermos', period=201_500_000))
    effect, = paired_effects([baseline, proposed])
    assert not effect['valid'] and 'rate' in effect['reason']


def test_missing_common_ids_have_no_completion_spread():
    case, pub, readers = observations('vanilla')
    readers[0]['samples'] = []
    result = analyze_fanout(case, pub, readers)
    assert result['completion_spread_ns'] is None
    assert result['adjacent_completion_gap_ns'] is None
