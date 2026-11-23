"""Run instrumented CPU peers with unchanged binaries and M18 before/after Python."""

import argparse
import json
import os
from pathlib import Path
import sys

from experiments.g5.harness import execute_epoch, peer_environment
from experiments.g5.cpu_latency.analysis import analyze
from experiments.g5.cpu_latency.provenance import verify_peer
from experiments.g5.waitable_wake.provenance import ROOT, INSTALL, save, verify_bundle

BUILD = ROOT / 'build/hermos/g5/waitable-wake-diagnostics-01'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--arm', required=True, choices=('before', 'after'))
    args = parser.parse_args()
    bundle = BUILD / 'bundle'
    if not args.output.is_absolute() or Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE']) != bundle:
        parser.error('fresh absolute output and diagnostic device bundle required')
    identity = verify_bundle(bundle)
    if Path('/sys/module/hermos_rclpy/srcversion').read_text().strip() != identity['artifact_manifest']['srcversion']:
        raise RuntimeError('wrong loaded module')
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / 'identity-before.json', identity)
    prefix = INSTALL / args.arm
    protocol = dict(sizes=[65536], layouts=['static'], rmws=['rmw_cyclonedds_cpp'],
                    transports=['hermos'], samples=1000, warmup=100, period_ns=10_000_000,
                    depth=4, full_check=False, resource_diagnostics=False)
    case = dict(name='64k-n1-diagnostic', size=65536, layout='static',
                rmw='rmw_cyclonedds_cpp', transport='hermos', type='Fixed64K')
    config = args.output / 'case.json'
    save(config, dict(case=case, protocol=protocol, topic='/g5/waitable_wake/diagnostic'))
    environment = peer_environment(case['rmw'], hermos=True,
                                   heaphook=prefix / 'hermoslib/lib/libhermos_heaphook.so')
    commands = [dict(argv=[sys.executable, '-u', '-m',
                          'experiments.g5.waitable_wake.diagnostics.peer', '--arm', args.arm,
                          '--case', str(config), '--role', role,
                          '--output', str(args.output / f'{role}.json')], env=environment)
                for role in ('publisher', 'subscriber')]
    execute_epoch(commands, args.output, expected=1100, period_ns=10_000_000, startup_timeout=30)
    pub, sub = [json.loads((args.output / f'{role}.json').read_text())
                for role in ('publisher', 'subscriber')]
    for record in (pub, sub):
        verify_peer(record, True, prefixes=(prefix,))
    result = analyze(pub, sub, warmup=100, samples=1000)
    if not result['complete'] or pub['time_namespace'] != sub['time_namespace']:
        raise RuntimeError('invalid diagnostic delivery')
    save(args.output / 'analysis.json', result)
    final = verify_bundle(bundle)
    if identity != final:
        raise RuntimeError('diagnostic inputs changed')
    save(args.output / 'identity-after.json', final)
    print(json.dumps(dict(arm=args.arm, diagnostic=True, received=result['received'])), flush=True)


if __name__ == '__main__':
    main()
