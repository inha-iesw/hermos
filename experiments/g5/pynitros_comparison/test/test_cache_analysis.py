"""Independent timestamp oracles for the strict-versus-cache comparison."""

import pytest

from experiments.g5.pynitros_comparison.import_cache.analysis import analyze_case, compare_stages


def evidence(publisher_rows, reader_rows, *, warmup=0):
    case = dict(name='synthetic', size=1024, subscribers=len(reader_rows), rate_hz=30,
                repeat=1, transport='hermos', rmw='test', warmup=warmup,
                samples=len(publisher_rows) - warmup, period_ns=33333333)
    publisher = dict(samples=publisher_rows, time_namespace='time:[1]', config=case)
    readers = [dict(samples=rows, time_namespace='time:[1]', config=case)
               for rows in reader_rows]
    return case, publisher, readers


def test_critical_stages_follow_the_last_finishing_reader_not_latest_callback():
    case, publisher, readers = evidence([[0, 0, 5, 10]],
                                        [[[0, 12, 100]], [[0, 80, 90]]])
    result = analyze_case(case, publisher, readers)
    assert result['critical_reader']['return_to_callback_ns']['mean'] == 2
    assert result['critical_reader']['callback_to_done_ns']['mean'] == 88
    assert result['critical_reader']['total_ns']['mean'] == 100
    assert result['pooled_readers']['return_to_callback_ns']['mean'] == 36
    assert result['critical_reader_counts'] == [1, 0]


def test_publish_return_overlap_is_retained_as_signed_stage_time():
    result = analyze_case(*evidence([[0, 0, 10, 100]], [[[0, 20, 50]]]))
    assert result['critical_reader']['return_to_callback_ns']['mean'] == -80
    assert result['critical_reader']['return_to_done_ns']['mean'] == -50
    assert result['critical_reader']['total_ns']['mean'] == 50


def test_warmup_is_excluded_and_stage_quantiles_are_not_summed():
    publisher = [[0, 0, 5, 10], [1, 1000, 1001, 1020],
                 [2, 2000, 2001, 2020], [3, 3000, 3001, 3020]]
    readers = [[[0, 100, 900], [1, 1020, 1120],
                [2, 2120, 2120], [3, 3120, 3220]]]
    result = analyze_case(*evidence(publisher, readers, warmup=1))
    stages = result['critical_reader']
    assert stages['total_ns']['count'] == 3
    assert stages['total_ns']['p50'] == 120
    assert sum(stages[key]['p50'] for key in (
        'fill_to_publish_return_ns', 'return_to_callback_ns', 'callback_to_done_ns')) == 220


def test_missing_measured_reader_ids_cannot_form_a_complete_comparison():
    with pytest.raises(ValueError, match='measured IDs'):
        analyze_case(*evidence([[0, 0, 1, 2], [1, 10, 11, 12]], [[[0, 2, 3]]]))


def test_unsent_or_duplicate_ids_are_rejected():
    for rows in ([[1, 2, 3]], [[0, 2, 3], [0, 4, 5]]):
        with pytest.raises(ValueError, match='scheduled|duplicate'):
            analyze_case(*evidence([[0, 0, 1, 2]], [rows]))


def test_clock_namespaces_and_case_identity_must_match():
    case, publisher, readers = evidence([[0, 0, 1, 2]], [[[0, 2, 3]]])
    readers[0]['time_namespace'] = 'time:[2]'
    with pytest.raises(ValueError, match='namespace'):
        analyze_case(case, publisher, readers)
    readers[0]['time_namespace'] = 'time:[1]'
    readers[0]['config'] = dict(case, size=2048)
    with pytest.raises(ValueError, match='case identity'):
        analyze_case(case, publisher, readers)


def test_concurrent_control_drift_is_explicit_not_counted_as_cache_speedup():
    def stage(hermos_done, pynitros_done):
        rows = []
        for repeat in range(1, 4):
            for transport, done in (('hermos', hermos_done), ('pynitros', pynitros_done)):
                case, publisher, readers = evidence([[0, 0, 1, 2]], [[[0, 3, done]]])
                case.update(repeat=repeat, transport=transport, blocks=16, max_reads=16,
                            depth=4, dtype='uint8')
                rows.append(analyze_case(case, publisher, readers))
        return dict(results=rows)

    effect = compare_stages(stage(100, 80), stage(70, 60))[0]['metrics']['total_ns_mean']
    assert effect['h_change_ns'] == -30
    assert effect['py_control_shift_ns'] == -20
    assert effect['strict_gap_ns'] == 20
    assert effect['cache_gap_ns'] == 10
    assert effect['gap_change_ns'] == -10
