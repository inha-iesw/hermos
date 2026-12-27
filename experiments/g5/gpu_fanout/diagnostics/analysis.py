"""Same-ID CLOCK_MONOTONIC spans for local GPU work, with no payload transport."""

from ..analysis import timing


def summarize(case, peers):
    """Separate host start/submit skew, observed completion gaps and post-event work."""
    count = case['readers']
    if len(peers) != count or {peer['reader'] for peer in peers} != set(range(count)):
        raise ValueError('missing or duplicate reader')
    namespace = peers[0]['time_namespace']
    if not namespace or any(peer['time_namespace'] != namespace for peer in peers):
        raise ValueError('inconsistent monotonic clock namespaces')
    expected_pids = count if case['mode'] == 'processes' else 1
    if (len({peer['pid'] for peer in peers}) != expected_pids or
            len({peer['tid'] for peer in peers}) != count):
        raise ValueError('unexpected thread or process topology')
    if (any(not peer['stream'] for peer in peers) or
            len({(peer['pid'], peer['stream']) for peer in peers}) != count):
        raise ValueError('readers must use distinct explicit streams within each process')
    total = case['warmup'] + case['samples']
    for peer in peers:
        if len(peer['samples']) != total:
            raise ValueError('missing scheduled sample')
        previous = 0
        for index, row in enumerate(peer['samples']):
            if (len(row) != 5 or any(type(v) is not int for v in row) or row[0] != index or
                    row[1] < previous or row[1:] != sorted(row[1:])):
                raise ValueError('invalid sequence or clock order')
            previous = row[-1]

    starts, start_skew, submit_skew, first_done, all_done, spread, gaps = [], [], [], [], [], [], []
    launch, wait, post = [], [], []
    submitted = 0
    for index in range(case['warmup'], total):
        rows = [peer['samples'][index] for peer in peers]
        start = min(row[1] for row in rows)
        starts.append(start)
        start_skew.append(max(row[1] for row in rows) - start)
        issued = [row[2] for row in rows]
        submit_skew.append(max(issued) - min(issued))
        done = sorted(row[3] for row in rows)
        submitted += max(issued) <= done[0]
        first_done.append(done[0] - start)
        all_done.append(done[-1] - start)
        spread.append(done[-1] - done[0])
        gaps.extend(b - a for a, b in zip(done, done[1:]))
        for _, entered, recorded, observed, finished in rows:
            launch.append(recorded - entered)
            wait.append(observed - recorded)
            post.append(finished - observed)
    duration = starts[-1] - starts[0]
    return dict(all_done_ns=timing(all_done), first_done_ns=timing(first_done),
                completion_spread_ns=timing(spread), adjacent_completion_gap_ns=timing(gaps),
                start_spread_ns=timing(start_skew), submit_spread_ns=timing(submit_skew),
                launch_ns=timing(launch), event_wait_ns=timing(wait), post_completion_ns=timing(post),
                all_submitted_by_first_done=submitted,
                observed_hz=(len(starts) - 1) * 1e9 / duration if duration else None)
