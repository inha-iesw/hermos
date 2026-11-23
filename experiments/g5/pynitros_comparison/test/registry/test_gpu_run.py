"""H1 comparisons change the installed writer, retaining an identical workload."""

from collections import Counter

from experiments.g5.pynitros_comparison.registry.run import matrix
from experiments.g5.pynitros_comparison.run import protocol
from experiments.g5.pynitros_comparison.provenance import variant_paths


def test_registry_pairs_balance_order_without_a_competitor_or_affinity_change():
    settings = protocol(sizes=(65536,), subscribers=(1,), samples=3000, repeats=4)
    rows = matrix(settings)
    assert len(rows) == len({row['name'] for row in rows}) == 8
    positions = Counter()
    for start in range(0, len(rows), 2):
        pair = rows[start:start+2]
        assert {row['registry_arm'] for row in pair} == {'before', 'after'}
        assert len({(row['repeat'], row['size']) for row in pair}) == 1
        for position, row in enumerate(pair):
            positions[row['registry_arm'], position] += 1
            assert row['transport'] == row['descriptor_transport'] == 'hermos'
            assert row['samples'] == 3000 and row['warmup'] == 64
            assert row['publisher_cpu'] is row['subscriber_cpu'] is None
    assert set(positions.values()) == {2}


def test_registry_variant_cannot_overwrite_the_frozen_batch():
    for before, after in zip(variant_paths('publisher-batch'), variant_paths('registry')):
        assert before != after
        assert not before.is_relative_to(after) and not after.is_relative_to(before)
