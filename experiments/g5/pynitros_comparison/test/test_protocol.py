"""Comparison fairness and loss-sensitive acceptance, independent of CUDA."""

import pytest

from experiments.g5.pynitros_comparison.analysis import comparisons
from experiments.g5.pynitros_comparison.run import (
    matrix, pin_peer, protocol, verify_affinity)


def test_adjacent_pairs_reverse_order_without_changing_workload():
    rows = matrix(protocol(sizes=(65536,), subscribers=(1, 8), repeats=3))
    assert len(rows) == 12
    for first, second in zip(rows[::2], rows[1::2]):
        assert first['size'] == second['size']
        assert first['subscribers'] == second['subscribers']
        assert first['period_ns'] == second['period_ns']
        assert first['blocks'] == second['blocks']
        assert first['repeat'] == second['repeat']
        expected = ('pynitros', 'hermos') if first['repeat'] % 2 else ('hermos', 'pynitros')
        assert (first['transport'], second['transport']) == expected
    assert len({row['name'] for row in rows}) == len(rows)


@pytest.mark.parametrize('kwargs', [
    dict(sizes=(0,)), dict(subscribers=(0,)), dict(samples=0), dict(repeats=True),
    dict(warmup=-1), dict(sizes=(65536, 65536))])
def test_invalid_workload_fails_before_any_device_access(kwargs):
    with pytest.raises(ValueError):
        protocol(**kwargs)


def result(transport, mean, p99, *, complete=True):
    return dict(case=dict(name=transport, transport=transport, size=65536,
                          subscribers=1, rate_hz=30, repeat=1),
                complete=complete,
                all_subscribers_completion_ns=dict(mean=mean, p50=mean, p99=p99))


def test_lost_baseline_cannot_support_a_speedup_claim():
    rows = [result('pynitros', 100, 200, complete=False), result('hermos', 50, 100)]
    assert comparisons(rows)[0]['valid'] is False
    assert 'mean_change_percent' not in comparisons(rows)[0]


def test_effect_is_hermos_relative_to_pynitros_and_uses_same_repeat():
    rows = [result('pynitros', 100, 200), result('hermos', 80, 220)]
    effect = comparisons(rows)[0]
    assert effect['valid']
    assert effect['mean_change_percent'] == pytest.approx(-20)
    assert effect['p99_change_percent'] == pytest.approx(10)
    rows[0]['case']['repeat'] = 2
    assert comparisons(rows)[0]['valid'] is False


def test_affinity_control_crosses_both_transports_without_changing_subscriber_policy():
    rows = matrix(protocol(sizes=(65536, 4194304), subscribers=(1,),
                           publisher_cpu=5, compare_unpinned=True))
    assert len(rows) == 24
    assert len({row['name'] for row in rows}) == 24
    for repeat in range(1, 4):
        selected = [row for row in rows if row['repeat'] == repeat]
        assert [row['publisher_cpu'] for row in selected[:4]] == (
            [None, None, 5, 5] if repeat % 2 else [5, 5, None, None])
        for size in (65536, 4194304):
            assert {(row['transport'], row['publisher_cpu']) for row in selected
                    if row['size'] == size} == {
                        ('hermos', None), ('hermos', 5), ('pynitros', None), ('pynitros', 5)}


@pytest.mark.parametrize('kwargs', [dict(publisher_cpu=True), dict(publisher_cpu=-1),
                                    dict(compare_unpinned=True)])
def test_invalid_affinity_protocol_is_rejected(kwargs):
    with pytest.raises(ValueError):
        protocol(**kwargs)


def test_taskset_does_not_preload_the_hermos_allocator_before_the_actual_peer():
    command = dict(argv=['python3', 'peer'], env=dict(LD_PRELOAD='/hook.so', KEEP='1'))
    pinned = pin_peer(command, 5)
    assert pinned['argv'] == ['/usr/bin/taskset', '--cpu-list', '5', '/usr/bin/env',
                              'LD_PRELOAD=/hook.so', 'python3', 'peer']
    assert pinned['env'] == dict(KEEP='1')
    assert command['env']['LD_PRELOAD'] == '/hook.so'
    assert pin_peer(command, None) == command


def test_affinity_is_verified_for_every_thread_in_both_existing_snapshots():
    record = {key: dict(threads=[dict(cpu_affinity=[5])])
              for key in ('resources_before', 'resources_after')}
    verify_affinity(record, [5])
    record['resources_after']['threads'].append(dict(cpu_affinity=[4, 5]))
    with pytest.raises(RuntimeError, match='affinity'):
        verify_affinity(record, [5])


def test_transport_pairing_does_not_mix_affinity_policies():
    rows = []
    for cpu, mean in ((None, 100), (5, 200)):
        for transport in ('hermos', 'pynitros'):
            row = result(transport, mean, mean * 2)
            row['case'].update(publisher_cpu=cpu, name=f'{transport}-{cpu}')
            rows.append(row)
    assert [row['mean_change_percent'] for row in comparisons(rows)] == [0, 0]


def test_subscriber_control_holds_publisher_fixed_and_alternates_only_reader_affinity():
    rows = matrix(protocol(sizes=(65536,), subscribers=(1,), publisher_cpu=5,
                           subscriber_cpu=6, compare_subscriber_unpinned=True))
    assert len(rows) == len({row['name'] for row in rows}) == 12
    assert {row['publisher_cpu'] for row in rows} == {5}
    for repeat in range(1, 4):
        group = [row for row in rows if row['repeat'] == repeat]
        assert [row['subscriber_cpu'] for row in group] == (
            [None, None, 6, 6] if repeat % 2 else [6, 6, None, None])
        assert {(row['transport'], row['subscriber_cpu']) for row in group} == {
            ('hermos', None), ('hermos', 6), ('pynitros', None), ('pynitros', 6)}


@pytest.mark.parametrize('kwargs', [
    dict(subscriber_cpu=True), dict(subscriber_cpu=-1),
    dict(compare_subscriber_unpinned=True), dict(subscriber_cpu=6, publisher_cpu=None),
    dict(subscriber_cpu=6, compare_unpinned=True, compare_subscriber_unpinned=True),
    dict(subscriber_cpu=6, subscribers=(1, 8)),
])
def test_subscriber_affinity_rejects_ambiguous_or_unsupported_controls(kwargs):
    with pytest.raises(ValueError):
        protocol(**dict(dict(subscribers=(1,), publisher_cpu=5), **kwargs))


def test_transport_pairing_does_not_mix_subscriber_affinities():
    rows = []
    for cpu, mean in ((None, 100), (6, 200)):
        for transport in ('hermos', 'pynitros'):
            row = result(transport, mean, mean * 2)
            row['case'].update(publisher_cpu=5, subscriber_cpu=cpu,
                               name=f'{transport}-sub{cpu}')
            rows.append(row)
    assert [row['mean_change_percent'] for row in comparisons(rows)] == [0, 0]
