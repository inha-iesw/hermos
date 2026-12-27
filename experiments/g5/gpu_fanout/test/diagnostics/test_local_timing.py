"""The diagnostic compares the same local GPU operation across execution models."""

import pytest

from experiments.g5.gpu_fanout.diagnostics.analysis import summarize


def observations():
    case = dict(mode='processes', readers=2, samples=2, warmup=1, rate_hz=5)
    # [id, start, submitted, completion observed, after validation]
    first = [[0, 0, 1, 90, 91], [1, 100, 105, 140, 160], [2, 200, 204, 290, 300]]
    last = [[0, 0, 1, 2, 3], [1, 101, 111, 151, 162], [2, 230, 260, 265, 270]]
    peers = [dict(reader=i, time_namespace='time:[1]', pid=i+1, tid=i+5, stream=100, samples=rows)
             for i, rows in enumerate((first, last))]
    return case, peers


def test_same_id_last_completion_excludes_warmup_and_post_timestamp_diagnostics():
    result = summarize(*observations())
    assert result['all_done_ns']['count'] == 2
    assert result['all_done_ns']['p50'] == (51 + 90) / 2
    assert result['all_done_ns']['p95'] == pytest.approx(88.05)
    assert result['all_done_ns']['p99'] == pytest.approx(89.61)
    assert result['completion_spread_ns']['p50'] == 18
    assert result['adjacent_completion_gap_ns']['p50'] == 18
    assert result['start_spread_ns']['max'] == 30
    assert result['submit_spread_ns']['max'] == 56
    assert result['all_submitted_by_first_done'] == 2
    assert result['post_completion_ns']['max'] == 20
    assert result['observed_hz'] == 1e7


def test_single_reader_has_no_adjacent_gap_or_inferred_rate_for_one_sample():
    case, peers = observations()
    case.update(readers=1, samples=1, mode='threads', rate_hz=0)
    peers[0]['samples'].pop()
    result = summarize(case, peers[:1])
    assert result['adjacent_completion_gap_ns'] is None
    assert result['completion_spread_ns']['mean'] == 0
    assert result['observed_hz'] is None


def test_completion_order_is_independent_of_reader_number():
    case, peers = observations()
    peers[1]['samples'][2] = [2, 300, 302, 305, 310]
    assert summarize(case, peers)['all_submitted_by_first_done'] == 1


def test_threads_must_use_separate_streams_in_the_same_process():
    case, peers = observations()
    case['mode'] = 'threads'
    peers[1]['pid'] = peers[0]['pid']
    with pytest.raises(ValueError, match='stream'):
        summarize(case, peers)
    peers[1]['stream'] += 1
    assert summarize(case, peers)['all_submitted_by_first_done'] == 2


@pytest.mark.parametrize('defect', ['missing', 'duplicate', 'reversed', 'overlap', 'negative',
                                    'namespace', 'reader', 'pid', 'tid', 'thread_pid', 'count'])
def test_invalid_local_evidence_fails_closed(defect):
    case, peers = observations()
    last = peers[-1]
    if defect == 'missing':
        last['samples'].pop()
    elif defect == 'duplicate':
        last['samples'][1][0] = 0
    elif defect == 'reversed':
        last['samples'][1][2] = 99
    elif defect == 'overlap':
        last['samples'][1][-1] = 231
    elif defect == 'negative':
        last['samples'][0][1] = -1
    elif defect == 'namespace':
        last['time_namespace'] = 'time:[2]'
    elif defect == 'reader':
        last['reader'] = 0
    elif defect == 'pid':
        last['pid'] = peers[0]['pid']
    elif defect == 'tid':
        last['tid'] = peers[0]['tid']
    elif defect == 'thread_pid':
        case['mode'] = 'threads'
    else:
        peers.pop()
    with pytest.raises(ValueError):
        summarize(case, peers)
