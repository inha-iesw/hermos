"""Clock observations are diagnostic and must never be extrapolated across idle time."""

import sys

import pytest

from experiments.g5.gpu_fanout.diagnostics.clocks import attach_clocks
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.run import arguments


def test_preparation_and_completion_bound_the_window_for_the_entire_batch():
    pub = dict(samples=[[0, 100, 106, 108], [1, 200, 210, 220]])
    rows = [dict(sequence=0, rank=1, host_done_ns=21), dict(sequence=0, rank=2, host_done_ns=50),
            dict(sequence=1, rank=1, host_done_ns=3)]
    attach_clocks(rows, pub, [[98, 101, 200, 300], [102, 103, 400, 800], [109, 116, 450, 710],
                              [120, 123, 600, 900], [143, 145, 500, 900], [204, 205, 510, 900]])
    for row in rows[:2]:
        # A read straddling fill start belongs to neither interval.
        assert row['pre_fill_gpc_hz'] is row['pre_fill_sample_age_ns'] is None
        assert row['clock_samples'] == 2
        assert row['gpc_first_hz'] == 400 and row['first_sample_offset_ns'] == 2
        assert (row['gpc_min_hz'], row['gpc_max_hz']) == (400, 450)
        assert (row['bwmgr_min_hz'], row['bwmgr_max_hz']) == (710, 800)
    assert rows[2]['clock_samples'] == 0 and rows[2]['gpc_min_hz'] is None
    assert rows[2]['gpc_first_hz'] is rows[2]['first_sample_offset_ns'] is None
    assert rows[2]['pre_fill_gpc_hz'] == 500 and rows[2]['pre_fill_sample_age_ns'] == 57


def test_prior_read_must_finish_by_fill_start_and_stays_outside_the_window():
    pub = dict(samples=[[0, 100, 111, 115]])
    rows = [dict(sequence=0, rank=1, host_done_ns=21)]
    attach_clocks(rows, pub, [[95, 100, 315, 800], [103, 116, 900, 900]])
    assert rows[0]['pre_fill_gpc_hz'] == 315 and rows[0]['pre_fill_sample_age_ns'] == 5
    assert rows[0]['clock_samples'] == 1 and rows[0]['gpc_min_hz'] == 900


@pytest.mark.parametrize('samples', [[], [[22, 21, 2, 3]], [[12, 14, 1, 1], [13, 16, 2, 2]]])
def test_malformed_clock_series_is_rejected(samples):
    with pytest.raises(ValueError):
        attach_clocks([], dict(samples=[]), samples)


def test_clock_samples_require_a_trace(monkeypatch, tmp_path):
    argv = ['run', '--output', str(tmp_path), '--build-id', '05', '--trace-clocks',
            '--fast-id', '02', '--packed-fill', '--packed-sum']
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit, match='2'):
        arguments(experimental=True)
    monkeypatch.setattr(sys, 'argv', argv + ['--nsys-trace'])
    _, settings = arguments(experimental=True)
    assert all(c['trace_clocks'] and not c['headline_eligible'] for c in matrix(settings))
