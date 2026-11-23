"""Independent oracles for subscriber placement and receive-stage quantiles."""

import pytest

from experiments.g5.pynitros_comparison.subscriber_affinity.analysis import (
    group_results, sample_stages, verify_placement)


def evidence(receive, consume, *, cpu=None, repeat=1, publisher_cpu=5):
    case = dict(name=f'{cpu}-{repeat}', size=65536, subscribers=1, transport='hermos',
                publisher_cpu=publisher_cpu, subscriber_cpu=cpu, repeat=repeat,
                warmup=0, samples=len(receive))
    publisher = dict(samples=[], time_namespace='time:[1]', config=case)
    subscriber = dict(samples=[], time_namespace='time:[1]', config=case)
    for sequence, (delay, work) in enumerate(zip(receive, consume)):
        start = sequence * 10000
        publisher['samples'].append([sequence, start, start + 1, start + 2])
        subscriber['samples'].append([sequence, start + 2 + delay, start + 2 + delay + work])
    return case, publisher, subscriber


def test_receive_p90_is_interpolated_and_cannot_be_added_across_stages():
    row = sample_stages(*evidence([100, 0, 100], [0, 100, 100]))
    stats = row['stages']
    assert stats['return_to_callback_ns']['p90'] == 100
    assert stats['callback_to_done_ns']['p90'] == 100
    assert stats['return_to_done_ns']['p90'] == 180
    assert row['total_p99_samples'][0]['sequence'] == 2
    assert row['both_receive_stages_at_least_p90_in_total_tail'] == 1


def test_publish_overlap_remains_signed():
    case, publisher, subscriber = evidence([0], [3])
    publisher['samples'][0][-1] = 10
    row = sample_stages(case, publisher, subscriber)
    assert row['stages']['return_to_callback_ns']['p90'] == -8
    assert row['stages']['callback_to_done_ns']['p90'] == 3
    assert row['stages']['return_to_done_ns']['p90'] == -5


def test_subscriber_modes_pair_without_merging_pooled_samples():
    rows = [sample_stages(*evidence([delay], [10], cpu=cpu, repeat=repeat))
            for cpu, delay in ((None, 100), (6, 10)) for repeat in (1, 2)]
    groups, effects = group_results(rows, repeats=2)
    assert len(groups) == 2 and len(effects) == 2
    assert {row['subscriber_cpu'] for row in groups} == {None, 6}
    assert all(row['pooled_stages']['total_ns']['count'] == 2 for row in groups)
    assert all(row['change_ns']['return_to_callback_ns']['p90'] == -90 for row in effects)


def test_missing_control_duplicate_repeat_or_changing_publisher_is_rejected():
    row = sample_stages(*evidence([10], [10], cpu=6))
    with pytest.raises(ValueError, match='control'):
        group_results([row], repeats=1)
    with pytest.raises(ValueError, match='repeat'):
        group_results([row, row], repeats=1)
    other = sample_stages(*evidence([10], [10], publisher_cpu=7))
    with pytest.raises(ValueError, match='publisher'):
        group_results([row, other], repeats=1)


def test_placement_keeps_publisher_fixed_and_checks_each_subscriber_thread():
    case, publisher, subscriber = evidence([1], [1], cpu=6)
    for peer, cpus in ((publisher, [5]), (subscriber, [6])):
        for field in ('resources_before', 'resources_after'):
            peer[field] = dict(threads=[dict(cpu_affinity=cpus), dict(cpu_affinity=cpus)])
    verify_placement(case, publisher, subscriber, list(range(14)))
    subscriber['resources_after']['threads'][1]['cpu_affinity'] = [5, 6]
    with pytest.raises(ValueError, match='affinity'):
        verify_placement(case, publisher, subscriber, list(range(14)))
