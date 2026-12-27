"""Bound the pure PyTorch control before any CUDA work."""

import pytest

from experiments.g5.gpu_fanout.diagnostics.run import cases, protocol


def test_balanced_repeats_use_the_same_input_per_reader_and_both_execution_models():
    settings = protocol(repeats=2)
    matrix = list(cases(settings))
    assert len(matrix) == len({item['name'] for item in matrix}) == 96
    assert matrix == list(cases(settings))
    assert {case['readers'] for case in matrix} == {1, 2, 4, 8}
    assert {case['rate_hz'] for case in matrix} == {5, 30, 0}
    assert {case['work'] for case in matrix} == {'header', 'full'}
    assert {case['mode'] for case in matrix} == {'threads', 'processes'}
    assert all(case['validation'] == 'inline' for case in matrix)
    assert matrix[0]['mode'] != matrix[48]['mode']


def test_deferred_validation_does_not_replace_the_full_checksum():
    settings = protocol(readers=(8,), rates=(0,), work=('full',),
                        validation=('inline', 'deferred'), repeats=1)
    assert {(case['mode'], case['validation']) for case in cases(settings)} == {
        (mode, timing) for mode in ('threads', 'processes') for timing in ('inline', 'deferred')}


@pytest.mark.parametrize('settings', [
    {'readers': (3,)}, {'rates': ()}, {'rates': (5, 5)}, {'rates': (True,)},
    {'size': -1}, {'size': 12}, {'samples': 0}, {'warmup': -1}, {'repeats': 0},
    {'work': ('missing',)}, {'validation': ('skip',)}, {'blocking': 'off'},
])
def test_invalid_cases_rejected_without_importing_torch(settings):
    with pytest.raises(ValueError):
        protocol(**settings)
