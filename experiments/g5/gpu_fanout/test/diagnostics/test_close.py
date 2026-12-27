"""Node destruction must be outside the measured work and serialized per epoch."""

import pytest

from experiments.g5.gpu_fanout.diagnostics.close import audit_intervals


def test_close_after_last_save():
    intervals = [(109, 115), (115, 117)]
    assert audit_intervals(intervals, 2, 109) == 8


@pytest.mark.parametrize('intervals', [
    [(109, 115)], [(109, 115), (110, 117)], [(110, 109), (115, 117)],
    [(99, 110), (111, 120)], [(109, 115), (115, 115)],
])
def test_missing_overlapping_reversed_or_early_close_fails(intervals):
    with pytest.raises(ValueError):
        audit_intervals(intervals, 2, 109)
