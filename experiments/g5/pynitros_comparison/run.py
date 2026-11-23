"""Bounded, repeated same-device comparison against a pinned PyNITROS implementation."""

import argparse
import json
import os
from pathlib import Path
import random
import sys

from experiments.g5.gpu_fanout.analysis import analyze_fanout
from experiments.g5.gpu_fanout.epoch import execute_fanout
from experiments.g5.harness import peer_environment, run_matrix
from .analysis import report


def protocol(*, sizes=(65536, 4194304, 24883200), subscribers=(1, 8),
             samples=300, warmup=64, repeats=3, publisher_cpu=None, compare_unpinned=False,
             subscriber_cpu=None, compare_subscriber_unpinned=False):
    for name, values, allowed in (('sizes', sizes, (65536, 4194304, 24883200)),
                                  ('subscribers', subscribers, (1, 8))):
        if not values or len(set(values)) != len(values) or any(
                type(value) is not int or value not in allowed for value in values):
            raise ValueError(f'invalid {name}')
    limits = (('samples', samples, 1), ('warmup', warmup, 0), ('repeats', repeats, 1))
    for name, value, lower in limits:
        if type(value) is not int or value < lower:
            raise ValueError(f'invalid {name}')
    for name, cpu in (('publisher_cpu', publisher_cpu), ('subscriber_cpu', subscriber_cpu)):
        if cpu is not None and (type(cpu) is not int or cpu < 0):
            raise ValueError(f'{name} must be a nonnegative integer')
    if type(compare_unpinned) is not bool or compare_unpinned and publisher_cpu is None:
        raise ValueError('compare_unpinned requires publisher_cpu')
    if (type(compare_subscriber_unpinned) is not bool or
            compare_subscriber_unpinned and subscriber_cpu is None):
        raise ValueError('compare_subscriber_unpinned requires subscriber_cpu')
    if subscriber_cpu is not None and (
            publisher_cpu is None or compare_unpinned or tuple(subscribers) != (1,)):
        raise ValueError('subscriber affinity requires one reader and a fixed publisher CPU')
    settings = dict(sizes=list(sizes), subscribers=list(subscribers), samples=samples,
                    warmup=warmup, repeats=repeats, rate_hz=30, period_ns=1_000_000_000 // 30,
                    blocks=16, max_reads=16, depth=4, dtype='uint8',
                    descriptor_bytes=4096, retained_bytes_per_read=4096,
                    rmw='rmw_fastrtps_cpp', resource_diagnostics=False, order_seed=20261111,
                    baseline='PyNITROS-4.6-event-cache-fix-no-device-reset',
                    comparison='direct shared GPU output versus PyNITROS input-to-pool D2D',
                    headline_boundary='fill_to_all_readers_gpu_done',
                    callback_boundaries_match=False,
                    requirement_verdict='not-assessed: synthetic comparison, no real VLN')
    if publisher_cpu is not None:
        settings.update(publisher_cpu=publisher_cpu, compare_unpinned=compare_unpinned)
    if subscriber_cpu is not None:
        settings.update(subscriber_cpu=subscriber_cpu,
                        compare_subscriber_unpinned=compare_subscriber_unpinned)
    return settings


def matrix(settings):
    randomizer = random.Random(settings['order_seed'])
    groups = [(size, readers) for size in settings['sizes'] for readers in settings['subscribers']]
    fields = ('samples', 'warmup', 'rate_hz', 'period_ns', 'blocks', 'max_reads', 'depth',
              'dtype', 'descriptor_bytes', 'retained_bytes_per_read', 'rmw', 'resource_diagnostics')
    rows = []
    for repeat in range(1, settings['repeats'] + 1):
        randomizer.shuffle(groups)
        publisher_cpu, subscriber_cpu = (settings.get(key) for key in (
            'publisher_cpu', 'subscriber_cpu'))
        modes = [(publisher_cpu, subscriber_cpu)]
        if settings.get('compare_unpinned'):
            modes = [(None, subscriber_cpu), (publisher_cpu, subscriber_cpu)]
        elif settings.get('compare_subscriber_unpinned'):
            modes = [(publisher_cpu, None), (publisher_cpu, subscriber_cpu)]
        if repeat % 2 == 0:
            modes.reverse()
        for size, readers in groups:
            order = ('pynitros', 'hermos') if repeat % 2 else ('hermos', 'pynitros')
            for cpu, reader_cpu in modes:
                for transport in order:
                    name = f'{size}-n{readers}-30hz-{transport}-repeat-{repeat:02d}'
                    affinity = {}
                    if 'publisher_cpu' in settings:
                        name += '-unbound' if cpu is None else f'-cpu{cpu}'
                        affinity['publisher_cpu'] = cpu
                    if 'subscriber_cpu' in settings:
                        name += '-sub-unbound' if reader_cpu is None else f'-sub-cpu{reader_cpu}'
                        affinity['subscriber_cpu'] = reader_cpu
                    rows.append(dict(
                        name=name, size=size, subscribers=readers, repeat=repeat,
                        scenario='gpu', variant=transport, transport=transport,
                        descriptor_transport=transport,
                        topic=f"/g5/p{os.getpid()}/competition_{name.replace('-', '_')}",
                        max_retained_bytes=(settings['max_reads'] *
                                            settings['retained_bytes_per_read']),
                        **affinity, **{key: settings[key] for key in fields}))
    return rows


def pin_peer(command, cpu):
    """Preserve exec PID and defer heaphook initialization until the actual peer."""
    if cpu is None:
        return command
    environment = dict(command['env'])
    preload = environment.pop('LD_PRELOAD', None)
    wrapper = ['/usr/bin/taskset', '--cpu-list', str(cpu)]
    if preload:
        wrapper += ['/usr/bin/env', f'LD_PRELOAD={preload}']
    return dict(command, argv=wrapper + command['argv'], env=environment)


def verify_affinity(record, expected):
    """Reject escaped threads using existing snapshots outside the measured window."""
    for key in ('resources_before', 'resources_after'):
        threads = record[key].get('threads')
        if not threads or any(thread.get('cpu_affinity') != expected for thread in threads):
            raise RuntimeError(f'{key}: peer thread affinity differs from {expected}')


def peer_command(case, role, config, output):
    if case['transport'] == 'hermos':
        factory = ('experiments.g5.gpu_latency.costs.peer:factory' if
                   case.get('timing_diagnostics') else 'experiments.g5.gpu_latency.peer:factory')
        return [sys.executable, '-u', '-m', 'rclpy_hermos_gpu.launch',
                '--blocks', str(case['blocks']) if role == 'publisher' else '0',
                '--block-bytes', str(case['size']), '--max-reads', str(case['max_reads']),
                '--max-message-bytes', str(case['size']),
                factory, role, str(config), str(output)]
    return [sys.executable, '-u', '-m', 'experiments.g5.pynitros_comparison.peer',
            '--role', role, '--config', str(config), '--output', str(output)]


def run_case(case, settings, path):
    from .provenance import CPU_PREFIX, verify_record

    path.mkdir()
    config = path / 'config.json'
    config.write_text(json.dumps(case, indent=2) + '\n')
    environment = peer_environment(case['rmw'], hermos=case['transport'] == 'hermos',
                                   heaphook=CPU_PREFIX / 'hermoslib/lib/libhermos_heaphook.so')
    roles = ['publisher', *[f'subscriber-{i}' for i in range(1, case['subscribers'] + 1)]]
    commands = [dict(argv=peer_command(case, 'publisher' if i == 0 else 'subscriber',
                                       config, path / f'{role}.json'), env=environment)
                for i, role in enumerate(roles)]
    commands = [pin_peer(command, case.get('publisher_cpu' if i == 0 else 'subscriber_cpu'))
                for i, command in enumerate(commands)]
    execute_fanout(commands, path, expected=case['warmup'] + case['samples'],
                   period_ns=case['period_ns'])
    records = [json.loads((path / f'{role}.json').read_text()) for role in roles]
    for record in records:
        if record.get('config') != case:
            raise RuntimeError('peer workload differs from frozen protocol')
        verify_record(record, case)
    if 'publisher_cpu' in case:
        inherited = sorted(os.sched_getaffinity(0))
        cpu = case['publisher_cpu']
        verify_affinity(records[0], inherited if cpu is None else [cpu])
        reader_cpu = case.get('subscriber_cpu')
        for record in records[1:]:
            verify_affinity(record, inherited if reader_cpu is None else [reader_cpu])
    if case['transport'] == 'pynitros':
        for role in roles:
            cleanup = json.loads((path / f'{role}.cleanup.json').read_text())
            if (cleanup.get('status') != 'pass' or cleanup.get('reset_used') is not False or
                    cleanup.get('after_close_present')):
                raise RuntimeError(f'PyNITROS cleanup failed: {cleanup}')
    result = analyze_fanout(case, records[0], records[1:])
    (path / 'analysis.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sizes', nargs='+', type=int, default=[65536, 4194304, 24883200])
    parser.add_argument('--subscribers', nargs='+', type=int, default=[1, 8])
    parser.add_argument('--samples', type=int, default=300)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--publisher-cpu', type=int)
    parser.add_argument('--compare-unpinned', action='store_true')
    parser.add_argument('--subscriber-cpu', type=int)
    parser.add_argument('--compare-subscriber-unpinned', action='store_true')
    args = parser.parse_args()
    if not args.output.is_absolute() or os.environ.get('LD_PRELOAD'):
        parser.error('fresh absolute output and non-preloaded supervisor required')
    try:
        settings = protocol(sizes=args.sizes, subscribers=args.subscribers,
                            samples=args.samples, warmup=args.warmup, repeats=args.repeats,
                            publisher_cpu=args.publisher_cpu,
                            compare_unpinned=args.compare_unpinned,
                            subscriber_cpu=args.subscriber_cpu,
                            compare_subscriber_unpinned=args.compare_subscriber_unpinned)
    except ValueError as error:
        parser.error(str(error))
    for cpu in (args.publisher_cpu, args.subscriber_cpu):
        if cpu is not None and cpu not in os.sched_getaffinity(0):
            parser.error('requested CPU is outside the inherited affinity')
    from .provenance import archive_sources, capture, digest

    def snapshot():
        identity = capture()
        if args.publisher_cpu is not None:
            identity['affinity_tools_sha256'] = {
                path: digest(Path(path)) for path in ('/usr/bin/taskset', '/usr/bin/env')}
        return identity

    run_matrix(args.output, settings, matrix(settings), capture=snapshot,
               archive_sources=archive_sources, run_case=run_case, report=report, shuffle=False)


if __name__ == '__main__':
    main()
