"""Analyze within-session publisher affinity pairs without adding stage quantiles."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

from experiments.g5.cpu_latency.analysis import analyze, _distribution
from experiments.g5.pynitros_comparison.import_cache.analysis import load_stage


STAGES = ('before_publish_ns', 'publish_ns', 'after_publish_ns', 'total_ns')


def runs(ids):
    result = []
    for sequence in ids:
        if result and sequence == result[-1][1] + 1:
            result[-1][1] = sequence
            result[-1][2] += 1
        else:
            result.append([sequence, sequence, 1])
    return result


def verify_threads(record, expected):
    """Check every observed thread before and after the timed workload."""
    for field in ('resources_before', 'resources_after'):
        threads = record.get(field, {}).get('threads')
        if not threads:
            raise ValueError('thread affinity snapshot missing')
        if any(thread.get('cpu_affinity') != expected for thread in threads):
            raise ValueError(f'thread affinity differs from {expected}')


def sample_stages(case, publisher, subscriber):
    """Keep signed post-publish time and identify stages at the same total-tail IDs."""
    if case['subscribers'] != 1:
        raise ValueError('publisher affinity analysis requires one reader')
    checked = analyze(publisher, subscriber, warmup=case['warmup'], samples=case['samples'])
    if not checked['complete']:
        raise ValueError('incomplete affinity case')
    sent = {row[0]: row[1:] for row in publisher['samples']}
    received = {row[0]: row[1:] for row in subscriber['samples']}
    samples = []
    for sequence in range(case['warmup'], case['warmup'] + case['samples']):
        start, entered, returned = sent[sequence]
        done = received[sequence][1]
        samples.append(dict(sequence=sequence, before_publish_ns=entered - start,
                            publish_ns=returned - entered, after_publish_ns=done - returned,
                            total_ns=done - start))
    distributions = {key: _distribution([row[key] for row in samples]) for key in STAGES}
    tail_ids = [row['sequence'] for row in samples if row['publish_ns'] >= 1000000]
    band_ids = [row['sequence'] for row in samples if 1000000 <= row['publish_ns'] < 1100000]
    total_tail = []
    for row in samples:
        if row['total_ns'] >= distributions['total_ns']['p99']:
            shares = {key: row[key] / row['total_ns'] if row['total_ns'] else None
                      for key in STAGES[:-1]}
            total_tail.append(dict(row, stage_shares=shares))
    return dict(case=case, stages=distributions, samples=samples,
                publish_tail=dict(at_least_1ms_count=len(tail_ids),
                                  band_1_to_1_1ms_count=len(band_ids),
                                  at_least_1ms_runs=runs(tail_ids),
                                  band_1_to_1_1ms_runs=runs(band_ids)),
                total_p99_samples=total_tail)


def group_results(rows, *, repeats):
    """Preserve mode identity and compare each pinned run to its same-repeat control."""
    grouped, paired = {}, {}
    for row in rows:
        case = row['case']
        key = (case['size'], case['transport'], case['publisher_cpu'])
        group = grouped.setdefault(key, {})
        if case['repeat'] in group:
            raise ValueError('duplicate affinity repeat')
        group[case['repeat']] = row
        paired.setdefault((case['size'], case['transport'], case['repeat']), {})[
            case['publisher_cpu']] = row
    aggregates = []
    for (size, transport, cpu), indexed in sorted(grouped.items(), key=lambda item: str(item[0])):
        if set(indexed) != set(range(1, repeats + 1)):
            raise ValueError('missing affinity repeat')
        values = list(indexed.values())
        aggregates.append(dict(
            size=size, transport=transport, publisher_cpu=cpu,
            stages={key: {stat: median(row['stages'][key][stat] for row in values)
                          for stat in ('mean', 'p50', 'p99')} for key in STAGES},
            pooled_publish_ns=_distribution([sample['publish_ns'] for row in values
                                             for sample in row['samples']]),
            at_least_1ms_count=sum(row['publish_tail']['at_least_1ms_count'] for row in values),
            band_1_to_1_1ms_count=sum(
                row['publish_tail']['band_1_to_1_1ms_count'] for row in values)))
    effects = []
    for (size, transport, repeat), modes in sorted(paired.items()):
        if None not in modes or len(modes) != 2:
            raise ValueError('each pinned run requires exactly one unbound control')
        cpu = next(value for value in modes if value is not None)
        effects.append(dict(size=size, transport=transport, repeat=repeat, publisher_cpu=cpu,
                            change_ns={key: {stat: modes[cpu]['stages'][key][stat] -
                                             modes[None]['stages'][key][stat]
                                             for stat in ('mean', 'p50', 'p99')}
                                       for key in STAGES}))
    return aggregates, effects


def inspect_stage(root):
    """Reuse source/receipt validation and retain the exact historical artifact linkage."""
    evidence = load_stage(root)
    rows = []
    for item in evidence['results']:
        case = item['case']
        records = []
        for role in ('publisher', 'subscriber-1'):
            name = f"{case['name']}/{role}.json"
            raw = (root / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != evidence['input_sha256'][name]:
                raise ValueError('raw affinity input changed during analysis')
            records.append(json.loads(raw))
        inherited = evidence['provenance']['cpu_affinity']
        cpu = case['publisher_cpu']
        verify_threads(records[0], inherited if cpu is None else [cpu])
        verify_threads(records[1], inherited)
        rows.append(sample_stages(case, *records))
    groups, effects = group_results(rows, repeats=evidence['protocol']['repeats'])
    return dict(evidence=evidence, runs=rows, aggregates=groups, paired_effects=effects)


def report(data):
    lines = ['# Publisher CPU affinity comparison', '',
             'Each row summarizes independent runs of one workload, transport and affinity. '
             'Stage columns are medians of run mean / p50 / p99 (ms), not sums of quantiles. '
             'After-publish time is signed because a reader may complete before publish returns.',
             '',
             '| Bytes | Transport | Publisher CPU | Before publish | Publish call | '
             'Return→GPU done | Total |', '|---:|---|---|---:|---:|---:|---:|']
    for row in data['aggregates']:
        cells = [' / '.join(f"{row['stages'][key][stat]/1e6:.3f}"
                            for stat in ('mean', 'p50', 'p99')) for key in STAGES]
        lines.append(f"| {row['size']} | {row['transport']} | {row['publisher_cpu']} | " +
                     ' | '.join(cells) + ' |')
    lines += ['', 'The next table pools publish-call samples across repeats; it is a different '
              'aggregation. The narrow band is [1.0, 1.1) ms. Consecutive-ID runs remain separated '
              'by case in JSON.', '',
              '| Bytes | Transport | CPU | Samples | Pooled publish p50 / p99 ms | ≥1 ms | '
              '[1.0, 1.1) ms |', '|---:|---|---|---:|---:|---:|---:|']
    for row in data['aggregates']:
        timing = row['pooled_publish_ns']
        lines.append(f"| {row['size']} | {row['transport']} | {row['publisher_cpu']} | "
                     f"{timing['count']} | {timing['p50']/1e6:.3f} / {timing['p99']/1e6:.3f} | "
                     f"{row['at_least_1ms_count']} | {row['band_1_to_1_1ms_count']} |")
    lines += ['', 'Repeat-matched differences below are pinned minus unbound, in milliseconds.', '',
              '| Bytes | Transport | Repeat | Publish mean / p99 change | '
              'Total mean / p99 change |', '|---:|---|---:|---:|---:|']
    for row in data['paired_effects']:
        cells = [' / '.join(f"{row['change_ns'][key][stat]/1e6:+.3f}" for stat in ('mean', 'p99'))
                 for key in ('publish_ns', 'total_ns')]
        lines.append(f"| {row['size']} | {row['transport']} | {row['repeat']} | " +
                     ' | '.join(cells) + ' |')
    lines += ['', 'JSON retains each run\'s total≥empirical-p99 message IDs and that same '
              'message\'s before-publish, publish, after-publish durations and shares. These '
              'identify observed tail locations without subtracting unrelated quantiles.', '',
              'All observed publisher threads match the selected affinity before/after the run; '
              'subscriber affinity remains the inherited set. Snapshots do not trace every '
              'instant. Pinning changes migration, cache locality, scheduling and frequency/idle '
              'behavior together. A lower tail supports an affinity effect but does not uniquely '
              'prove CPU idle-exit latency. Three 300-sample runs give exploratory p99 estimates.',
              '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output must be a fresh directory')
    data = inspect_stage(args.results)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'analysis.json').write_text(json.dumps(data, indent=2) + '\n')
    (args.output / 'report.md').write_text(report(data))
    print(json.dumps(dict(output=str(args.output.resolve()), cases=len(data['runs']),
                          paired_effects=len(data['paired_effects']))))


if __name__ == '__main__':
    main()
