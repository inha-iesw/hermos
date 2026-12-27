"""Measure readiness only in an explicitly instrumented all-reader run."""

import pytest

from experiments.g5.gpu_fanout.analysis import analyze_fanout, pair_key, paired_effects
from experiments.g5.gpu_fanout.native.matrix import comparisons, matrix
from experiments.g5.gpu_fanout.native.run import report
from experiments.g5.gpu_fanout.run import arguments, protocol
from experiments.g5.gpu_latency.costs.readiness import readiness_observer


def test_observer_waits_on_the_bound_stream_only_when_requested(monkeypatch):
    calls = []
    stream = object()

    class Event:
        def record(self, selected):
            assert selected is stream
            calls.append('record')

        def synchronize(self):
            calls.append('sync')

    def now():
        calls.append('host')
        return 255

    monkeypatch.setattr('experiments.g5.gpu_latency.costs.readiness.time.monotonic_ns', now)
    peer = dict(role='subscriber', config={})
    assert readiness_observer(peer, stream, Event()) is None
    peer['config']['ready_diagnostics'] = True
    assert readiness_observer(dict(peer, role='publisher'), stream, None) is None
    assert 'gpu_ready_ns' not in peer
    observe = readiness_observer(peer, stream, Event())
    observe()
    assert calls == ['record', 'sync', 'host']
    assert peer['gpu_ready_ns'] == [255]


def records():
    settings = protocol(subscribers=(2,), rates=(5,), samples=2, warmup=1, repeats=1)
    cases = matrix(settings | dict(ready_diagnostics=True))
    starts = [i * 200000000 for i in range(3)]
    publisher = dict(time_namespace='host', samples=[
        [i, start, start+5, start+10] for i, start in enumerate(starts)])
    readers = [dict(time_namespace='host',
                    samples=[[i, start+20, start+done] for i, start in enumerate(starts)],
                    gpu_ready_ns=[start + (21 if i == 0 else ready) for i, start in enumerate(starts)])
               for ready, done in ((50, 120), (65, 95))]
    return settings, cases, publisher, readers


def test_ready_and_done_may_have_different_last_readers_and_no_eligible_ratios(tmp_path):
    settings, cases, publisher, readers = records()
    results = [analyze_fanout(case, publisher, readers) for case in cases]
    for ordinary, row in zip(matrix(settings), results):
        assert pair_key(ordinary) != pair_key(row['case'])
        assert row['all_subscribers_ready_ns']['count'] == 2
        assert row['all_subscribers_ready_ns']['p95'] == 65
        assert row['last_ready_to_last_done_ns']['p50'] == 55
        assert row['ready_spread_ns']['p50'] == 15
    group, = comparisons(results)
    assert not group['factorial_valid'] and not group['vanilla_speedup']
    assert group['target_ns'] is group['effects_ns'] is None
    pair, = paired_effects(results[:2])
    assert not pair['valid']
    report(results, tmp_path, settings | dict(ready_diagnostics=True))
    assert 'All-reader readiness' in (tmp_path / 'report.md').read_text()


@pytest.mark.parametrize('fault', ['missing', 'short', 'early', 'late', 'bool', 'publisher', 'unexpected'])
def test_bad_or_unrequested_ready_marker_fails_replay(fault):
    settings, cases, pub, readers = records()
    case = cases[0]
    if fault == 'missing':
        del readers[0]['gpu_ready_ns']
    elif fault == 'short':
        readers[0]['gpu_ready_ns'].pop()
    elif fault == 'publisher':
        pub['gpu_ready_ns'] = []
    elif fault == 'unexpected':
        case = matrix(settings)[0]
    else:
        readers[0]['gpu_ready_ns'][0] = {'early': 19, 'late': 121, 'bool': True}[fault]
    with pytest.raises(ValueError, match='readiness'):
        analyze_fanout(case, pub, readers)


def test_missing_receipts_keep_only_the_same_ids_for_readiness():
    _, cases, pub, readers = records()
    readers[1]['samples'].pop(1)
    readers[1]['gpu_ready_ns'].pop(1)
    row = analyze_fanout(cases[0], pub, readers)
    assert not row['complete'] and row['all_subscribers_ready_ns']['count'] == 1


def test_ready_diagnostics_can_use_both_vanilla_controls(monkeypatch):
    monkeypatch.setattr('sys.argv', ['native', '--build-id', '05', '--output', '/tmp/new',
                                    '--ready-diagnostics', '--dds-shm', '--reuse-staging'])
    _, settings = arguments(experimental=True)
    assert settings['ready_diagnostics'] and settings['dds_shm'] and settings['reuse_staging']
    assert all(case['headline_eligible'] is False for case in matrix(settings))


@pytest.mark.parametrize('other', ['--receiver-costs', '--resource-diagnostics'])
def test_probes_cannot_be_mixed(monkeypatch, other):
    monkeypatch.setattr('sys.argv', ['native', '--build-id', '05', '--output', '/tmp/new',
                                    '--ready-diagnostics', other])
    with pytest.raises(SystemExit):
        arguments(experimental=True)
