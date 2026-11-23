"""Interleave frozen cache, batched cache and PyNITROS in the same device session."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from experiments.g5.harness import run_matrix
from experiments.g5.pynitros_comparison import run as comparison
from .environment import Monitor


ARMS = ('baseline', 'candidate', 'pynitros')


def matrix(settings):
    """Rotate arm position per repetition; every peer inherits the unbound CPU set."""
    rows = []
    arms = ARMS[:2] if settings.get('timing_diagnostics') else ARMS
    for original in comparison.matrix(settings):
        if original['transport'] != 'hermos':
            continue
        offset = (original['repeat'] - 1) % len(arms)
        for arm in arms[offset:] + arms[:offset]:
            transport = 'pynitros' if arm == 'pynitros' else 'hermos'
            name = original['name'] + '-' + arm
            rows.append(dict(original, name=name, batch_arm=arm, transport=transport,
                             descriptor_transport=transport, variant=transport,
                             publisher_cpu=None, subscriber_cpu=None,
                             timing_diagnostics=settings.get('timing_diagnostics', False),
                             headline_eligible=not settings.get('timing_diagnostics', False),
                             topic=original['topic'] + '_' + arm))
    return rows


def run_case(case, settings, path):
    """Select imports before starting Python; never reload native modules between arms."""
    from experiments.g5.pynitros_comparison.provenance import ROOT, BUILD

    variant = 'import-cache' if case['batch_arm'] == 'baseline' else 'publisher-batch'
    script = ('export HERMOS_COMPARISON_VARIANT="$1"; '
              'source experiments/g5/pynitros_comparison/environment.sh; '
              'export RCLPY_HERMOS_DEVICE_BUNDLE="$2"; shift 2; exec "$@"')
    command = ['bash', '-eo', 'pipefail', '-c', script, 'batch-arm', variant,
               str(BUILD / 'bundle'), sys.executable, '-m',
               'experiments.g5.pynitros_comparison.publisher_batch.run',
               '--output', str(path.parent), '--case', case['name']]
    with Monitor(path.parent / (case['name'] + '-environment.json')):
        with (path.parent / (case['name'] + '-worker.log')).open('x') as output:
            subprocess.run(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True)
    return json.loads((path / 'analysis.json').read_text())


def diagnostic_report(results, output, protocol):
    (output / 'diagnostics.json').write_text(json.dumps(
        dict(headline_eligible=False, results=results), indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sizes', nargs='+', type=int, default=[65536, 4194304])
    parser.add_argument('--samples', type=int, default=3000)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--timing-diagnostics', action='store_true')
    parser.add_argument('--case', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.output.is_absolute() or os.environ.get('LD_PRELOAD'):
        parser.error('absolute output and non-preloaded supervisor required')
    if args.case is not None:
        manifest = json.loads((args.output / 'protocol.json').read_text())
        cases = [case for case in manifest['cases'] if case['name'] == args.case]
        if len(cases) != 1 or Path(args.case).name != args.case:
            parser.error('case must identify one frozen matrix row')
        comparison.run_case(cases[0], manifest['protocol'], args.output / args.case)
        return
    settings = comparison.protocol(sizes=args.sizes, subscribers=(1,), samples=args.samples,
                                   warmup=args.warmup, repeats=args.repeats)
    settings.update(batch_arms=list(ARMS[:2] if args.timing_diagnostics else ARMS),
                    timing_diagnostics=args.timing_diagnostics,
                    environment_observation_period_seconds=1,
                    comparison='frozen cache64 versus batched cache64 versus PyNITROS',
                    acceptance='lower publication p50; observed candidate publish >=1ms count zero')
    from .provenance import capture
    from experiments.g5.pynitros_comparison.provenance import archive_sources
    from .analysis import report
    run_matrix(args.output, settings, matrix(settings), capture=capture,
               archive_sources=archive_sources, run_case=run_case,
               report=diagnostic_report if args.timing_diagnostics else report, shuffle=False)


if __name__ == '__main__':
    main()
