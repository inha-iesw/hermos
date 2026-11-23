"""Timestamp and grouping oracles for publisher affinity experiments."""

import pytest

from experiments.g5.pynitros_comparison.publisher_affinity.analysis import (
    group_results, sample_stages, verify_threads)


def evidence(durations, *, cpu=None, repeat=1):
    case = dict(name=f'{cpu}-{repeat}', size=65536, subscribers=1, transport='hermos',
                publisher_cpu=cpu, repeat=repeat, warmup=0, samples=len(durations))
    publisher = dict(samples=[], time_namespace='time:[1]', config=case)
    subscriber = dict(samples=[], time_namespace='time:[1]', config=case)
    for sequence, duration in enumerate(durations):
        start = sequence * 10000000
        publisher['samples'].append([sequence, start, start + 10, start + 10 + duration])
        subscriber['samples'].append([sequence, start + 10 + duration, start + 30 + duration])
    return case, publisher, subscriber


def test_tail_band_is_half_open_and_clusters_keep_consecutive_ids():
    row = sample_stages(*evidence([999999, 1000000, 1099999, 1100000, 5, 1000000]))
    assert row['publish_tail']['at_least_1ms_count'] == 4
    assert row['publish_tail']['band_1_to_1_1ms_count'] == 3
    assert row['publish_tail']['at_least_1ms_runs'] == [[1, 3, 3], [5, 5, 1]]
    assert row['publish_tail']['band_1_to_1_1ms_runs'] == [[1, 2, 2], [5, 5, 1]]


def test_total_tail_keeps_stages_from_the_same_message():
    case, pub, sub = evidence([100, 10, 30])
    sub['samples'][1][2] += 1000
    row = sample_stages(case, pub, sub)
    assert [item['sequence'] for item in row['total_p99_samples']] == [1]
    item = row['total_p99_samples'][0]
    assert item['publish_ns'] == 10
    assert item['after_publish_ns'] == 1020
    assert item['total_ns'] == 1040
    assert sum(item['stage_shares'].values()) == pytest.approx(1)


def test_affinity_groups_do_not_merge_modes_or_repeats():
    rows = [sample_stages(*evidence([duration], cpu=cpu, repeat=repeat))
            for cpu, duration in ((None, 100), (5, 10)) for repeat in (1, 2)]
    groups, pairs = group_results(rows, repeats=2)
    assert len(groups) == 2 and len(pairs) == 2
    assert {item['publisher_cpu'] for item in groups} == {None, 5}
    assert all(item['change_ns']['publish_ns']['p99'] == -90 for item in pairs)
    assert all(item['pooled_publish_ns']['count'] == 2 for item in groups)


def test_missing_control_or_duplicate_repeat_is_rejected():
    row = sample_stages(*evidence([10], cpu=5))
    with pytest.raises(ValueError, match='control'):
        group_results([row], repeats=1)
    with pytest.raises(ValueError, match='repeat'):
        group_results([row, row], repeats=1)


def test_affinity_check_rejects_any_escaped_or_unobserved_thread():
    record = {name: dict(threads=[dict(cpu_affinity=[5]), dict(cpu_affinity=[5])])
              for name in ('resources_before', 'resources_after')}
    verify_threads(record, [5])
    record['resources_after']['threads'][1]['cpu_affinity'] = [4, 5]
    with pytest.raises(ValueError, match='affinity'):
        verify_threads(record, [5])
    record['resources_after']['threads'] = None
    with pytest.raises(ValueError, match='snapshot'):
        verify_threads(record, [5])
