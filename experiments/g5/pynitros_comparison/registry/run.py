"""Interleave H1's frozen before/after builds without changing the GPU workload."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys

from experiments.g5.harness import run_matrix
from experiments.g5.pynitros_comparison import run as comparison
from experiments.g5.pynitros_comparison.import_cache.analysis import load_stage
from experiments.g5.pynitros_comparison.publisher_affinity.analysis import verify_threads
from experiments.g5.pynitros_comparison.publisher_batch.analysis import analyze_run, STAGES, STATS
from experiments.g5.pynitros_comparison.publisher_batch.environment import Monitor


def matrix(settings):
    rows = []
    for case in comparison.matrix(settings):
        if case['transport'] != 'hermos':
            continue
        arms = ('before', 'after') if case['repeat'] % 2 else ('after', 'before')
        for arm in arms:
            rows.append(dict(case, name=case['name'] + '-' + arm, registry_arm=arm,
                             topic=case['topic'] + '_' + arm,
                             publisher_cpu=None, subscriber_cpu=None))
    return rows


def run_case(case, settings, path):
    from experiments.g5.pynitros_comparison.provenance import ROOT, BUILD
    variant = 'publisher-batch' if case['registry_arm'] == 'before' else 'registry'
    script = ('export HERMOS_COMPARISON_VARIANT="$1"; '
              'source experiments/g5/pynitros_comparison/environment.sh; '
              'export RCLPY_HERMOS_DEVICE_BUNDLE="$2"; shift 2; exec "$@"')
    command = ['bash', '-eo', 'pipefail', '-c', script, 'registry-arm', variant,
               str(BUILD / 'bundle'), sys.executable, '-m',
               'experiments.g5.pynitros_comparison.registry.run',
               '--output', str(path.parent), '--case', case['name']]
    with Monitor(path.parent / (case['name'] + '-environment.json')):
        with (path.parent / (case['name'] + '-worker.log')).open('x') as output:
            subprocess.run(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True)
    return json.loads((path / 'analysis.json').read_text())


def report(results, output, protocol):
    (output / 'interim.json').write_text(json.dumps(results, indent=2) + '\n')


def analyze(output):
    evidence = load_stage(output)
    identity = evidence['provenance']
    from experiments.g5.evaluation.provenance import verify_archive
    verify_archive(output / 'sources.tar.gz', identity['source_sha256'])
    rows = []
    for entry in evidence['results']:
        case = entry['case']
        peers = []
        for role in ('publisher', 'subscriber-1'):
            name = case['name'] + '/' + role + '.json'
            raw = (output / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != evidence['input_sha256'][name]:
                raise ValueError('raw input changed during analysis')
            peers.append(json.loads(raw))
        prefix = Path(identity['registry_install_prefixes'][case['registry_arm']])
        for peer in peers:
            verify_threads(peer, identity['cpu_affinity'])
            if any(not Path(path).is_relative_to(prefix) for path in peer['loaded_objects']):
                raise ValueError('peer loaded another arm installation')
            if any(peer['runtime_after'][key] for key in ('active_owners', 'pending_owners')):
                raise ValueError('GPU owners did not drain')
        result = analyze_run(case, *peers)
        result.update(publisher_resources=entry['publisher_resources'],
                      subscriber_resources=entry['subscriber_resources'])
        rows.append(result)
    aggregates, paired = [], []
    protocol = evidence['protocol']
    for size in protocol['sizes']:
        for arm in ('before', 'after'):
            selected = [r for r in rows if r['case']['size'] == size and
                        r['case']['registry_arm'] == arm]
            if sorted(r['case']['repeat'] for r in selected) != list(range(1, protocol['repeats']+1)):
                raise ValueError('incomplete paired repeats')
            aggregates.append(dict(size=size, arm=arm, stages={
                stage: {stat: median(r['stages'][stage][stat] for r in selected)
                        for stat in STATS} for stage in STAGES}))
        for repeat in range(1, protocol['repeats'] + 1):
            pair = {r['case']['registry_arm']: r for r in rows
                    if r['case']['size'] == size and r['case']['repeat'] == repeat}
            paired.append(dict(size=size, repeat=repeat, stages={stage: {
                stat: pair['after']['stages'][stage][stat] - pair['before']['stages'][stage][stat]
                for stat in STATS} for stage in STAGES}))
    result = dict(evidence=evidence, runs=rows, aggregates=aggregates, paired_changes=paired)
    (output / 'comparison.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--samples', type=int, default=3000)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--repeats', type=int, default=4)
    parser.add_argument('--case', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.output.is_absolute() or os.environ.get('LD_PRELOAD'):
        parser.error('absolute output and non-preloaded supervisor required')
    if args.case:
        manifest = json.loads((args.output / 'protocol.json').read_text())
        cases = [case for case in manifest['cases'] if case['name'] == args.case]
        if len(cases) != 1 or Path(args.case).name != args.case:
            parser.error('unknown frozen case')
        comparison.run_case(cases[0], manifest['protocol'], args.output / args.case)
        return
    settings = comparison.protocol(sizes=(65536,), subscribers=(1,), samples=args.samples,
                                   warmup=args.warmup, repeats=args.repeats)
    settings.update(comparison='H1 registry before versus after', baseline='publisher-batch-01',
                    registry_arms=['before', 'after'], environment_observation_period_seconds=1,
                    limitation='existing periodic timer/polling harness retained in both arms')
    from .provenance import capture
    from experiments.g5.pynitros_comparison.provenance import archive_sources
    run_matrix(args.output, settings, matrix(settings), capture=capture,
               archive_sources=archive_sources, run_case=run_case, report=report, shuffle=False)
    analyze(args.output)


if __name__ == '__main__':
    main()
