"""Same-message timing and independent-repeat oracles for publisher batching."""

import json

import pytest

from experiments.g5.pynitros_comparison.publisher_batch.analysis import (
    analyze_run, group_runs, inspect_stage, report)


def evidence(durations=(100, 200), *, arm='baseline', repeat=1, warmup=0):
    case = dict(name=f'{arm}-{repeat}', size=65536, subscribers=1, rate_hz=30,
                rmw='test', repeat=repeat, warmup=warmup, samples=len(durations) - warmup,
                period_ns=33333333, batch_arm=arm,
                transport='pynitros' if arm == 'pynitros' else 'hermos')
    publisher = dict(samples=[], time_namespace='time:[1]', config=case)
    subscriber = dict(samples=[], time_namespace='time:[1]', config=case)
    for sequence, duration in enumerate(durations):
        start = sequence * 10000000
        publisher['samples'].append([sequence, start, start + 10, start + 10 + duration])
        subscriber['samples'].append([sequence, start + 20 + duration, start + 30 + duration])
    for peer in (publisher, subscriber):
        peer['loaded_objects'] = [f'/ws/install/{arm}/native.so']
        for key in ('resources_before', 'resources_after'):
            peer[key] = dict(threads=[dict(cpu_affinity=[0, 1])])
    return case, publisher, subscriber


def settings(**changes):
    return dict(sizes=[65536], subscribers=[1], repeats=1, samples=2, warmup=0,
                rate_hz=30, rmw='test', period_ns=33333333, **changes)


def rows(*, baseline=(100, 200), candidate=(50, 100), pynitros=(80, 120)):
    return [analyze_run(*evidence(values, arm=arm))
            for arm, values in (('baseline', baseline), ('candidate', candidate),
                                ('pynitros', pynitros))]


def test_publication_quantile_uses_joint_messages_not_summed_quantiles():
    case, pub, sub = evidence((100, 800))
    pub['samples'] = [[0, 0, 800, 900], [1, 1000, 1100, 1900]]
    sub['samples'] = [[0, 910, 920], [1, 1910, 1920]]
    row = analyze_run(case, pub, sub)
    assert row['stages']['publish_stage_ns']['p99'] == 900
    assert row['stages']['publish_stage_ns']['p90'] == 900
    assert row['stages']['before_publish_ns']['p99'] + row['stages']['publish_ns']['p99'] > 1500


def test_warmup_is_excluded_and_receiver_overlap_remains_signed():
    case, pub, sub = evidence((9000000, 100, 200), warmup=1)
    sub['samples'][1] = [1, 10000020, 10000030]
    row = analyze_run(case, pub, sub)
    assert row['stages']['publish_ns']['count'] == 2
    assert row['stages']['publish_ns']['p90'] == 190
    assert row['publish_tail']['at_least_1ms_count'] == 0
    assert row['samples'][0]['return_to_callback_ns'] == -90
    assert row['samples'][0]['after_publish_ns'] == -80
    assert row['samples'][0]['callback_to_done_ns'] == 10


@pytest.mark.parametrize('change,match', [
    (lambda peer: peer['samples'].pop(), 'incomplete'),
    (lambda peer: peer['samples'].append(peer['samples'][0]), 'duplicate'),
    (lambda peer: peer.update(time_namespace='time:[2]'), 'namespace'),
])
def test_invalid_receipts_cannot_be_analyzed(change, match):
    case, pub, sub = evidence()
    change(sub)
    with pytest.raises(ValueError, match=match):
        analyze_run(case, pub, sub)


def test_grouping_retains_both_controls_and_acceptance_criteria():
    groups, effects, acceptance = group_runs(rows(), settings())
    assert len(groups) == 3 and len(effects) == 2
    against_baseline = next(row for row in effects if row['reference_arm'] == 'baseline')
    assert against_baseline['change_ns']['publish_stage_ns']['p50'] == -75
    assert acceptance['publication_p50_lower_in_all_pairs']
    assert acceptance['candidate_publish_at_least_1ms_count'] == 0
    assert acceptance['observed_tail_criterion_pass']
    assert all(row['pooled_stages']['publish_ns']['count'] == 2 for row in groups)


def test_tail_failure_does_not_erase_p50_improvement():
    values = rows(baseline=(2000000, 4000000), candidate=(10, 1000000))
    _, _, acceptance = group_runs(values, settings())
    assert acceptance['publication_p50_lower_in_all_pairs']
    assert acceptance['candidate_publish_at_least_1ms_count'] == 1
    assert not acceptance['observed_tail_criterion_pass']


def test_duplicate_and_missing_arms_or_workloads_fail_closed():
    values = rows()
    for invalid in (values[:-1], values + [values[0]]):
        with pytest.raises(ValueError, match='matrix|duplicate'):
            group_runs(invalid, settings())
    protocol = settings()
    protocol['sizes'].append(4194304)
    with pytest.raises(ValueError, match='matrix'):
        group_runs(values, protocol)


def test_different_workload_or_affinity_cannot_be_paired():
    values = rows()
    values[1]['case']['period_ns'] += 1
    with pytest.raises(ValueError, match='protocol'):
        group_runs(values, settings())
    values = rows()
    values[1]['case']['publisher_cpu'] = 5
    with pytest.raises(ValueError, match='unpinned'):
        group_runs(values, settings())


def test_run_medians_and_pooled_tail_are_separate_summaries():
    values = [analyze_run(*evidence(durations, arm=arm, repeat=repeat))
              for arm in ('baseline', 'candidate', 'pynitros')
              for repeat, durations in ((1, (10, 10)), (2, (20, 20)), (3, (30, 1000)))]
    protocol = settings()
    protocol['repeats'] = 3
    groups, _, _ = group_runs(values, protocol)
    assert groups[0]['median_run_stages']['publish_ns']['p99'] == 20
    assert groups[0]['pooled_stages']['publish_ns']['p99'] > 900


def stage(tmp_path):
    cases = []
    artifacts = {}
    for arm in ('baseline', 'candidate', 'pynitros'):
        case, publisher, subscriber = evidence(arm=arm)
        cases.append(case)
        directory = tmp_path / case['name']
        directory.mkdir()
        for name, peer in (('publisher', publisher), ('subscriber-1', subscriber)):
            (directory / f'{name}.json').write_text(json.dumps(peer))
        teardown = dict(verified_teardown=True, teardown_complete=True, echild=True,
                        peer_failed=False, returncodes=[0, 0], descendants=[])
        (directory / 'teardown.json').write_text(json.dumps(teardown))
        artifacts[f'install/{arm}/native.so'] = 'a' * 64
    manifest = dict(protocol=settings(), cases=cases)
    (tmp_path / 'protocol.json').write_text(json.dumps(manifest))
    provenance = dict(source_sha256={}, artifact_sha256=artifacts, cpu_affinity=[0, 1],
                      batch_install_prefixes={arm: f'/ws/install/{arm}'
                                              for arm in ('baseline', 'candidate', 'pynitros')})
    for name in ('provenance.json', 'provenance-end.json'):
        (tmp_path / name).write_text(json.dumps(provenance))
    return tmp_path


def test_offline_audit_rejoins_raw_and_checks_all_thread_affinities(tmp_path):
    root = stage(tmp_path)
    data = inspect_stage(root)
    assert len(data['runs']) == 3
    peer_path = root / 'candidate-1/subscriber-1.json'
    peer = json.loads(peer_path.read_text())
    peer['resources_after']['threads'][0]['cpu_affinity'] = [1]
    peer_path.write_text(json.dumps(peer))
    with pytest.raises(ValueError, match='affinity'):
        inspect_stage(root)


def test_offline_audit_rejects_diagnostics_and_changed_provenance(tmp_path):
    root = stage(tmp_path)
    manifest_path = root / 'protocol.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['protocol']['timing_diagnostics'] = True
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='diagnostic'):
        inspect_stage(root)
    manifest['protocol']['timing_diagnostics'] = False
    manifest_path.write_text(json.dumps(manifest))
    (root / 'provenance-end.json').write_text('{}')
    with pytest.raises(ValueError, match='identity changed'):
        inspect_stage(root)


def test_union_of_known_artifacts_cannot_hide_a_swapped_arm(tmp_path):
    root = stage(tmp_path)
    path = root / 'candidate-1/publisher.json'
    peer = json.loads(path.read_text())
    peer['loaded_objects'] = ['/ws/install/baseline/native.so']
    path.write_text(json.dumps(peer))
    with pytest.raises(ValueError, match='different comparison arm'):
        inspect_stage(root)


def test_interim_report_handles_partial_and_loss_results(tmp_path):
    case, _, _ = evidence()
    report([dict(case=case, complete=False, received=[1], observed_send_hz=29.9,
                 all_subscribers_completion_ns=dict(mean=10, p99=20))], tmp_path, settings())
    text = (tmp_path / 'report.md').read_text()
    assert 'Interim' in text and 'False' in text
    assert not (tmp_path / 'provenance-end.json').exists()
