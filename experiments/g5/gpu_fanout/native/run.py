"""Matched A/B and four receiver combinations under the production fanout supervisor."""

from functools import partial
import json
import os
from pathlib import Path
import sys

from experiments.g5.cpu_latency.provenance import PREFIX, archive_sources, verify_peer
from experiments.g5.gpu_latency.run import CORE_PREFIX
from experiments.g5.harness import run_matrix
from ..analysis import matched_rates
from ..run import arguments, run_case, validate_record
from .build import capture, roots
from .dds import capture_profile, profile
from .fastpath.build import capture as capture_fast
from .fastpath.runtime import checked_objects
from .mapping.expand import verified_slots
from .matrix import comparisons, matrix


def receiver_environment(case, install):
    """Prepend only the isolated subscriber packages. All publishers stay in production."""
    if case['arm'] in ('A', 'B'):
        return {}
    cpu, gpu = install / 'rclpy_hermos', install / 'rclpy_hermos_gpu'
    site = f'local/lib/python{sys.version_info.major}.{sys.version_info.minor}/dist-packages'

    def prepend(name, *paths):
        return os.pathsep.join([*(str(path) for path in paths), *filter(None, [os.getenv(name)])])

    return dict(PYTHONPATH=prepend('PYTHONPATH', gpu / site, cpu / site),
                LD_LIBRARY_PATH=prepend('LD_LIBRARY_PATH', cpu / 'lib'),
                AMENT_PREFIX_PATH=prepend('AMENT_PREFIX_PATH', gpu, cpu),
                HERMOS_G5_NATIVE_RX=str(int(case['native_rx'])),
                HERMOS_G5_VMM_CACHE=str(int(case['mapping_cache'])))


def verify_counters(case, stats, receipts):
    """Include warmup in the proof of which path actually served every receipt."""
    keys = ('cache_hits', 'cache_misses', 'cache_entries', 'cache_bytes',
            'cache_bypasses', 'event_reopens', 'native_snapshots')
    if (any(type(stats.get(key)) is not int or stats[key] < 0 for key in keys) or
            stats.get('cache_enabled') is not case['mapping_cache'] or
            stats['native_snapshots'] != (receipts if case['native_rx'] else 0)):
        raise ValueError('receiver counters do not match the configured mode')
    cached = case['mapping_cache']
    if (stats['cache_hits'] + stats['cache_misses'] != (receipts if cached else 0) or
            stats['cache_entries'] + stats['cache_bypasses'] != stats['cache_misses'] or
            stats['event_reopens'] != stats['cache_hits'] or
            stats['cache_entries'] > min(case.get('blocks', 8), 32) or
            stats['cache_bytes'] > 512 << 20 or bool(stats['cache_entries']) != bool(stats['cache_bytes'])):
        raise ValueError('mapping counters or budgets do not match the receipts')


def validate_receiver(record, case, *, install):
    if case['arm'] in ('A', 'B'):
        return validate_record(record, case)
    if record.get('config') != case or record.get('role') != 'subscriber':
        raise ValueError('unexpected receiver identity')
    verify_peer(checked_objects(record, case), True, prefixes=(PREFIX, CORE_PREFIX, install))
    paths = [Path(name) for name in record['loaded_objects']]
    for package in ('rclpy_hermos', 'rclpy_hermos_gpu'):
        if not any(path.is_relative_to(install / package) and path.name.startswith('_native.')
                   for path in paths):
            raise ValueError(f'missing isolated {package} binding')
    stats = record['runtime_after']
    if stats['active_owners'] or stats['pending_owners']:
        raise ValueError('experimental GPU owners did not settle')
    verify_counters(case, stats, len(record['samples']))


def report(results, output, protocol):
    """Retain all arms and expose invalid cells without constructing survivor speedups."""
    groups = comparisons(results)
    (output / 'comparisons.json').write_text(json.dumps(groups, indent=2) + '\n')
    lines = ['# GPU fanout receiver comparison', '',
             'Latency spans first fill through the last GPU completion observed for that ID.',
             'The latency columns are conditional on common IDs. Loss or unmatched rates invalidate ratios.',
             'Each repeat is separate. Short-run p99 is exploratory.', '',
             '| Case | Lost | Actual Hz | Within 1% | p50 / p95 / p99 µs |',
             '|---|---:|---:|---|---:|']
    if protocol.get('dds_shm'):
        lines[2:2] = [f'A uses the optional {profile(protocol)[1] >> 20} MiB Fast DDS SHM profile.', '']
    if protocol.get('packed_sum') or protocol.get('packed_fill'):
        fill = 'single CUDA launch' if protocol.get('packed_fill') else 'PyTorch fill'
        work = 'CUDA byte reduction' if protocol.get('packed_sum') else 'PyTorch sum'
        lines[2:2] = [f'Matched GPU workload with {fill} and {work}.', '']
    if protocol.get('reuse_staging'):
        lines[2:2] = ['A reuses a pageable message array for the full device-to-host copy.', '']
    for result in results:
        times = result['all_subscribers_completion_ns']
        hz = result['observed_send_hz']
        rate = f'{hz:.3f}' if hz is not None else '—'
        values = ' / '.join(f'{times[k]/1000:.2f}' for k in ('p50', 'p95', 'p99')) if times else '—'
        lines.append(f"| {result['case']['name']} | {result['lost']} | {rate} | "
                     f"{matched_rates([result])} | {values} |")
    if protocol.get('ready_diagnostics'):
        lines += ['', 'All-reader readiness includes the extra host wait before each checksum.',
                  'These quantiles include only IDs received by all subscribers.', '',
                  '| Case | Fill to last ready p50 / p95 / p99 µs |',
                  '|---|---:|']
        for result in results:
            times = result['all_subscribers_ready_ns']
            values = ' / '.join(f'{times[k]/1000:.2f}' for k in ('p50', 'p95', 'p99')) if times else '—'
            lines.append(f"| {result['case']['name']} | {values} |")
    if protocol.get('capacity'):
        lines += ['', 'Offered-rate qualification. No latency ratios are eligible.', '',
                  '| Case | Warmup loss | Pool full | Completed IDs/s | Sustained |',
                  '|---|---:|---:|---:|---|']
        for result in results:
            stats = result['capacity']
            lines.append(f"| {result['case']['name']} | {stats['lost_warmup']} | {stats['pool_full']} | "
                         f"{stats['completed_hz']:.2f} | {stats['sustained']} |")
    elif any(protocol.get(key) for key in (
            'timing_diagnostics', 'resource_diagnostics', 'ready_diagnostics', 'nsys_trace')):
        lines += ['', 'Diagnostic run only. No performance ratios are eligible.', '']
    else:
        lines += ['', 'See `comparisons.json` for paired ratios, 50× budgets and factorial effects in ns.',
                  'Negative differences indicate shorter latency.', '']
    (output / 'report.md').write_text('\n'.join(lines))


def main():
    args, settings = arguments(experimental=True)
    build, install, _ = roots(args.build_id)
    settings['build_id'] = args.build_id
    if args.receiver_costs:
        settings['timing_diagnostics'] = True
    cases = matrix(settings)

    def execute(case, protocol, path):
        return run_case(case, protocol, path,
                        receiver_env=receiver_environment(case, install),
                        check_receiver=partial(validate_receiver, install=install))

    def provenance():
        identity = capture_profile(capture(args.build_id), settings)
        if args.nsys_trace:
            from ..diagnostics.trace import trace_identity
            trace_identity(identity)
        if verified_slots(build) < settings['blocks'] and any(c['mapping_cache'] for c in cases):
            raise ValueError('selected cache cannot cover the requested pool')
        return capture_fast(identity, args.fast_id) if args.fast_id else identity

    run_matrix(args.output, settings, cases, capture=provenance,
               archive_sources=archive_sources, run_case=execute, report=report, shuffle=False)


if __name__ == '__main__':
    main()
