"""The batch comparison changes one implementation while preserving workload pairing."""

from collections import Counter

from experiments.g5.pynitros_comparison.run import protocol, peer_command
from experiments.g5.pynitros_comparison.publisher_batch.run import matrix


def test_each_arm_occupies_each_order_position_once_per_size():
    settings = protocol(sizes=(65536, 4194304), subscribers=(1,), samples=3000)
    rows = matrix(settings)
    assert len(rows) == len({row['name'] for row in rows}) == 18
    positions = Counter()
    for start in range(0, len(rows), 3):
        group = rows[start:start + 3]
        assert len({(row['size'], row['repeat']) for row in group}) == 1
        assert {row['batch_arm'] for row in group} == {'baseline', 'candidate', 'pynitros'}
        for position, row in enumerate(group):
            positions[row['size'], row['batch_arm'], position] += 1
            assert row['publisher_cpu'] is row['subscriber_cpu'] is None
            assert row['samples'] == 3000 and row['warmup'] == 64
            assert row['transport'] == ('pynitros' if row['batch_arm'] == 'pynitros' else 'hermos')
    assert set(positions.values()) == {1}


def test_diagnostics_are_labelled_and_use_only_hermos_arms():
    settings = dict(protocol(sizes=(65536,), subscribers=(1,), repeats=1), timing_diagnostics=True)
    rows = matrix(settings)
    assert [row['batch_arm'] for row in rows] == ['baseline', 'candidate']
    for row in rows:
        assert row['timing_diagnostics'] and row['headline_eligible'] is False
        assert 'experiments.g5.gpu_latency.costs.peer:factory' in peer_command(
            row, 'publisher', '/tmp/config.json', '/tmp/publisher.json')
