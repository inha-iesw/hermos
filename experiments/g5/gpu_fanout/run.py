"""Repeated Python GPU fanout under matched pacing and explicit delivery contracts."""

import argparse
import json
import os
from pathlib import Path
import random
import sys

from experiments.g5.cpu_latency.provenance import PREFIX, archive_sources, verify_peer
from experiments.g5.gpu_latency.run import CORE_PREFIX, GPU_PREFIX, identity
from experiments.g5.harness import peer_environment, run_matrix
from .analysis import analyze_fanout, report
from .diagnostics.close import check_close
from .epoch import execute_fanout
from .native.dds import capture_profile, control_environment, profile, verify_control
from .native.fastpath.build import roots as fast_roots
from .native.fastpath.runtime import checked_objects, publisher_environment


SIZES = (65536, 1 << 20, 4 << 20, 16 << 20, 24883200, 32 << 20, 64 << 20,
         128 << 20, 256 << 20, 512 << 20)
SUBSCRIBERS = (1, 2, 4, 8)
RATES = (1, 2, 5, 8, 10, 12, 15, 20, 25, 30, 40, 45, 50, 60, 70, 75, 80, 90, 100, 110,
         120, 130, 140, 150, 160, 170, 180, 200, 220, 240, 270, 280, 290, 300, 310, 320)


def protocol(*, size=24883200, subscribers=(8,), rates=(5, 30), samples=300, warmup=64,
             repeats=3, resource_diagnostics=False, pool_blocks=None, history_depth=4):
    """Bound the representative image/fanout matrix before any device activity."""
    for name, values, allowed in (('subscribers', subscribers, SUBSCRIBERS), ('rates', rates, RATES)):
        if (not values or len(set(values)) != len(values) or
                any(type(value) is not int or value not in allowed for value in values)):
            raise ValueError(f'invalid {name}')
    for name, value, minimum in (('samples', samples, 1), ('warmup', warmup, 0), ('repeats', repeats, 1)):
        if type(value) is not int or value < minimum:
            raise ValueError(f'invalid {name}')
    if type(size) is not int or size not in SIZES:
        raise ValueError('invalid size')
    if type(history_depth) is not int or history_depth not in (4, 8):
        raise ValueError('expected history depth 4 or 8')
    blocks = min(8, (512 << 20) // size) if pool_blocks is None else pool_blocks
    if pool_blocks is not None and (type(blocks) is not int or blocks not in (8, 16, 32)
                                    or size * blocks > 512 << 20):
        raise ValueError('expected 8, 16 or 32 blocks within 512 MiB')
    if type(resource_diagnostics) is not bool:
        raise ValueError('invalid resource diagnostics mode')
    return dict(size=size, subscribers=list(subscribers), rates_hz=list(rates),
                samples=samples, warmup=warmup, repeats=repeats,
                rmw='rmw_fastrtps_cpp', depth=history_depth, blocks=blocks, max_reads=8,
                descriptor_bytes=4096, retained_bytes_per_read=4096,
                dtype='uint8', resource_diagnostics=resource_diagnostics, order_seed=20261103,
                payload_comparison='pageable host staging versus CUDA IPC',
                pacing='ROS timer for both transports',
                requirement_verdict='not-assessed: synthetic, no real VLN')


def matrix(settings):
    """Seed-shuffle load groups, keeping transport pairs adjacent and alternating."""
    randomizer = random.Random(settings['order_seed'])
    groups = [(n, rate) for n in settings['subscribers'] for rate in settings['rates_hz']]
    result = []
    for repeat in range(1, settings['repeats'] + 1):
        order = list(groups)
        randomizer.shuffle(order)
        for subscribers, rate in order:
            transports = ('vanilla', 'hermos') if repeat % 2 else ('hermos', 'vanilla')
            for transport in transports:
                name = f"{settings['size']}-n{subscribers}-{rate}hz-{transport}-repeat-{repeat:02d}"
                result.append(dict(
                    name=name, scenario='gpu', variant='rclpy-' + transport,
                    size=settings['size'], subscribers=subscribers, rate_hz=rate,
                    period_ns=1_000_000_000 // rate, repeat=repeat, transport=transport,
                    descriptor_transport=transport,
                    topic=f"/g5/p{os.getpid()}/fanout_{name.replace('-', '_')}",
                    max_retained_bytes=settings['max_reads'] * settings['retained_bytes_per_read'],
                    **{key: settings[key] for key in ('rmw', 'depth', 'blocks', 'max_reads',
                       'descriptor_bytes', 'retained_bytes_per_read', 'dtype', 'warmup', 'samples',
                       'resource_diagnostics')}))
    for option in ('dds_shm', 'reuse_staging'):
        if settings.get(option):
            for case in result:
                case[option] = True
    return result


def peer_command(case, role, config_path, output_path):
    """HERM0S uses registered native owners; stock DDS registers an empty inventory."""
    if case['transport'] == 'hermos':
        costs = role == 'subscriber' and case.get('timing_diagnostics')
        factory = 'experiments.g5.gpu_latency.' + ('costs.' if costs else '') + 'peer:factory'
        return [sys.executable, '-u', '-m', 'rclpy_hermos_gpu.launch',
                '--blocks', str(case['blocks']) if role == 'publisher' else '0',
                '--block-bytes', str(case['size']), '--max-reads', str(case['max_reads']),
                '--max-message-bytes', str(case['size']),
                factory, role, str(config_path), str(output_path)]
    return [sys.executable, '-u', '-m', 'experiments.g5.gpu_fanout.vanilla_peer',
            '--role', role, '--config', str(config_path), '--output', str(output_path)]


def validate_record(record, case):
    """Reject mismatched records, artifacts or unsettled HERM0S owners before analysis."""
    if record.get('config') != case:
        raise ValueError('peer config differs from the frozen case')
    proposed = case['transport'] == 'hermos'
    verify_control(case, record)
    record = checked_objects(record, case)
    prefixes = (PREFIX, GPU_PREFIX, CORE_PREFIX)
    if case.get('arm') in ('W', 'D'):
        cpu = fast_roots(case['fast_id'])[1] / 'rclpy_hermos'
        paths = [Path(path) for path in record['loaded_objects']]
        if (record.get('role') != 'publisher' or
                any(path.is_relative_to(PREFIX / 'rclpy_hermos') for path in paths) or
                not any(path.is_relative_to(cpu) and path.name.startswith('_native.') for path in paths)):
            raise ValueError('missing or mixed experimental publisher')
        prefixes += (cpu,)
    verify_peer(record, proposed, prefixes=prefixes)
    if proposed:
        paths = [Path(path) for path in record['loaded_objects']]
        if not any(path.is_relative_to(GPU_PREFIX) and path.name.startswith('_native.') for path in paths):
            raise RuntimeError('GPU production native module missing')
        after = record['runtime_after']
        if after['active_owners'] or after['pending_owners']:
            raise RuntimeError(f'GPU owners did not settle: {after}')


def run_case(case, settings, path, *, receiver_env=None, check_receiver=validate_record):
    """Execute one fresh fanout epoch and retain every recipient's raw observations."""
    path.mkdir()
    config_path = path / 'config.json'
    config_path.write_text(json.dumps(case, indent=2) + '\n')
    environment = peer_environment(case['rmw'], hermos=case['transport'] == 'hermos',
                                   heaphook=PREFIX / 'hermoslib/lib/libhermos_heaphook.so')
    environment.update(control_environment(case))
    roles = ['publisher', *[f'subscriber-{index}' for index in range(1, case['subscribers'] + 1)]]
    commands = [dict(argv=peer_command(case, 'publisher' if index == 0 else 'subscriber',
                                      config_path, path / f'{role}.json'),
                     env=environment | (publisher_environment(case) if index == 0 else receiver_env or {}))
                for index, role in enumerate(roles)]
    if case.get('nsys_trace'):
        from .diagnostics.trace import profile, verify_trace
        profile(commands, path)
    else:
        execute_fanout(commands, path, expected=case['warmup'] + case['samples'],
                       period_ns=case['period_ns'], serial_close=case.get('serial_close', False))
    if case.get('serial_close'):
        check_close(path, roles)
    records = [json.loads((path / f'{role}.json').read_text()) for role in roles]
    if case.get('nsys_trace'):
        verify_trace(path, records)
    validate_record(records[0], case)
    for record in records[1:]:
        check_receiver(record, case)
    result = analyze_fanout(case, records[0], records[1:])
    if case.get('timing_diagnostics'):
        from .native.costs import load_costs
        result['receiver_costs'] = load_costs(path, case, records[1:])
    (path / 'analysis.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def arguments(*, experimental=False):
    """Use identical bounded inputs for the production pair and receiver experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    if experimental:
        parser.add_argument('--build-id', required=True)
        parser.add_argument('--history-depth', type=int, choices=(4, 8), default=4,
                            help='use the same BEST_EFFORT queue depth in every arm')
        parser.add_argument('--pool-blocks', type=int, choices=(8, 16, 32),
                            help='size the experimental pool within the original 512 MiB budget')
        parser.add_argument('--fast-id', help='private publisher and CUDA consumer build')
        parser.add_argument('--packed-sum', action='store_true', help='use paired CUDA byte sums')
        parser.add_argument('--packed-fill', action='store_true', help='use paired single-launch GPU fill')
        parser.add_argument('--blocking', action='store_true', help='block on the GPU completion event')
        parser.add_argument('--capacity', action='store_true',
                            help='record pool pressure and qualify delivery at each offered rate')
        parser.add_argument('--arms', nargs='+', help='explicit follow-up arms, reversed on even repeats')
        parser.add_argument('--serial-close', action='store_true',
                            help='serialize ROS node destruction after all peers have saved')
        parser.add_argument('--receiver-costs', action='store_true',
                            help='instrument HERM0S receivers only, suppress speedups')
        parser.add_argument('--ready-diagnostics', action='store_true',
                            help='synchronize a pre-checksum stream marker on all receivers, suppress speedups')
        parser.add_argument('--nsys-trace', action='store_true',
                            help='diagnostic CUDA/NVTX trace of the registered peers, suppress speedups')
        parser.add_argument('--trace-clocks', action='store_true',
                            help='sample Thor devfreq during a separate Nsight run')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--size', type=int, choices=SIZES, default=24883200)
    parser.add_argument('--subscribers', type=int, nargs='+', choices=SUBSCRIBERS, default=[8])
    parser.add_argument('--rates', type=int, nargs='+', choices=RATES, default=[5, 30])
    parser.add_argument('--samples', type=int, default=300)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--repeats', type=int, default=4 if experimental else 3)
    parser.add_argument('--resource-diagnostics', action='store_true',
                        help='collect memory at interval boundaries in a separate diagnostic run')
    parser.add_argument('--dds-shm', action='store_true',
                        help='separate Fast DDS control with a large SHM segment for Vanilla')
    parser.add_argument('--reuse-staging', action='store_true',
                        help='copy the full device payload into a reusable pageable Vanilla message array')
    args = parser.parse_args()
    if experimental and args.trace_clocks and not args.nsys_trace:
        parser.error('clock observations require --nsys-trace')
    if experimental and args.nsys_trace and (
            args.capacity or args.receiver_costs or args.ready_diagnostics or args.resource_diagnostics):
        parser.error('run Nsight separately from capacity and other diagnostics')
    if experimental and args.capacity and (
            args.receiver_costs or args.ready_diagnostics or args.resource_diagnostics):
        parser.error('run capacity sweeps without diagnostic instrumentation')
    if experimental and args.ready_diagnostics and (args.receiver_costs or args.resource_diagnostics):
        parser.error('run readiness diagnostics separately from costs and resources')
    if experimental and args.receiver_costs and args.resource_diagnostics:
        parser.error('keep timing and resource diagnostics in separate stages')
    if experimental and args.receiver_costs and (args.dds_shm or args.reuse_staging):
        parser.error('receiver diagnostics have no Vanilla arm')
    if not args.output.is_absolute() or os.environ.get('LD_PRELOAD'):
        parser.error('fresh absolute output and non-preloaded supervisor required')
    try:
        settings = protocol(size=args.size, subscribers=args.subscribers, rates=args.rates,
                            samples=args.samples, warmup=args.warmup, repeats=args.repeats,
                            resource_diagnostics=args.resource_diagnostics,
                            pool_blocks=args.pool_blocks if experimental else None,
                            history_depth=args.history_depth if experimental else 4)
    except ValueError as error:
        parser.error(str(error))
    if args.dds_shm:
        settings['dds_shm'] = True
        mib = profile(settings)[1] >> 20
        settings['payload_comparison'] = f'pageable full DDS payload with {mib} MiB SHM profile versus CUDA IPC'
    if args.reuse_staging:
        settings['reuse_staging'] = True
        settings['payload_comparison'] += ' (reused Vanilla message storage)'
    if experimental and args.ready_diagnostics:
        settings['ready_diagnostics'] = True
    if experimental:
        for name in ('arms', 'serial_close', 'fast_id', 'packed_sum', 'packed_fill', 'blocking',
                     'capacity', 'nsys_trace', 'trace_clocks'):
            if getattr(args, name):
                settings[name] = getattr(args, name)
    return args, settings


def main():
    args, settings = arguments()
    run_matrix(args.output, settings, matrix(settings), capture=lambda: capture_profile(identity(), settings),
               archive_sources=archive_sources, run_case=run_case, report=report, shuffle=False)


if __name__ == '__main__':
    main()
