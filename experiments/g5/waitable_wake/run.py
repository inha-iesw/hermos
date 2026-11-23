"""Measure one M18 arm with the existing CPU latency protocol and private epoch."""

import argparse
import json
import os
from pathlib import Path
import sys
import time

from experiments.g5.harness import execute_epoch, peer_environment
from experiments.g5.cpu_latency.analysis import analyze, _distribution
from experiments.g5.cpu_latency.observation import cpu_frequency_snapshot
from experiments.g5.cpu_latency.provenance import verify_peer
from experiments.g5.evaluation.analysis import resource_window
from .provenance import BUILD, INSTALL, PACKAGE, save, verify_bundle


def environment_snapshot():
    return dict(monotonic_ns=time.monotonic_ns(), wall_time_ns=time.time_ns(),
                cpu_affinity=sorted(os.sched_getaffinity(0)),
                cpu_frequency=cpu_frequency_snapshot(),
                proc_stat=Path('/proc/stat').read_text(), loadavg=Path('/proc/loadavg').read_text())


def measure(path, arm, samples):
    path.mkdir()
    prefix = INSTALL / arm
    protocol = dict(sizes=[65536], layouts=['static'], rmws=['rmw_cyclonedds_cpp'],
                    transports=['hermos'], samples=samples, warmup=100, period_ns=10_000_000,
                    depth=4, full_check=samples < 100, resource_diagnostics=False)
    case = dict(name='64k-n1', size=65536, layout='static', rmw='rmw_cyclonedds_cpp',
                transport='hermos', type='Fixed64K')
    config = path / 'case.json'
    save(config, dict(case=case, protocol=protocol, topic='/g5/waitable_wake/payload'))
    environment = peer_environment(case['rmw'], hermos=True,
                                   heaphook=prefix / 'hermoslib/lib/libhermos_heaphook.so')
    commands = [dict(argv=[sys.executable, '-u', '-m', 'experiments.g5.waitable_wake.peer',
                          '--arm', arm, '--case', str(config), '--role', role,
                          '--output', str(path / f'{role}.json')], env=environment)
                for role in ('publisher', 'subscriber')]
    execute_epoch(commands, path, expected=samples + protocol['warmup'],
                  period_ns=protocol['period_ns'], startup_timeout=30)
    publisher, subscriber = [json.loads((path / f'{role}.json').read_text())
                             for role in ('publisher', 'subscriber')]
    inputs = json.loads((BUILD / 'inputs.json').read_text())['arm_files'][arm]
    for role, record in (('publisher', publisher), ('subscriber', subscriber)):
        verify_peer(record, True, prefixes=(prefix,))
        identity = json.loads((path / f'{role}.identity.json').read_text())
        if (identity['arm'] != arm or identity['waitable_path'] !=
                str(prefix / PACKAGE / 'subscription/waitable.py') or
                identity['waitable_sha256'] != inputs[str(PACKAGE / 'subscription/waitable.py')]):
            raise RuntimeError('peer Python identity mismatch')
    if publisher['time_namespace'] != subscriber['time_namespace']:
        raise RuntimeError('time namespaces differ')
    result = analyze(publisher, subscriber, warmup=100, samples=samples)
    if not result['complete']:
        raise RuntimeError('message loss invalidates comparison')
    sent = {row[0]: row[1:] for row in publisher['samples']}
    received = {row[0]: row[1:] for row in subscriber['samples']}
    intervals = {'return_to_callback_ns': [], 'return_to_consumer_ns': [],
                 'callback_ns': [], 'fill_to_return_ns': []}
    for sequence in range(100, 100 + samples):
        fill, publish, returned = sent[sequence]
        entered, done = received[sequence]
        for key, value in zip(intervals, (entered-returned, done-returned,
                                         done-entered, returned-fill)):
            intervals[key].append(value)
    result.update({key: _distribution(values) for key, values in intervals.items()})
    result.update(publisher_resources=resource_window(publisher, warmup=100),
                  subscriber_resources=resource_window(subscriber, warmup=100))
    save(path / 'analysis.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--arm', choices=('before', 'after'), required=True)
    parser.add_argument('--samples', type=int, default=3000)
    args = parser.parse_args()
    if not args.output.is_absolute() or args.samples < 1:
        parser.error('fresh absolute output and positive sample count required')
    bundle = BUILD / 'bundle'
    if Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE']).resolve() != bundle:
        raise RuntimeError('wrong device bundle')
    identity = verify_bundle(bundle)
    if Path('/sys/module/hermos_rclpy/srcversion').read_text().strip() != identity['artifact_manifest']['srcversion']:
        raise RuntimeError('loaded module differs from frozen H2-after kernel')
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / 'identity-before.json', identity)
    save(args.output / 'environment-before.json', environment_snapshot())
    result = measure(args.output / 'latency', args.arm, args.samples)
    save(args.output / 'environment-after.json', environment_snapshot())
    final_identity = verify_bundle(bundle)
    if identity != final_identity:
        raise RuntimeError('measurement inputs changed')
    save(args.output / 'identity-after.json', final_identity)
    save(args.output / 'results.json', dict(arm=args.arm, latency=result))
    print(json.dumps(dict(arm=args.arm, received=result['received'],
                         e2e_mean_ns=result['fill_to_consumer_ns']['mean'])), flush=True)


if __name__ == '__main__':
    main()
