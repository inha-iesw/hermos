"""Measure one kernel arm inside a canonical device session, using identical CPU peers."""

import argparse
import json
import os
from pathlib import Path
import sys
import time

from experiments.g5.harness import Events, execute_epoch, peer_environment, verify_teardown
from experiments.g5.cpu_latency.analysis import analyze, _distribution
from experiments.g5.cpu_latency.observation import cpu_frequency_snapshot
from experiments.g5.cpu_latency.provenance import verify_peer
from .provenance import BUILD, CPU, save, verify_bundle


def environment_snapshot():
    return dict(monotonic_ns=time.monotonic_ns(), wall_time_ns=time.time_ns(),
                cpu_affinity=sorted(os.sched_getaffinity(0)),
                cpu_frequency=cpu_frequency_snapshot(),
                proc_stat=Path('/proc/stat').read_text(), loadavg=Path('/proc/loadavg').read_text())


def registration(path, bundle, samples):
    from hermos_runtime.supervision.isolated import IsolatedEpoch
    path.mkdir()
    output = path / 'raw.json'
    commands = [dict(argv=[str(bundle / 'bin/mq_registration'), str(output), str(samples), '100'],
        env=peer_environment('rmw_cyclonedds_cpp', hermos=True,
                             heaphook=CPU / 'hermoslib/lib/libhermos_heaphook.so'))]
    epoch = IsolatedEpoch(commands, path / 'epoch', startup_timeout=30, stop_timeout=5)
    epoch.start()
    try:
        events = Events(epoch, 1)
        events.receive(0, 'ready')
        epoch.send(0, 'start')
        events.receive(0, 'done')
        epoch.send(0, 'stop')
        teardown = epoch.wait(timeout=15)
    finally:
        teardown = epoch.stop()
        save(path / 'teardown.json', teardown)
    verify_teardown(teardown, 1)
    record = json.loads(output.read_text())
    for key, expected in (('loaded_library', CPU / 'hermoslib/lib/libhermos.so'),
                          ('loaded_allocator', CPU / 'hermoslib/lib/libhermos_heaphook.so')):
        if Path(record[key]).resolve() != expected.resolve():
            raise RuntimeError('registration peer loaded wrong artifact: ' + key)
    if record['samples'] != samples or record['warmup'] != 100:
        raise RuntimeError('registration protocol mismatch')
    result = {}
    for kind, case in record['cases'].items():
        rows = case['rows']
        if len(rows) != samples or any(len(row) != len(record['columns']) for row in rows):
            raise RuntimeError('registration sample count/shape mismatch')
        if any(any(type(value) is not int or value < 0 for value in row)
               or row[3] != row[0] + row[1] or row[4] != row[3] + row[2] for row in rows):
            raise RuntimeError('registration timestamp arithmetic mismatch')
        result[kind] = {name: _distribution([row[i] for row in rows])
                        for i, name in enumerate(record['columns'])}
    save(path / 'analysis.json', result)
    return result


def latency(path, samples):
    path.mkdir()
    protocol = dict(sizes=[65536], layouts=['static'], rmws=['rmw_cyclonedds_cpp'],
        transports=['hermos'], samples=samples, warmup=100, period_ns=10_000_000,
        depth=4, full_check=samples < 100, resource_diagnostics=False)
    case = dict(name='64k-n1', size=65536, layout='static', rmw='rmw_cyclonedds_cpp',
                transport='hermos', type='Fixed64K')
    config = path / 'case.json'
    save(config, dict(case=case, protocol=protocol, topic='/g5/mq_identity/payload'))
    environment = peer_environment(case['rmw'], hermos=True,
                                   heaphook=CPU / 'hermoslib/lib/libhermos_heaphook.so')
    commands = [dict(argv=[sys.executable, '-u', '-m', 'experiments.g5.cpu_latency.peer',
        '--case', str(config), '--role', role, '--output', str(path / f'{role}.json')],
        env=environment) for role in ('publisher', 'subscriber')]
    execute_epoch(commands, path, expected=samples + protocol['warmup'],
                  period_ns=protocol['period_ns'], startup_timeout=30)
    publisher, subscriber = [json.loads((path / f'{role}.json').read_text())
                             for role in ('publisher', 'subscriber')]
    for record in (publisher, subscriber):
        verify_peer(record, True, prefixes=(CPU,))
    if publisher['time_namespace'] != subscriber['time_namespace']:
        raise RuntimeError('time namespaces differ')
    result = analyze(publisher, subscriber, warmup=protocol['warmup'], samples=samples)
    save(path / 'analysis.json', result)
    if not result['complete']:
        raise RuntimeError('message loss invalidates comparison')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--arm', choices=('before', 'after'), required=True)
    parser.add_argument('--samples', type=int, default=3000)
    parser.add_argument('--registration-samples', type=int, default=1000)
    args = parser.parse_args()
    if not args.output.is_absolute() or args.samples < 1 or not 1 <= args.registration_samples <= 1000:
        parser.error('fresh absolute output and positive bounded sample counts required')
    bundle = BUILD / args.arm / 'bundle'
    if Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE']).resolve() != bundle:
        raise RuntimeError('wrong device arm')
    identity = verify_bundle(bundle)
    if Path('/sys/module/hermos_rclpy/srcversion').read_text().strip() != identity['artifact_manifest']['srcversion']:
        raise RuntimeError('loaded module differs from arm')
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / 'identity-before.json', identity)
    save(args.output / 'environment-before.json', environment_snapshot())
    results = dict(arm=args.arm, registration=registration(args.output / 'registration', bundle,
                   args.registration_samples), latency=latency(args.output / 'latency', args.samples))
    save(args.output / 'environment-after.json', environment_snapshot())
    final_identity = verify_bundle(bundle)
    if identity != final_identity:
        raise RuntimeError('measurement inputs changed')
    save(args.output / 'identity-after.json', final_identity)
    save(args.output / 'results.json', results)
    print(json.dumps(dict(arm=args.arm, received=results['latency']['received'],
                          e2e_mean_ns=results['latency']['fill_to_consumer_ns']['mean'])), flush=True)


if __name__ == '__main__':
    main()
