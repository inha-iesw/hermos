"""Guard the registration benchmark's independent samples and selected library."""

from collections import Counter
import pytest

from experiments.g5.pynitros_comparison.registry.registration import order, stats, validate


def test_pairs_balance_order_and_keep_arms_adjacent():
    rows = list(order(4))
    assert rows == [(1, 'baseline'), (1, 'candidate'), (2, 'candidate'), (2, 'baseline'),
                    (3, 'baseline'), (3, 'candidate'), (4, 'candidate'), (4, 'baseline')]
    assert Counter(arm for _, arm in rows) == dict(baseline=4, candidate=4)


def test_stats_use_linear_quantiles_and_preserve_negative_deltas():
    assert stats([-10, 0, 10]) == dict(mean=0, p50=0, p90=8, p99=9.8, maximum=10)


@pytest.mark.parametrize('fault', ['library', 'escape', 'remaining', 'count', 'duration'])
def test_invalid_measurements_are_rejected(tmp_path, fault):
    library = tmp_path / 'libhermos.so'
    path = tmp_path / 'registry' / '123.txt'
    record = dict(loaded_library=str(library), registry_path=str(path), lines=3,
                  first_ns=100, append_ns=[10, 20])
    if fault == 'library':
        record['loaded_library'] = str(tmp_path / 'other.so')
    elif fault == 'escape':
        record['registry_path'] = '/elsewhere/123.txt'
    elif fault == 'remaining':
        path.parent.mkdir()
        path.touch()
    elif fault == 'count':
        record['append_ns'].pop()
    else:
        record['first_ns'] = 0
    with pytest.raises(RuntimeError):
        validate(record, library, 2, tmp_path)
