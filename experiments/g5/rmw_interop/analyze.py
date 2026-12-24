"""Verify complete, balanced WP8 pairs and recompute their latency statistics."""

import csv
import json
from math import comb
from pathlib import Path
from statistics import fmean, median, quantiles, stdev
import sys


BASE = 'rmw_fastrtps_cpp'
VARIANT = 'rmw_hermos'
TOPICS = ('fixed', 'image')


def order(pair):
    return [BASE, VARIANT] if pair % 2 else [VARIANT, BASE]


def distribution(ns):
    percentiles = quantiles(ns, n=100, method='inclusive')
    return dict(mean=fmean(ns), p50=median(ns), p95=percentiles[94], p99=percentiles[98])


def compare(base, variant):
    changes = [b - a for a, b in zip(base, variant)]
    worse = sum(delta > 0 for delta in changes)
    n = sum(delta != 0 for delta in changes)
    probability = sum(comb(n, k) for k in range(worse, n + 1)) / 2**n
    return dict(base_ns=fmean(base), variant_ns=fmean(variant),
                base_sd_ns=stdev(base), variant_sd_ns=stdev(variant),
                change_pct=100 * (fmean(variant) / fmean(base) - 1),
                differences_ns=changes, worse_pairs=worse, non_ties=n, p_worse=probability)


def read_trial(directory, protocol, pair, slot, rmw):
    peer = json.loads((directory / 'peer.json').read_text())
    client = json.loads((directory / 'client.json').read_text())
    if (peer['rmw'] != rmw or client['rmw'] != rmw or peer['peer_exit'] != 0 or
            (peer['pair'], peer['slot']) != (pair, slot) or peer['domain'] != client['domain']):
        raise ValueError(f'inconsistent trial metadata in {directory}')
    samples = protocol['samples']
    warmup = protocol['warmup']
    result = dict(rmw=rmw, domain=peer['domain'], pair=pair, slot=slot)
    with (directory / 'samples.csv').open(newline='') as stream:
        rows = csv.DictReader(stream)
        for topic in TOPICS:
            if (client[topic]['received'], client[topic]['warmup']) != (samples, warmup):
                raise ValueError(f'incomplete {topic} delivery in {directory}')
            publish, roundtrip = [], []
            for seq in range(warmup + 1, warmup + samples + 1):
                row = next(rows, None)
                if not row or row['topic'] != topic or int(row['sequence']) != seq:
                    raise ValueError(f'missing or out-of-order {topic} row {seq} in {directory}')
                pub, rtt = int(row['publish_ns']), int(row['roundtrip_ns'])
                if not 0 < pub <= rtt:
                    raise ValueError(f'invalid duration in {directory}')
                publish.append(pub)
                roundtrip.append(rtt)
            result[topic] = dict(publish_ns=distribution(publish),
                                 roundtrip_ns=distribution(roundtrip))
        if next(rows, None) is not None:
            raise ValueError(f'extra samples in {directory}')
    return result


def analyze(root):
    protocol = json.loads((root / 'protocol.json').read_text())
    pairs = protocol['pairs']
    if (pairs < 2 or pairs % 2 or
            protocol['order'] != [order(pair) for pair in range(1, pairs + 1)]):
        raise ValueError('unbalanced or invalid trial order')
    runs = {BASE: [], VARIANT: []}
    for pair, implementations in enumerate(protocol['order'], start=1):
        for slot, rmw in enumerate(implementations, start=1):
            directory = root / f'{pair:02d}-{slot}-{rmw}'
            runs[rmw].append(read_trial(directory, protocol, pair, slot, rmw))
        if runs[BASE][-1]['domain'] != runs[VARIANT][-1]['domain']:
            raise ValueError(f'different domains in pair {pair}')

    summary = {}
    print('topic metric statistic FastDDS_us hermos_us change_pct worse_pairs p_worse')
    for topic in TOPICS:
        for metric in ('publish_ns', 'roundtrip_ns'):
            for stat in ('mean', 'p50', 'p95', 'p99'):
                stats = compare(*([run[topic][metric][stat] for run in runs[rmw]]
                                  for rmw in (BASE, VARIANT)))
                summary[f'{topic}.{metric}.{stat}'] = stats
                print(topic, metric, stat, f"{stats['base_ns'] / 1000:.3f}",
                      f"{stats['variant_ns'] / 1000:.3f}", f"{stats['change_pct']:+.2f}",
                      f"{stats['worse_pairs']}/{pairs}", f"{stats['p_worse']:.4f}")
    report = dict(runs=runs, summary=summary)
    (root / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    analyze(Path(sys.argv[1]))
