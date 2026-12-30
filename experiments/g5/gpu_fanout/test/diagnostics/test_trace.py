"""Keep Nsight observations separate from uninstrumented comparisons and replays."""

import json
import sys

import pytest

from experiments.g5.gpu_fanout.analysis import paired_effects, pair_key
from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.run import arguments, protocol


def settings():
    return dict(protocol(subscribers=(1,), rates=(2,), repeats=1), arms=['A', 'C11'],
                nsys_trace=True, packed_fill=True, packed_sum=True, fast_id='02')


def test_trace_selects_both_transports_and_suppresses_all_speedups():
    cases = matrix(settings())
    assert [c['arm'] for c in cases] == ['A', 'C11']
    assert all(c['nsys_trace'] and c['headline_eligible'] is False for c in cases)
    assert pair_key(cases[0]) != pair_key(dict(cases[0], nsys_trace=False))
    rows = [dict(case=c, complete=True, observed_send_hz=2,
                 all_subscribers_completion_ns=dict.fromkeys(('p50', 'p95', 'p99', 'mean'), 123))
            for c in cases]
    effect, = comparisons(rows)
    assert not effect['vanilla_speedup'] and effect['target_ns'] is None
    assert not paired_effects(rows)[0]['valid']


@pytest.mark.parametrize('conflict', ['--capacity', '--resource-diagnostics', '--receiver-costs',
                                      '--ready-diagnostics'])
def test_trace_cannot_mix_with_other_diagnostics(monkeypatch, tmp_path, conflict):
    monkeypatch.setattr(sys, 'argv', ['fanout', '--output', str(tmp_path), '--build-id', '05',
                                     '--fast-id', '02', '--packed-fill', '--packed-sum',
                                     '--nsys-trace', conflict])
    with pytest.raises(SystemExit, match='2'):
        arguments(experimental=True)


def test_trace_requires_the_known_paired_kernels():
    with pytest.raises(ValueError, match='packed'):
        matrix(dict(settings(), packed_fill=False))


def test_trace_arguments_are_forwarded_to_the_matrix(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', ['fanout', '--output', str(tmp_path), '--build-id', '05',
                                     '--fast-id', '02', '--packed-fill', '--packed-sum',
                                     '--nsys-trace', '--arms', 'A', 'C11'])
    _, options = arguments(experimental=True)
    assert options['nsys_trace']


def test_lost_nsys_peer_or_failed_cleanup_invalidates_the_diagnostic(tmp_path, monkeypatch):
    from experiments.g5.gpu_fanout.diagnostics import timeline, trace

    monkeypatch.setattr(timeline, 'timeline', lambda database, records: [])
    isolation = dict(before=dict(ipc='old', mnt='old'), after=dict(ipc='new', mnt='new'),
                     no_new_privs=True, uid=10)
    worker = dict(isolation=isolation, diagnostic_only=True, command_exit_code=0,
                  descendants=[dict(returncode=0)], echild=True)
    records = [dict(pid=41), dict(pid=42)]
    group = dict(registered=True, confirmed_dead=True, cleanup='complete',
                 returncodes=[0, 0], peers=records)
    (tmp_path / 'group').mkdir()
    (tmp_path / 'trace.sqlite').touch()

    def check(w=worker, g=group):
        (tmp_path / 'diagnostic.json').write_text(json.dumps(w))
        (tmp_path / 'group/recovery.json').write_text(json.dumps(dict(epochs=[g])))
        trace.verify_trace(tmp_path, records)

    check()
    for bad in (dict(echild=False), dict(command_exit_code=70), dict(descendants=[dict(returncode=1)]),
                dict(descendants=[dict(returncode=None)])):
        with pytest.raises(ValueError):
            check(w=worker | bad)
    for bad in (dict(peers=records[::-1]), dict(cleanup='failed'), dict(returncodes=[0, -15]),
                dict(registered=False), dict(confirmed_dead=False)):
        with pytest.raises(ValueError):
            check(g=group | bad)
