"""Joint lossless results must include every repeat in the requested contrast."""

from experiments.g5.gpu_fanout.native.study import aggregate


def sample(arm, i, ns):
    case = dict(name=f'{arm}-{i}', arm=arm, subscribers=1, size=4194304, rate_hz=30, repeat=i)
    reader = dict(publish_call_ns={'p50': 777}, subscriber_resources={'available': False})
    metrics = dict.fromkeys(('p50', 'p95', 'p99'), ns)
    return dict(case=case, per_subscriber=[reader], publisher_resources={'available': False},
                all_subscribers_completion_ns=metrics, completion_spread_ns=metrics,
                fill_to_first_callback_ns=metrics, observed_send_hz=30, lost=0,
                expected_receipts=40, complete=True)


def test_median_is_of_individual_ratios_and_all_repeats_are_required():
    rows = [sample('A', 1, 100), sample('C11', 1, 1), sample('A', 2, 200), sample('C11', 2, 100)]
    _, c11 = aggregate(rows)
    assert c11['p50_ratio'] == 51
    rows[0].update(lost=1, complete=False)
    _, c11 = aggregate(rows)
    assert c11['p50_ratio'] is None


def test_capacity_needs_every_repeat_and_handles_no_common_receipt():
    cases = [sample('D', i, 10) for i in range(2)]
    for i, row in enumerate(cases):
        row['case']['capacity'] = True
        row['capacity'] = dict(sustained=bool(i), pool_full=i, lost_warmup=i, completed_hz=29)
    cases[0]['all_subscribers_completion_ns'] = None
    group, = aggregate(cases)
    assert group['p50_us'] is None
    assert group['sustained'] is False
    assert group['pool_full'] == 1
