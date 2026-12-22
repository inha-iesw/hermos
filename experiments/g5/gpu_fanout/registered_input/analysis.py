"""Summarize matched trials after checking receipt, pacing and teardown."""
import csv
import json
from math import comb
from pathlib import Path
from statistics import fmean, median, stdev
import sys

import numpy as np


def verify_mask(peer, cpu):
    """Require the same single CPU for every observed thread before and after the trial."""
    for sample in ('placement_before', 'placement_after'):
        masks = peer[sample]['affinities']
        if not masks or any(mask != [cpu] for mask in masks.values()):
            raise ValueError(f'worker affinity differs from requested CPU {cpu}')


def summarize(peers):
    """Report per-reader percentiles and the slowest reader for each frame."""
    cfg = peers[0]['config']
    n = cfg['subscribers']
    warm = cfg['warmup']
    expected = set(range(warm + cfg['samples']))
    measured = expected - set(range(warm))
    if len(peers) != 1 + n:
        raise ValueError('incomplete peer group')
    if 'peer_cpus' in cfg:
        cpus = cfg['peer_cpus']
        if len(cpus) != len(peers) or len(set(cpus)) != len(cpus):
            raise ValueError('invalid peer placement')
        for peer, cpu in zip(peers, cpus):
            verify_mask(peer, cpu)
    keys = []
    ready_times = []
    for i, peer in enumerate(peers):
        if peer['config'] != cfg or peer['index'] != i:
            raise ValueError('inconsistent peer metadata')
        ids = [r[0] for r in peer['records']]
        if len(set(ids)) != len(ids) or not set(ids) <= expected:
            raise ValueError('duplicate or invalid frame')
        if cfg.get('native_reader') and cfg['arm'] in ('bound', 'direct') and i:
            if (peer.get('descriptor_reads') != len(ids)
                    or peer.get('compared_descriptors') != min(len(ids), warm)):
                raise ValueError('incomplete native descriptor comparison')
        elif 'descriptor_reads' in peer or 'compared_descriptors' in peer:
            raise ValueError('unexpected native descriptor reader')
        if i and cfg.get('sync_ready'):
            stamps = peer.get('stream_ready', [])
            ready = dict(stamps)
            if len(stamps) != len(ids) or set(ready) != set(ids):
                raise ValueError('missing or duplicate stream completion')
            if any(not submitted <= ready[seq] <= done for seq, _, submitted, done in peer['records']):
                raise ValueError('out-of-order stream completion')
            ready_times.append([ready[seq] for seq in sorted(measured) if seq in ready])
        elif 'stream_ready' in peer:
            raise ValueError('unexpected stream completion probe')
        keys.append(set(ids))
    pub = np.asarray(peers[0]['records'], dtype=np.int64)
    if (list(pub[:, 0]) != sorted(expected) or np.any(np.diff(pub[:, 1:], axis=1) < 0)
            or np.any(np.diff(pub[:, 1]) <= 0) or np.any(pub[1:, 1] < pub[:-1, 5])):
        raise ValueError('incomplete or out-of-order publisher record')
    sent = pub[warm:]
    if cfg.get('compare_producer'):
        begin = np.asarray(peers[0].get('frame_begin', []), dtype=np.int64)
        if (begin.shape != pub[:, 1].shape or np.any(begin > pub[:, 1])
                or np.any(begin[1:] < pub[:-1, 5])):
            raise ValueError('invalid frame production clock')
        begin = begin[warm:]
    elif cfg['arm'] == 'direct' or 'frame_begin' in peers[0]:
        raise ValueError('unexpected production path')
    rate = (len(sent) - 1) * 1e9 / (sent[-1, 1] - sent[0, 1])
    row = {k: cfg[k] for k in ('resolution', 'hz', 'samples', 'warmup', 'subscribers', 'rep', 'arm')}
    if 'peer_cpus' in cfg:
        row['peer_cpus'] = tuple(cfg['peer_cpus'])
    for option in ('native_reader', 'serialized_destroy', 'sync_ready', 'compare_producer'):
        if cfg.get(option):
            row[option] = True
    row.update(expected=len(measured) * n, delivered=sum(len(k & measured) for k in keys[1:]),
               warm_missing=sum(len(expected - k - measured) for k in keys[1:]),
               achieved_hz=rate, valid=all(k == expected for k in keys) and abs(rate / cfg['hz'] - 1) <= .02)
    if cfg.get('compare_producer'):
        row['producer_hz'] = (len(begin) - 1) * 1e9 / (begin[-1] - begin[0])
        row['valid'] = row['valid'] and abs(row['producer_hz'] / cfg['hz'] - 1) <= .02
    if not row['valid']:
        return row

    def quantiles(name, times):
        row[f'{name}_mean_us'] = float(np.mean(times) / 1000)
        quant = np.median(np.percentile(times, [50, 95, 99], axis=1), axis=1) / 1000
        for q, us in zip((50, 95, 99), quant):
            row[f'{name}_p{q}_us'] = float(us)

    for name, first, last in [('send', 1, 5), ('prepare', 1, 4), ('publish', 4, 5)]:
        quantiles(name, [sent[:, last] - sent[:, first]])
    subs = np.asarray([sorted(p['records'])[warm:] for p in peers[1:]], dtype=np.int64)
    start = sent[:, 1]
    entry, submitted, done = (subs[:, :, i] for i in (1, 2, 3))
    if np.any(entry < start) or np.any(submitted < entry) or np.any(done < submitted):
        raise ValueError('out-of-order subscriber timestamps')
    quantiles('callback', entry - start)
    quantiles('ready_submission', submitted - start)
    if ready_times:
        completed = np.asarray(ready_times, dtype=np.int64) - start
        quantiles('stream_ready', completed)
        quantiles('all_ready', [np.max(completed, axis=0)])
    quantiles('check', done - submitted)
    quantiles('access', done - entry)
    quantiles('e2e', done - start)
    quantiles('all_done', [np.max(done - start, axis=0)])
    if cfg.get('compare_producer'):
        quantiles('generate', [start - begin])
        quantiles('frame_send', [sent[:, 5] - begin])
        quantiles('frame_done', done - begin)
        quantiles('frame_all_done', [np.max(done - begin, axis=0)])
    row['cpu_per_send_us'] = sum(p['cpu_end'] - p['cpu_start'] for p in peers) / len(sent) / 1000
    row['end_pss_mib'] = sum(p['end_pss_kib'] for p in peers) / 1024
    row['bind_us'] = peers[0].get('bind_ns', 0) / 1000
    return row


def _candidates(rows):
    return ('bound', 'direct') if rows[0].get('compare_producer') else ('bound',)


def _matched(rows, reference, candidate):
    by_key = {(r['rep'], r['arm']): r for r in rows}
    repeats = sorted({r['rep'] for r in rows})
    design = {(i, a) for i in range(1, len(repeats) + 1) for a in ('vanilla', 'strict', *_candidates(rows))}
    if set(by_key) != design or len(by_key) != len(rows):
        raise ValueError('missing or repeated trial')
    common = ('resolution', 'samples', 'warmup', 'hz', 'subscribers', 'peer_cpus',
              'native_reader', 'serialized_destroy', 'sync_ready', 'compare_producer')
    if len({tuple(r.get(k) for k in common) for r in rows}) != 1:
        raise ValueError('input or rate mismatch')
    metrics = {k for r in rows for k in r if k.endswith(('_us', '_mib')) and k != 'bind_us'}
    pairs = [(by_key[i, reference], by_key[i, candidate]) for i in repeats]
    for metric in sorted(metrics):
        values = [(a[metric], b[metric]) for a, b in pairs if a['valid'] and b['valid']]
        yield metric, len(repeats), values


def score(rows):
    """Withhold the entire comparison when a repeat for that arm is invalid."""
    for arm in ('strict', *_candidates(rows)):
        for metric, count, values in _matched(rows, 'vanilla', arm):
            result = dict(arm=arm, metric=metric, valid=len(values), trials=count,
                          ratio_median=None, all_50x=False)
            if len(values) == count and all(b > 0 for _, b in values):
                ratios = [a / b for a, b in values]
                result.update(vanilla=median(a for a, b in values),
                              hermos=median(b for a, b in values),
                              ratio_min=min(ratios), ratio_median=median(ratios), ratio_max=max(ratios),
                              hits=sum(ratio >= 50 for ratio in ratios),
                              all_50x=len(ratios) >= 3 and min(ratios) >= 50)
            yield result


def before_after(rows):
    """Compare candidates to stock HERM0S using paired runs as the sampling unit."""
    for candidate in _candidates(rows):
        yield from _change(rows, candidate)


def _change(rows, candidate):
    for metric, count, values in _matched(rows, 'strict', candidate):
        result = dict(metric=metric, valid=len(values), trials=count)
        if rows[0].get('compare_producer'):
            result['candidate'] = candidate
        if len(values) == count:
            deltas = [b - a for a, b in values]
            n = sum(d != 0 for d in deltas)
            k = sum(d > 0 for d in deltas)
            probability = sum(comb(n, j) for j in range(k, n + 1)) / 2**n if n else None
            old, new = (fmean(column) for column in zip(*values))
            result.update(old_mean=old, new_mean=new, mean_delta_pct=100 * (new / old - 1) if old else None,
                          delta_mean=fmean(deltas), delta_sd=stdev(deltas) if count > 1 else None,
                          slower=k, non_tied=n, p_increase=probability)
        yield result


def write(path, rows):
    with path.open('w') as out:
        writer = csv.DictWriter(out, sorted({k for r in rows for k in r}))
        writer.writeheader()
        writer.writerows(rows)


def main(path):
    session = json.loads((path / 'device-session.json').read_text())
    assert session['runner_exit_code'] == session['test_exit_code'] in (0, 2)
    assert session['owned_module_unloaded'] and session['rmmod_exit_code'] == 0
    assert session['refcount_before_unload'] == 0
    assert 'input hashes verified' in (path / 'device-tests.log').read_text()
    rows = []
    for case in sorted((path / 'results').iterdir()):
        cfg = json.loads((case / 'config.json').read_text())
        teardown = json.loads((case / 'teardown.json').read_text())
        assert teardown['verified_teardown'] and not any(teardown['returncodes'])
        peers = [json.loads((case / f'peer-{i}.json').read_text()) for i in range(cfg['subscribers'] + 1)]
        assert peers[0]['config'] == cfg
        if cfg.get('serialized_destroy'):
            from node_close import verify
            verify(case, peers)
        if cfg['arm'] == 'bound':
            pub = peers[0]
            assert pub['rejected_layouts'] == 4 and pub['rejected_stream'] and pub['bind_ns'] > 0
        rows.append(summarize(peers))
    comparisons = list(score(rows))
    write(path / 'per_run.csv', rows)
    write(path / 'scorecard.csv', comparisons)
    write(path / 'before_after.csv', list(before_after(rows)))
    for row in comparisons:
        if row['all_50x']:
            print(row['arm'], row['metric'], '50x every repeat', round(row['ratio_median'], 2))
    return 0 if all(r['valid'] for r in rows) else 2


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
