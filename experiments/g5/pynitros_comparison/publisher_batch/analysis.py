"""Audit unpinned publisher batching with same-message stages and separate run tails."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

from experiments.g5.cpu_latency.analysis import _distribution
from experiments.g5.pynitros_comparison.import_cache.analysis import load_stage
from experiments.g5.pynitros_comparison.publisher_affinity.analysis import (
    sample_stages, verify_threads)


ARMS = ('baseline', 'candidate', 'pynitros')
STAGES = ('before_publish_ns', 'publish_ns', 'publish_stage_ns', 'return_to_callback_ns',
          'callback_to_done_ns', 'after_publish_ns', 'total_ns')
STATS = ('mean', 'p50', 'p90', 'p99', 'max')


def distribution(values):
    """Use the existing linear quantiles and add p90 with the same interpolation."""
    result = _distribution(values)
    ordered = sorted(values)
    position = (len(ordered) - 1) * 0.9
    left = int(position)
    right = min(left + 1, len(ordered) - 1)
    result['p90'] = ordered[left] + (ordered[right] - ordered[left]) * (position - left)
    return result


def analyze_run(case, publisher, subscriber):
    """Join each scheduled ID before computing publication and receiver quantiles."""
    namespace = publisher.get('time_namespace')
    if not namespace or subscriber.get('time_namespace') != namespace:
        raise ValueError('peer clock namespace mismatch')
    if any(peer.get('config') != case for peer in (publisher, subscriber)):
        raise ValueError('peer case identity differs from manifest')
    result = sample_stages(case, publisher, subscriber)
    sent = {row[0]: row[1:] for row in publisher['samples']}
    received = {row[0]: row[1:] for row in subscriber['samples']}
    for sample in result['samples']:
        start, _, returned = sent[sample['sequence']]
        entered, done = received[sample['sequence']]
        sample.update(publish_stage_ns=returned - start,
                      return_to_callback_ns=entered - returned,
                      callback_to_done_ns=done - entered)
    result['stages'] = {key: distribution([sample[key] for sample in result['samples']])
                        for key in STAGES}
    return result


def group_runs(rows, protocol):
    """Require every arm/repeat and retain paired effects separately from pooled samples."""
    if protocol.get('timing_diagnostics') or protocol.get('resource_diagnostics'):
        raise ValueError('diagnostic runs are not performance evidence')
    if protocol['subscribers'] != [1]:
        raise ValueError('publisher batching protocol requires one subscriber')
    expected = {(size, repeat, arm) for size in protocol['sizes']
                for repeat in range(1, protocol['repeats'] + 1) for arm in ARMS}
    indexed = {}
    fields = ('samples', 'warmup', 'rate_hz', 'period_ns', 'rmw', 'blocks', 'max_reads',
              'depth', 'dtype', 'descriptor_bytes', 'retained_bytes_per_read')
    for row in rows:
        case = row['case']
        key = (case['size'], case['repeat'], case['batch_arm'])
        if key in indexed:
            raise ValueError('duplicate size/arm/repeat')
        if case.get('publisher_cpu') is not None or case.get('subscriber_cpu') is not None:
            raise ValueError('publisher batching comparison requires unpinned peers')
        if case.get('timing_diagnostics') or case.get('resource_diagnostics'):
            raise ValueError('diagnostic case is not performance evidence')
        transport = 'pynitros' if case['batch_arm'] == 'pynitros' else 'hermos'
        if (case['subscribers'] != 1 or case['transport'] != transport or
                any(case.get(field) != protocol[field] for field in fields if field in protocol)):
            raise ValueError('case differs from the frozen measurement protocol')
        indexed[key] = row
    if set(indexed) != expected:
        raise ValueError('incomplete or unexpected size/arm/repeat matrix')
    aggregates, effects = [], []
    for size in protocol['sizes']:
        for arm in ARMS:
            values = [indexed[size, repeat, arm] for repeat in range(1, protocol['repeats'] + 1)]
            aggregates.append(dict(
                size=size, batch_arm=arm, repeats=[row['case']['repeat'] for row in values],
                median_run_stages={key: {stat: median(row['stages'][key][stat] for row in values)
                                         for stat in STATS} for key in STAGES},
                pooled_stages={key: distribution([sample[key] for row in values
                                                  for sample in row['samples']]) for key in STAGES},
                publish_at_least_1ms_count=sum(
                    row['publish_tail']['at_least_1ms_count'] for row in values)))
        for repeat in range(1, protocol['repeats'] + 1):
            candidate = indexed[size, repeat, 'candidate']
            for reference_arm in ('baseline', 'pynitros'):
                reference = indexed[size, repeat, reference_arm]
                effects.append(dict(
                    size=size, repeat=repeat, reference_arm=reference_arm,
                    change_ns={key: {stat: candidate['stages'][key][stat] -
                                     reference['stages'][key][stat] for stat in STATS}
                               for key in STAGES},
                    publication_p50_lower=(candidate['stages']['publish_stage_ns']['p50'] <
                                           reference['stages']['publish_stage_ns']['p50'])))
    pairs = [row for row in effects if row['reference_arm'] == 'baseline']
    tail_count = sum(row['publish_at_least_1ms_count'] for row in aggregates
                     if row['batch_arm'] == 'candidate')
    acceptance = dict(
        baseline_pairs=len(pairs),
        publication_p50_lower_pairs=sum(row['publication_p50_lower'] for row in pairs),
        publication_p50_lower_in_all_pairs=all(row['publication_p50_lower'] for row in pairs),
        candidate_publish_at_least_1ms_count=tail_count,
        observed_tail_criterion_pass=tail_count == 0,
        scope='Observed runs only; zero samples >=1 ms is not an OS scheduling guarantee.')
    return aggregates, effects, acceptance


def inspect_stage(root):
    """Recheck raw receipts, provenance, arm identity and every observed thread affinity."""
    evidence = load_stage(root)
    protocol = evidence['protocol']
    if protocol.get('timing_diagnostics'):
        raise ValueError('diagnostic runs are not performance evidence')
    provenance = evidence['provenance']
    prefixes = provenance['batch_install_prefixes']
    rows = []
    for entry in evidence['results']:
        case = entry['case']
        records = []
        for role in ('publisher', 'subscriber-1'):
            name = f"{case['name']}/{role}.json"
            raw = (root / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != evidence['input_sha256'][name]:
                raise ValueError('raw input changed during analysis')
            peer = json.loads(raw)
            verify_threads(peer, provenance['cpu_affinity'])
            prefix = Path(prefixes[case['batch_arm']])
            paths = set(peer['loaded_objects']) | set(peer.get('competitor_modules', {}))
            if any(not Path(path).is_relative_to(prefix) for path in paths):
                raise ValueError('peer loaded artifacts from a different comparison arm')
            records.append(peer)
        row = analyze_run(case, *records)
        row['publisher_resources'] = entry['publisher_resources']
        row['subscriber_resources'] = entry['subscriber_resources']
        rows.append(row)
    aggregates, effects, acceptance = group_runs(rows, protocol)
    return dict(evidence=evidence, runs=rows, aggregates=aggregates, paired_effects=effects,
                acceptance=acceptance)


def report(results, output, protocol):
    """Write a loss-aware interim table while the shared matrix runner is still running."""
    lines = ['# Publisher batching comparison — Interim', '',
             'Raw validation and paired acceptance are computed after the final provenance '
             'snapshot. These rows retain incomplete runs; they do not establish acceptance.', '',
             '| Case | Complete | Receipts | Total mean / p99 ms | Sender Hz |',
             '|---|---|---|---:|---:|']
    for row in results:
        timing = row['all_subscribers_completion_ns']
        value = f"{timing['mean']/1e6:.3f} / {timing['p99']/1e6:.3f}" if timing else 'N/A'
        rate = row['observed_send_hz']
        rate_text = f'{rate:.3f}' if rate is not None else 'N/A'
        lines.append(f"| {row['case']['name']} | {row['complete']} | {row['received']} | "
                     f'{value} | {rate_text} |')
    (output / 'report.md').write_text('\n'.join(lines) + '\n')


def render_report(data):
    """Label run summaries, pooled quantiles and observed tail criteria independently."""
    lines = ['# Publisher batching: cache baseline, candidate and PyNITROS', '',
             'All peers are unpinned. Stage cells below are medians of independent run '
             'mean / p50 / p90 / p99 / max, in milliseconds. Publication means fill start '
             'through publish return, computed for each message before taking quantiles. '
             'No stage quantiles are added. Full distributions and raw joins are in JSON.', '',
             '| Bytes | Arm | Publication | publish() | Return→GPU done | Total |',
             '|---:|---|---:|---:|---:|---:|']
    display = ('publish_stage_ns', 'publish_ns', 'after_publish_ns', 'total_ns')
    for row in data['aggregates']:
        cells = [' / '.join(f"{row['median_run_stages'][key][stat]/1e6:.3f}" for stat in STATS)
                 for key in display]
        lines.append(f"| {row['size']} | {row['batch_arm']} | " + ' | '.join(cells) + ' |')
    lines += ['', 'The following publish() quantiles pool samples across runs; they are a '
              'different summary and do not make runs independent samples.', '',
              '| Bytes | Arm | Samples | Pooled publish p50 / p90 / p99 / max ms | ≥1 ms |',
              '|---:|---|---:|---:|---:|']
    for row in data['aggregates']:
        timing = row['pooled_stages']['publish_ns']
        cells = ' / '.join(f'{timing[key]/1e6:.3f}' for key in ('p50', 'p90', 'p99', 'max'))
        lines.append(f"| {row['size']} | {row['batch_arm']} | {timing['count']} | {cells} | "
                     f"{row['publish_at_least_1ms_count']} |")
    lines += ['', 'Repeat-matched differences are candidate minus reference, in milliseconds.', '',
              '| Bytes | Repeat | Reference | Publication p50 change | publish() p99 change | '
              'Total mean / p99 change |', '|---:|---:|---|---:|---:|---:|']
    for row in data['paired_effects']:
        change = row['change_ns']
        lines.append(f"| {row['size']} | {row['repeat']} | {row['reference_arm']} | "
                     f"{change['publish_stage_ns']['p50']/1e6:+.3f} | "
                     f"{change['publish_ns']['p99']/1e6:+.3f} | "
                     f"{change['total_ns']['mean']/1e6:+.3f} / "
                     f"{change['total_ns']['p99']/1e6:+.3f} |")
    acceptance = data['acceptance']
    lines += ['', f"Publication p50 lower than baseline: "
              f"{acceptance['publication_p50_lower_pairs']}/{acceptance['baseline_pairs']} pairs. "
              f"Candidate publish() ≥1 ms: {acceptance['candidate_publish_at_least_1ms_count']}. "
              f"Observed zero-tail criterion: {acceptance['observed_tail_criterion_pass']}.", '',
              acceptance['scope'],
              'Return stages remain signed when a reader completes before publish returns. '
              'PyNITROS callback entry follows import/ready wait; HERM0S entry precedes map, '
              'so callback sub-stages are not equivalent across transports. Affinity snapshots '
              'cover observed threads before/after each run, not a continuous scheduling trace.',
              'This paced checksum workload does not establish saturation throughput, production '
              'workload superiority or a bound on worst-case latency.', '']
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
    (args.output / 'report.md').write_text(render_report(data))
    print(json.dumps(dict(cases=len(data['runs']), output=str(args.output.resolve()),
                          acceptance=data['acceptance'])))


if __name__ == '__main__':
    main()
