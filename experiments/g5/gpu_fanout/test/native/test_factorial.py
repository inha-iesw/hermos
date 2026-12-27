"""All four receiver variants share a single binary and an unchanged publisher."""

from itertools import pairwise

import pytest

from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.run import protocol


def group(repeats=1):
    return matrix(protocol(size=65536, subscribers=(8,), rates=(5,), repeats=repeats))


def test_two_by_two_has_balanced_positions_and_first_order_carryover():
    cases = group(4)
    assert len({item['name'] for item in cases}) == 24
    rows = []
    for repeat in range(1, 5):
        items = [item for item in cases if item['repeat'] == repeat]
        assert {item['arm'] for item in items} == {'A', 'B', 'C00', 'C10', 'C01', 'C11'}
        rows.append([item['arm'] for item in items if item['arm'].startswith('C')])
        for item in items:
            assert (item['transport'] == 'vanilla') == (item['arm'] == 'A')
            assert item['native_rx'] == (item['arm'] in ('C10', 'C11'))
            assert item['mapping_cache'] == (item['arm'] in ('C01', 'C11'))
    assert all(len(set(column)) == 4 for column in zip(*rows))
    assert len({pair for row in rows for pair in pairwise(row)}) == 12
    assert cases == group(4)


def measured():
    durations = dict(A=10000, B=900, C00=800, C10=700, C01=400, C11=250)
    return [dict(case=item, complete=True, observed_send_hz=5,
                 all_subscribers_completion_ns=dict.fromkeys(('p50', 'p95', 'p99'), durations[item['arm']]))
            for item in group()]


def test_per_repeat_effects_report_differences_interaction_and_absolute_budgets():
    result, = comparisons(measured())
    assert result['factorial_valid']
    assert result['effects_ns']['p50'] == dict(
        native_strict=-100, native_cached=-150, cache_legacy=-400, cache_native=-450,
        interaction=-50, overlay_minus_production=-100)
    assert result['vanilla_speedup']['C11']['p99'] == 40
    assert result['target_ns']['p99'] == 200


def test_lossy_vanilla_never_becomes_evidence_for_50x():
    records = measured()
    next(item for item in records if item['case']['arm'] == 'A')['complete'] = False
    result, = comparisons(records)
    assert result['factorial_valid']
    assert not result['vanilla_speedup']
    assert result['target_ns'] is None


@pytest.mark.parametrize('defect', ['loss', 'unknown_rate', 'cadence', 'incomplete'])
def test_invalid_factor_prevents_joint_effect_estimation(defect):
    results = measured()
    bad = next(item for item in results if item['case']['arm'] == 'C01')
    if defect == 'loss':
        bad['complete'] = False
    elif defect == 'unknown_rate':
        bad['observed_send_hz'] = None
    elif defect == 'cadence':
        bad['observed_send_hz'] = 4.92
    else:
        results.remove(bad)
    result, = comparisons(results)
    assert not result['factorial_valid']
    assert 'C01' not in result['vanilla_speedup']
    assert result['effects_ns'] is None


def test_duplicate_comparison_arm_rejected():
    results = measured()
    with pytest.raises(ValueError, match='duplicate'):
        comparisons([*results, results[0]])
