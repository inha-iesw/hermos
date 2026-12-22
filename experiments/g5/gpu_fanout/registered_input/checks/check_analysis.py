"""Reject incomplete telemetry and support independent multi-reader completion."""
import pytest
from experiments.g5.gpu_fanout.registered_input.analysis import before_after, summarize, score


def case(arm='vanilla', period=1000000):
    config = dict(arm=arm, samples=3, warmup=1, hz=1000, rep=1, subscribers=2,
                  resolution='vga')
    result = []
    for i in range(3):
        records = []
        for seq in range(4):
            t = seq * period
            duration = (seq + 1 if i == 1 else 5 - seq) * 1000
            records.append([seq, t, t + 50, t + 100, t + 150, t + 200] if not i else
                           [seq, t + 200, t + 400, t + duration])
        result.append(dict(index=i, config=config, records=records,
                           cpu_start=10, cpu_end=5010, end_pss_kib=128))
    return result


def test_last_reader_joined_by_id():
    peers = case()
    peers[2]['records'].reverse()
    row = summarize(peers)
    assert row['valid'] and row['e2e_p50_us'] == 3 and row['all_done_p50_us'] == 4
    assert row['send_mean_us'] == .2 and row['e2e_mean_us'] == 3
    assert row['ready_submission_p50_us'] == .4 and row['check_p50_us'] == 2.6


@pytest.mark.parametrize('seq', [0, 3])
def test_loss_including_warmup_invalidates_trial(seq):
    peers = case()
    del peers[2]['records'][seq]
    assert not summarize(peers)['valid']


def test_late_sender():
    assert not summarize(case(period=1100000))['valid']


def test_regressing_publisher_clock_between_samples():
    peers = case()
    peers[0]['records'][2][1:] = peers[0]['records'][1][1:]
    with pytest.raises(ValueError, match='publisher'):
        summarize(peers)


def test_duplicate():
    peers = case()
    peers[1]['records'][2] = peers[1]['records'][1]
    with pytest.raises(ValueError):
        summarize(peers)


def test_no_speedup_for_one_invalid_pair():
    rows = [dict(arm=arm, valid=(i != 2 or arm == 'vanilla'), rep=i, e2e_p50_us=us)
            for i in range(1, 4) for arm, us in [('vanilla', 100), ('strict', 10), ('bound', 1)]]
    assert all(row['ratio_median'] is None for row in score(rows))
    result, = before_after(rows)
    assert result['valid'] == 2 and 'mean_delta_pct' not in result


def test_all_repeats_required():
    rows = [dict(arm=arm, valid=True, rep=i, e2e_p50_us=us) for i in range(1, 4)
            for arm, us in [('vanilla', 100), ('strict', 10), ('bound', 1 if i < 3 else 3)]]
    candidate, = [r for r in score(rows) if r['arm'] == 'bound']
    assert candidate['ratio_median'] == 100 and not candidate['all_50x']


def test_inconsistent_workloads_are_not_comparable():
    rows = [summarize(case(arm)) for arm in ('vanilla', 'strict', 'bound')]
    rows[1]['samples'] += 1
    with pytest.raises(ValueError, match='input or rate mismatch'):
        list(score(rows))


@pytest.mark.parametrize('key', ['native_reader', 'serialized_destroy', 'sync_ready'])
def test_inconsistent_experiment_options_are_not_comparable(key):
    rows = [summarize(case(arm)) for arm in ('vanilla', 'strict', 'bound')]
    rows[1][key] = True
    with pytest.raises(ValueError, match='input or rate mismatch'):
        list(score(rows))


def test_native_reader_requires_complete_warmup_comparison():
    peers = case('bound')
    peers[0]['config']['native_reader'] = True
    for peer in peers[1:]:
        peer.update(descriptor_reads=4, compared_descriptors=1)
    assert summarize(peers)['native_reader']
    peers[1]['compared_descriptors'] = 0
    with pytest.raises(ValueError, match='descriptor'):
        summarize(peers)


def test_stock_path_cannot_use_the_experimental_reader():
    peers = case('strict')
    peers[0]['config']['native_reader'] = True
    peers[1].update(descriptor_reads=4, compared_descriptors=1)
    with pytest.raises(ValueError, match='descriptor'):
        summarize(peers)


def synced_case():
    peers = case()
    peers[0]['config']['sync_ready'] = True
    for peer in peers[1:]:
        peer['stream_ready'] = [[seq, submitted + peer['index'] * 100]
                                for seq, _, submitted, _ in reversed(peer['records'])]
    return peers


def test_readiness_clock_keeps_the_complete_payload_check():
    row = summarize(synced_case())
    assert row['stream_ready_p50_us'] == .55
    assert row['all_ready_p50_us'] == .6
    assert row['e2e_p50_us'] == 3 and row['all_done_p50_us'] == 4


@pytest.mark.parametrize('bad', ['before', 'after', 'duplicate', 'missing'])
def test_missing_or_invalid_sync_is_not_a_sample(bad):
    peers = synced_case()
    times = peers[1]['stream_ready']
    if bad == 'before':
        times[-1][1] = 399
    elif bad == 'after':
        times[-1][1] = 1001
    elif bad == 'duplicate':
        times[-1] = times[0]
    else:
        times.pop()
    with pytest.raises(ValueError, match='stream'):
        summarize(peers)


def generated_case(arm='direct'):
    peers = case(arm)
    peers[0]['config']['compare_producer'] = True
    peers[0]['frame_begin'] = [r[1] - 1000 for r in peers[0]['records']]
    return peers


def test_producer_includes_loan_and_generation_even_when_ready_time_is_fast():
    row = summarize(generated_case())
    assert row['generate_p50_us'] == 1
    assert row['frame_send_p50_us'] == 1.2
    assert row['frame_done_p50_us'] == 4 and row['frame_all_done_p50_us'] == 5
    assert row['e2e_p50_us'] == 3
    assert row['producer_hz'] == 1000


def test_generation_rate_must_match_even_if_ready_rate_matches():
    peers = generated_case()
    peers[0]['frame_begin'][1] -= 100000
    row = summarize(peers)
    assert row['achieved_hz'] == 1000 and row['producer_hz'] < 980
    assert not row['valid']


@pytest.mark.parametrize('bad', ['missing', 'late', 'overlap'])
def test_generation_clock_must_precede_ready_inside_correct_frame(bad):
    peers = generated_case()
    starts = peers[0]['frame_begin']
    if bad == 'missing':
        starts.pop()
    elif bad == 'late':
        starts[1] += 1001
    else:
        starts[1] = 100
    with pytest.raises(ValueError, match='production'):
        summarize(peers)


def test_extra_arm_requires_matched_production_clocks_on_every_path():
    rows = [summarize(generated_case(arm)) for arm in ('vanilla', 'strict', 'bound', 'direct')]
    assert {r['arm'] for r in score(rows)} == {'strict', 'bound', 'direct'}
    assert {r['candidate'] for r in before_after(rows)} == {'bound', 'direct'}
    with pytest.raises(ValueError):
        list(score(rows[:3]))
    with pytest.raises(ValueError):
        list(score([summarize(case()), *rows[1:]]))


def test_change_compares_against_stock_and_excludes_ties_from_sign_test():
    rows = [dict(arm=arm, rep=i, valid=True, publish_mean_us=cost)
            for i in range(1, 4) for arm, cost in (
                ('vanilla', 100), ('strict', 10), ('bound', 10 if i == 1 else 13))]
    row, = before_after(rows)
    assert row['slower'] == 2 and row['non_tied'] == 2 and row['p_increase'] == .25
    assert row['mean_delta_pct'] == pytest.approx(20)
    assert row['delta_sd'] == pytest.approx(3**.5)


def test_equal_costs_are_not_statistical_evidence():
    rows = [dict(arm=arm, rep=1, valid=True, e2e_mean_us=2.)
            for arm in ('vanilla', 'strict', 'bound')]
    row, = before_after(rows)
    assert row['p_increase'] is None and row['delta_sd'] is None
