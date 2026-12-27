"""Re-audit raw stages, then summarize all repeats without selecting successful pairs."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from statistics import median
import sys

from .audit import audit
from .matrix import comparisons, QUANTILES


def _cpu(window):
    if window.get('complete_window') and window.get('excludes_warmup_collection'):
        return window['cpu_seconds_per_observed_row'] * 1e6


def _med(values):
    values = list(values)
    return round(median(values), 4) if values and None not in values else None


def _readers(row):
    values = [_cpu(sub['subscriber_resources']) for sub in row['per_subscriber']]
    return sum(values) if None not in values else None


def aggregate(rows):
    """One stage has a fixed protocol. A speedup needs every repeat of the arm and A."""
    groups = defaultdict(list)
    for row in rows:
        case = row['case']
        groups[case['subscribers'], case['rate_hz']].append(row)
    output = []
    for (n, hz), group in sorted(groups.items()):
        pairs = comparisons(group)
        for arm in sorted({row['case']['arm'] for row in group}):
            samples = [row for row in group if row['case']['arm'] == arm]
            capacities = [row['capacity'] for row in samples if 'capacity' in row]
            item = dict(readers=n, offered=hz, arm=arm, repeats=len(samples),
                        expected=sum(row['expected_receipts'] for row in samples),
                        lost=sum(row['lost'] for row in samples),
                        send_hz=_med(row['observed_send_hz'] for row in samples),
                        sustained=all(x['sustained'] for x in capacities) if capacities else None,
                        minimum_completed_hz=min((x['completed_hz'] for x in capacities), default=None),
                        lost_warmup=sum(x['lost_warmup'] for x in capacities) if capacities else None,
                        pool_full=sum(x['pool_full'] for x in capacities) if capacities else None)
            for key in QUANTILES:
                item[key + '_us'] = _med(
                    row['all_subscribers_completion_ns'][key] / 1000
                    if row['all_subscribers_completion_ns'] else None for row in samples)
                item[key + '_ratio'] = _med(
                    effect['vanilla_speedup'].get(arm, {}).get(key) for effect in pairs)
            item['publish_us'] = _med(row['per_subscriber'][0]['publish_call_ns']['p50'] / 1000
                                      for row in samples)
            for name, key in (('first_us', 'fill_to_first_callback_ns'), ('spread_us', 'completion_spread_ns')):
                item[name] = _med(row[key]['p50'] / 1000 if row[key] else None for row in samples)
            item['publisher_cpu_us'] = _med(_cpu(row['publisher_resources']) for row in samples)
            item['readers_cpu_us'] = _med(_readers(row) for row in samples)
            output.append(item)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stages', type=Path, nargs='+')
    args = parser.parse_args()
    writer = None
    for stage in args.stages:
        audit(stage)
        raw = json.loads((stage / 'results/summary.json').read_text())
        if 'build_id' not in raw['protocol']:
            parser.error('requires a --native fanout stage')
        for group in aggregate(raw['results']):
            row = dict(stage=stage.name, size=raw['protocol']['size'], **group)
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=list(row), lineterminator='\n')
                writer.writeheader()
            writer.writerow(row)


if __name__ == '__main__':
    main()
