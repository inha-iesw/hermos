"""Offered-rate sweeps. Record pressure on the fixed pool without hiding skipped ticks."""

from ..analysis import matched_rates


def outcome(result, publisher, subscribers):
    """Qualify a complete run against offered rate, including warmup, queueing and tail drain.

    Completion throughput uses IDs seen by every reader. Charge the longer of
    the offered interval or wall time through the final observed return / GPU
    completion, so drift and late delivery cannot improve the reported rate.
    """
    case = result['case']
    warmup, samples = case['warmup'], case['samples']
    sends = publisher['samples']
    full = publisher['pool_full']
    previous = -1
    for seq, timestamp in full:
        if (case['transport'] != 'hermos' or type(seq) is not int or type(timestamp) is not int or
                not 0 <= seq < len(sends) or not previous < timestamp <= sends[seq][1] or
                (seq and timestamp < sends[seq-1][3])):
            raise ValueError('inconsistent pool exhaustion evidence')
        previous = timestamp
    missing = 0
    end = sends[-1][3]
    reordered = 0
    for peer in subscribers:
        ids = [row[0] for row in peer['samples']]
        missing += warmup - sum(seq < warmup for seq in ids)
        reordered += sum(b < a for a, b in zip(ids, ids[1:]))
        if ids:
            end = max(end, max(row[2] for row in peer['samples']))
    duration = max(samples * case['period_ns'], end - sends[warmup][1])
    hz = len(result['all_subscribers_received_ids']) * 1e9 / duration
    sustained = (result['complete'] and not missing and not full and not reordered and
                 matched_rates([result]) and hz >= 0.99 * case['rate_hz'])
    return dict(sustained=sustained, lost_warmup=missing, pool_full=len(full),
                reordered=reordered, completed_hz=hz, elapsed_ns=duration,
                reader_mib_s=hz * case['size'] * case['subscribers'] / (1 << 20))
