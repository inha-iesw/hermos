"""Measure CPU messages delivered to every reader and compare paired device runs."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys

from .analysis import _distribution, _records
from .provenance import digest, verify_peer
from experiments.g5.evaluation.analysis import resource_window
from experiments.g5.gpu_fanout.epoch import execute_fanout
from experiments.g5.harness import peer_environment


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def case_configuration(readers, samples, prefix):
    protocol = dict(sizes=[65536], layouts=['static'], rmws=['rmw_cyclonedds_cpp'],
                    transports=['hermos'], samples=samples, warmup=50,
                    period_ns=10_000_000, depth=8, full_check=False)
    case = dict(name=f'64k-n{readers}', size=65536, layout='static', rmw=protocol['rmws'][0],
                transport='hermos', type='Fixed64K')
    return dict(case=case, protocol=protocol, topic='/g5/contracts/payload',
                prefix=str(prefix), readers=readers, record_notification=True)


def _measurements(path, config):
    prefix = Path(config['prefix'])
    readers = config['readers']
    samples = config['protocol']['samples']
    warmup = config['protocol']['warmup']
    total = warmup + samples
    names = ['publisher', *(f'subscriber-{index+1}' for index in range(readers))]
    peers = [json.loads((path / f'{name}.json').read_text()) for name in names]
    rows = []
    clock = peers[0]['time_namespace']
    waitable_sha = peers[0]['notification']['waitable_sha256']
    for index, (name, peer) in enumerate(zip(names, peers)):
        if peer['case'] != config['case']:
            raise ValueError(f'{name} recorded a different case')
        verify_peer(peer, True, prefixes=(prefix,))
        evidence = peer['notification']
        waitable = Path(evidence['waitable'])
        if (not waitable.is_relative_to(prefix) or digest(waitable) != waitable_sha
                or evidence['waitable_sha256'] != waitable_sha):
            raise ValueError(f'{name} imported a different waitable')
        if index and evidence['targets'] != ['anon_inode:[hermos-subscriber-notify]']:
            raise ValueError(f'{name} notification path mismatch: {evidence}')
        if (not peer['measurement_end_complete']
                or not clock or peer['time_namespace'] != clock):
            raise ValueError(f'{name} measurement window or clock mismatch')
        record = _records(peer, owner=name, width=3 if index else 4, total=total)
        if set(record) != set(range(total)):
            raise ValueError(f'{name} lost messages ({len(record)}/{total})')
        rows.append(record)
    publish = []
    critical = []
    for seq in range(warmup, total):
        fill_started, publish_started, returned = rows[0][seq]
        done = max(reader[seq][-1] for reader in rows[1:])
        if done < fill_started:
            raise ValueError(f'negative end-to-end latency for sequence {seq}')
        publish.append((returned - publish_started) / 1000)
        critical.append((done - fill_started) / 1000)
    latency = _distribution(critical)
    metrics = dict(readers=readers, samples=samples, warmup=warmup, received=readers * samples,
                publisher_create_us=peers[0]['endpoint_create_ns'] / 1000,
                subscriber_create_us=statistics.median(p['endpoint_create_ns'] / 1000
                                                       for p in peers[1:]),
                cpu_us=resource_window(peers[0], warmup=warmup)['cpu_seconds_per_observed_row'] * 1e6,
                publish_mean_us=statistics.fmean(publish), last_reader_p50_us=latency['p50'],
                last_reader_p99_us=latency['p99'],
                achieved_hz=(samples - 1) * 1e9 / (rows[0][total - 1][0] - rows[0][warmup][0]))
    return metrics, (clock, waitable_sha)


def summarize(path):
    config = json.loads((path / 'case.json').read_text())
    return _measurements(path, config)[0]


def run(args):
    stage = args.stage.resolve()
    prefix = args.prefix.resolve()
    summaries = []
    for readers in args.readers:
        path = stage / f'case-{readers}'
        path.mkdir()
        configuration = case_configuration(readers, args.samples, prefix)
        case, protocol = configuration['case'], configuration['protocol']
        config = path / 'case.json'
        save(config, configuration)
        env = peer_environment(case['rmw'], hermos=True,
                               heaphook=prefix / 'hermoslib/lib/libhermos_heaphook.so')
        # Keep DDS localhost ports below Linux's default ephemeral port range.
        env['ROS_DOMAIN_ID'] = str(30 + os.getpid() % 25)
        commands = []
        for index in range(readers + 1):
            role = 'subscriber' if index else 'publisher'
            name = f'subscriber-{index}' if index else 'publisher'
            commands.append(dict(argv=[sys.executable, '-B', '-u', '-m',
                'experiments.g5.cpu_latency.peer', '--case', str(config), '--role', role,
                '--output', str(path / f'{name}.json')], env=env))
        execute_fanout(commands, path, expected=protocol['warmup'] + args.samples,
                       period_ns=protocol['period_ns'], startup_timeout=60)
        summary = summarize(path)
        save(path / 'summary.json', summary)
        summaries.append(summary)
    save(stage / 'summary.json', summaries)


def _session_identity(stage, prefix):
    session = json.loads((stage / 'device-session.json').read_text())
    if session['runner_exit_code'] != 0 or not session['owned_module_unloaded']:
        raise ValueError(f'unverified device session: {stage}')
    bundle = Path(session['artifact_directory'])
    manifest = json.loads((bundle / 'artifacts.json').read_text())
    if (manifest['name'] != 'hermos_rclpy' or
            any(session[k] != manifest[k] for k in ('kernel', 'vermagic', 'srcversion', 'devmode'))):
        raise ValueError(f'recorded module identity differs from its bundle: {stage}')
    command = session['command']
    if '--prefix' in command and command[command.index('--prefix') + 1] != str(prefix):
        raise ValueError(f'case prefix differs from the recorded execution command: {stage}')
    artifacts = session['verified_artifacts']
    module = 'kmod/hermos_rclpy.ko'
    for name in (module, 'lib/libhermos.so', 'lib/libhermos_heaphook.so'):
        path = bundle / name if name == module else prefix / 'hermoslib' / name
        if manifest['artifacts'][name]['sha256'] != artifacts[name] or digest(path) != artifacts[name]:
            raise ValueError(f'recorded module or CPU prefix differs for {name}: {stage}')
    return (str(prefix), session['srcversion'], artifacts[module], artifacts['lib/libhermos.so'],
            artifacts['lib/libhermos_heaphook.so']), (session['kernel'], session['vermagic'])


def compare(args):
    metrics = ('cpu_us', 'publish_mean_us', 'last_reader_p50_us', 'last_reader_p99_us',
               'publisher_create_us', 'subscriber_create_us')
    by_readers = {}
    stages = [path.resolve() for pair in args.pair for path in pair]
    if len(set(stages)) != len(stages):
        raise ValueError('each independent run can only be used in one pair')
    arm_identities = {}
    common_conditions = None
    for before, after in args.pair:
        for readers in args.readers:
            rows = []
            for arm, stage in (('before', before), ('after', after)):
                case_dir = stage / f'case-{readers}'
                config = json.loads((case_dir / 'case.json').read_text())
                samples, prefix = config['protocol']['samples'], Path(config['prefix'])
                if samples < 2 or config != case_configuration(readers, samples, prefix):
                    raise ValueError(f'fanout reader or protocol mismatch: {case_dir}')
                identity, kernel = _session_identity(stage, prefix)
                if arm_identities.setdefault(arm, identity) != identity:
                    raise ValueError(f'{arm} module or prefix differs between runs: {stage}')
                metrics_row, clock_and_waitable = _measurements(case_dir, config)
                conditions = (samples, kernel, clock_and_waitable)
                if common_conditions is None:
                    common_conditions = conditions
                elif common_conditions != conditions:
                    raise ValueError(f'samples, kernel, clock or waitable differ: {case_dir}')
                rows.append(metrics_row)
            by_readers.setdefault(readers, []).append(dict(before=rows[0], after=rows[1],
                stages=[str(before), str(after)], delta={k: rows[1][k] - rows[0][k] for k in metrics}))
    result = {}
    for readers, pairs in by_readers.items():
        medians = {k: {arm: statistics.median(p[arm][k] for p in pairs)
                       for arm in ('before', 'after', 'delta')} for k in metrics}
        result[readers] = dict(pairs=pairs, medians=medians)
    save(args.output, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    run_parser = actions.add_parser('run')
    run_parser.add_argument('stage', type=Path)
    run_parser.add_argument('--prefix', required=True, type=Path)
    run_parser.add_argument('--samples', type=int, default=1000)
    compare_parser = actions.add_parser('compare')
    compare_parser.add_argument('--pair', nargs=2, required=True, type=Path, action='append')
    compare_parser.add_argument('--output', required=True, type=Path)
    for action in (run_parser, compare_parser):
        action.add_argument('--readers', type=int, nargs='+', choices=[1, 8], default=[1, 8])
    args = parser.parse_args()
    if args.action == 'run':
        if args.samples < 2:
            parser.error('at least two measured samples are required')
        run(args)
    else:
        compare(args)


if __name__ == '__main__':
    main()
