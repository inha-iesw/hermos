"""Compare subscriber placement with a fixed publisher and matched receive timestamps."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

from experiments.g5.cpu_latency.analysis import analyze, _distribution
from experiments.g5.pynitros_comparison.import_cache.analysis import load_stage
from experiments.g5.pynitros_comparison.publisher_affinity.analysis import verify_threads


STAGES = ('before_publish_ns', 'publish_ns', 'return_to_callback_ns',
          'callback_to_done_ns', 'return_to_done_ns', 'total_ns')
STATS = ('mean', 'p50', 'p90', 'p99')
RECEIVE = ('return_to_callback_ns', 'callback_to_done_ns')


def distribution(values):
    """Use the existing (n-1)*q interpolation convention for p90 as well."""
    result = _distribution(values)
    ordered = sorted(values)
    position = (len(ordered) - 1) * 0.9
    left = int(position)
    right = min(left + 1, len(ordered) - 1)
    result['p90'] = ordered[left] + (ordered[right] - ordered[left]) * (position - left)
    return result


def verify_placement(case, publisher, subscriber, inherited):
    verify_threads(publisher, [case['publisher_cpu']])
    cpu = case['subscriber_cpu']
    verify_threads(subscriber, inherited if cpu is None else [cpu])


def sample_stages(case, publisher, subscriber):
    """Preserve same-ID tail stages; callback-to-done includes host work and waits."""
    if case['subscribers'] != 1:
        raise ValueError('subscriber affinity analysis requires one reader')
    checked = analyze(publisher, subscriber, warmup=case['warmup'], samples=case['samples'])
    if not checked['complete']:
        raise ValueError('incomplete subscriber affinity case')
    sent = {row[0]: row[1:] for row in publisher['samples']}
    received = {row[0]: row[1:] for row in subscriber['samples']}
    samples = []
    for sequence in range(case['warmup'], case['warmup'] + case['samples']):
        start, entered, returned = sent[sequence]
        callback, done = received[sequence]
        samples.append(dict(sequence=sequence, before_publish_ns=entered - start,
                            publish_ns=returned - entered,
                            return_to_callback_ns=callback - returned,
                            callback_to_done_ns=done - callback, return_to_done_ns=done - returned,
                            total_ns=done - start))
    stages = {key: distribution([row[key] for row in samples]) for key in STAGES}
    tail = []
    for row in samples:
        if row['total_ns'] >= stages['total_ns']['p99']:
            elevated = {key: row[key] >= stages[key]['p90'] for key in RECEIVE}
            tail.append(dict(row, receive_stages_at_least_p90=elevated))
    return dict(case=case, stages=stages, samples=samples, total_p99_samples=tail,
                both_receive_stages_at_least_p90_in_total_tail=sum(
                    all(row['receive_stages_at_least_p90'].values()) for row in tail))


def group_results(rows, *, repeats):
    """Keep both CPU policies in the key and require a matched unbound subscriber."""
    publishers = {row['case']['publisher_cpu'] for row in rows}
    if len(publishers) != 1 or any(type(cpu) is not int or cpu < 0 for cpu in publishers):
        raise ValueError('publisher CPU must remain fixed throughout the comparison')
    grouped, paired = {}, {}
    for row in rows:
        case = row['case']
        key = (case['size'], case['transport'], case['publisher_cpu'], case['subscriber_cpu'])
        group = grouped.setdefault(key, {})
        if case['repeat'] in group:
            raise ValueError('duplicate subscriber affinity repeat')
        group[case['repeat']] = row
        paired.setdefault((*key[:-1], case['repeat']), {})[case['subscriber_cpu']] = row
    aggregates = []
    for key, indexed in sorted(grouped.items(), key=lambda item: str(item[0])):
        if set(indexed) != set(range(1, repeats + 1)):
            raise ValueError('missing subscriber affinity repeat')
        values = list(indexed.values())
        aggregates.append(dict(
            zip(('size', 'transport', 'publisher_cpu', 'subscriber_cpu'), key),
            stages={name: {stat: median(row['stages'][name][stat] for row in values)
                           for stat in STATS} for name in STAGES},
            pooled_stages={name: distribution([sample[name] for row in values
                                              for sample in row['samples']]) for name in STAGES}))
    effects = []
    for key, modes in sorted(paired.items()):
        if None not in modes or len(modes) != 2:
            raise ValueError('each pinned subscriber requires exactly one unbound control')
        cpu = next(value for value in modes if value is not None)
        retained = [{k: v for k, v in row['case'].items()
                     if k not in ('name', 'topic', 'subscriber_cpu')} for row in modes.values()]
        if retained[0] != retained[1]:
            raise ValueError('paired subscriber workloads differ')
        effects.append(dict(
            zip(('size', 'transport', 'publisher_cpu', 'repeat'), key), subscriber_cpu=cpu,
            change_ns={name: {stat: modes[cpu]['stages'][name][stat] -
                              modes[None]['stages'][name][stat] for stat in STATS}
                       for name in STAGES}))
    return aggregates, effects


def inspect_stage(root):
    evidence = load_stage(root)
    rows = []
    for item in evidence['results']:
        case = item['case']
        records = []
        for role in ('publisher', 'subscriber-1'):
            name = f"{case['name']}/{role}.json"
            raw = (root / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != evidence['input_sha256'][name]:
                raise ValueError('raw subscriber affinity input changed during analysis')
            records.append(json.loads(raw))
        verify_placement(case, *records, evidence['provenance']['cpu_affinity'])
        rows.append(sample_stages(case, *records))
    protocol = evidence['protocol']
    expected = len(protocol['sizes']) * protocol['repeats'] * 4
    if (len(rows) != expected or protocol['subscribers'] != [1] or
            {row['case']['transport'] for row in rows} != {'hermos', 'pynitros'}):
        raise ValueError('incomplete subscriber affinity workload matrix')
    groups, effects = group_results(rows, repeats=protocol['repeats'])
    return dict(evidence=evidence, runs=rows, aggregates=groups, paired_effects=effects)


def report(data):
    lines = ['# Subscriber affinity with a fixed publisher', '',
             'The first table pools all measured IDs across repeats of one condition. '
             'Cells are p50 / p90 / p99 in ms, interpolated at (n-1)*q. '
             'Publisher and subscriber affinity are separate grouping axes.', '',
             '| Bytes / transport | Publisher / subscriber CPU | Stage | Pooled p50 / p90 / p99 |',
             '|---|---|---|---:|']
    for row in data['aggregates']:
        for name in STAGES:
            values = ' / '.join(f"{row['pooled_stages'][name][stat]/1e6:.3f}"
                                for stat in ('p50', 'p90', 'p99'))
            lines.append(f"| {row['size']} / {row['transport']} | {row['publisher_cpu']} / "
                         f"{row['subscriber_cpu']} | {name} | {values} |")
    lines += ['', 'The next table preserves individual runs. Tail co-occurrence counts total-p99 '
              'messages where both receive stages meet their own run p90; it is descriptive.', '',
              '| Case | Return→callback p90 | Callback→done p99 | Return→done p99 | Total p99 | '
              'Both receive stages ≥p90 / total-tail IDs |', '|---|---:|---:|---:|---:|---:|']
    for row in data['runs']:
        fields = (('return_to_callback_ns', 'p90'), ('callback_to_done_ns', 'p99'),
                  ('return_to_done_ns', 'p99'), ('total_ns', 'p99'))
        values = ' | '.join(f"{row['stages'][name][stat]/1e6:.3f}" for name, stat in fields)
        lines.append(f"| {row['case']['name']} | {values} | "
                     f"{row['both_receive_stages_at_least_p90_in_total_tail']} / "
                     f"{len(row['total_p99_samples'])} |")
    lines += ['', 'Repeat-matched changes are pinned subscriber minus unbound subscriber (ms).', '',
              '| Bytes / transport / repeat | Return→callback p90 | Callback→done p99 | '
              'Return→done p99 | Total p99 |', '|---|---:|---:|---:|---:|']
    for row in data['paired_effects']:
        values = ' | '.join(f"{row['change_ns'][name][stat]/1e6:+.3f}"
                            for name, stat in fields)
        lines.append(f"| {row['size']} / {row['transport']} / {row['repeat']} | {values} |")
    lines += ['', 'JSON retains run-level mean/p50/p90/p99, medians of run statistics, pooled '
              'distributions and same-ID receive durations for every total≥empirical-p99 message. '
              'Quantiles of separate stages must not be added. Return→callback can be negative.',
              '',
              'Callback→done includes host execution, map, GPU work and synchronization; it is '
              'not pure GPU time. PyNITROS and HERM0S callback-entry boundaries differ. '
              'Affinity changes scheduling, migration, locality and frequency/idle behavior '
              'together; this comparison does not uniquely identify notifier or CPU-idle causes. '
              'Before/after snapshots verify every observed thread but do not trace every instant. '
              'With 300 samples per run, p99 remains exploratory.', '']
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
