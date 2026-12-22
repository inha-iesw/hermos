"""Exercise peer placement without changing the test runner's own execution mask."""
import pytest

from experiments.g5.gpu_fanout.registered_input import analysis, placement


@pytest.mark.parametrize('cpus', ([2, 6], [2, 6, 6], [-1, 6, 10], [2, 6, 11]))
def test_validate_rejects_invalid_assignments(monkeypatch, cpus):
    monkeypatch.setattr(placement.os, 'sched_getaffinity', lambda pid: {2, 6, 10})
    with pytest.raises(ValueError):
        placement.validate(cpus, 2)


def test_validate_accepts_inherited_subset(monkeypatch):
    monkeypatch.setattr(placement.os, 'sched_getaffinity', lambda pid: {0, 2, 6, 10})
    placement.validate([2, 6, 10], 2)


@pytest.mark.parametrize('target', ['gpupeer', 'rclpy_hermos_gpu.launch'])
def test_affinity_is_local_and_applied_before_import(monkeypatch, target):
    events = []
    monkeypatch.setattr(placement.os, 'sched_getaffinity', lambda pid: {2, 6, 10})
    monkeypatch.setattr(placement.os, 'sched_setaffinity', lambda pid, mask: events.append((pid, mask)))
    monkeypatch.setattr(placement.runpy, 'run_module',
                        lambda name, **kw: events.append((name, placement.sys.argv[1:], kw)))
    monkeypatch.setattr(placement.sys, 'argv', ['placement', '6', target, 'config.json', '1'])
    placement.main()
    assert events == [(0, {6}), (target, ['config.json', '1'], {'run_name': '__main__', 'alter_sys': True})]


def test_rejects_mask_drift_in_any_thread():
    peer = dict(placement_before=dict(affinities={'9': [6]}),
                placement_after=dict(affinities={'9': [6], '30': [6]}))
    analysis.verify_mask(peer, 6)
    peer['placement_after']['affinities']['30'] = [6, 7]
    with pytest.raises(ValueError):
        analysis.verify_mask(peer, 6)


def test_cannot_pair_different_placements():
    rows = [dict(rep=1, arm=a, valid=True, e2e_p50_us=1.) for a in ('vanilla', 'bound', 'strict')]
    rows[0]['peer_cpus'] = (2, 6, 10)
    with pytest.raises(ValueError):
        list(analysis.score(rows))


def test_recorded_masks_are_checked_and_kept_with_each_result():
    cfg = dict(subscribers=1, warmup=1, samples=2, rep=1, hz=1, resolution='vga',
               arm='bound', peer_cpus=[2, 6])
    peers = []
    for index, cpu in enumerate(cfg['peer_cpus']):
        stamps = [[i] + [i * 10**9 + index] * (3 if index else 5) for i in range(3)]
        masks = dict(affinities={'5': [cpu]})
        peers.append(dict(config=cfg, index=index, records=stamps, placement_before=masks,
                          placement_after=masks, cpu_start=0, cpu_end=10, end_pss_kib=12))
    result = analysis.summarize(peers)
    assert result['peer_cpus'] == (2, 6) and result['valid']
    peers[1]['placement_after'] = dict(affinities={'5': [2]})
    with pytest.raises(ValueError, match='affinity'):
        analysis.summarize(peers)
