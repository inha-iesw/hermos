"""Compare real installed registry writers using fresh, owned tmpfs roots."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[4]
PREFIXES = dict(baseline=ROOT / 'install/hermos/g5/pynitros-publisher-batch-01',
                candidate=ROOT / 'install/hermos/g5/pynitros-registry-01')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def order(pairs):
    if pairs < 1:
        raise ValueError('pairs must be positive')
    for pair in range(1, pairs + 1):
        for arm in (('baseline', 'candidate') if pair % 2 else ('candidate', 'baseline')):
            yield pair, arm


def environment(prefix):
    env = dict(os.environ)
    env.pop('LD_PRELOAD', None)
    libraries = [str(path) for path in sorted((prefix / 'cpu').glob('*/lib'))]
    env.update(LD_LIBRARY_PATH=':'.join(libraries + ['/opt/ros/humble/lib']), ROS_DOMAIN_ID='0')
    return env


def build(output):
    source = Path(__file__).with_suffix('.cpp')
    prefix = PREFIXES['baseline'] / 'cpu/hermoslib'
    probe = output / 'registration-probe'
    command = ['c++', '-O3', '-DNDEBUG', '-std=c++17', str(source),
               '-I' + str(prefix / 'include'), '-L' + str(prefix / 'lib'),
               '-lhermos', '-ldl', '-pthread', '-o', str(probe)]
    env = environment(PREFIXES['baseline'])
    command += ['-Wl,-rpath-link,' + path for path in env['LD_LIBRARY_PATH'].split(':')]
    subprocess.run(command, env=env, check=True, capture_output=True, text=True)
    value = dict(command=command, compiler=subprocess.check_output(
        ['c++', '--version'], text=True), source_sha256=digest(source),
        header_sha256=digest(prefix / 'include/hermos/internal/type_registry_writer.hpp'),
        probe_sha256=digest(probe))
    (output / 'build.json').write_text(json.dumps(value, indent=2) + '\n')
    return probe


def stats(values):
    ordered = sorted(values)
    def quantile(q):
        position = (len(ordered) - 1) * q
        lower = int(position)
        return ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] -
                                 ordered[lower]) * (position - lower)
    return dict(mean=statistics.mean(values), p50=quantile(.5), p90=quantile(.9),
                p99=quantile(.99), maximum=max(values))


def validate(record, expected, appends, temporary):
    if Path(record['loaded_library']).resolve() != expected.resolve():
        raise RuntimeError('probe loaded a different libhermos')
    path = Path(record['registry_path'])
    if not path.is_relative_to(temporary) or path.exists():
        raise RuntimeError('registry path escaped owned root or normal cleanup failed')
    if record['lines'] != appends + 1 or len(record['append_ns']) != appends:
        raise RuntimeError('registry write count differs')
    if record['first_ns'] <= 0 or any(value <= 0 for value in record['append_ns']):
        raise RuntimeError('invalid duration')


def host_state():
    paths = [Path('/proc/stat'), Path('/proc/loadavg')]
    paths.extend(Path('/sys/devices/system/cpu').glob('cpu[0-9]*/cpufreq/scaling_cur_freq'))
    return dict(monotonic_ns=time.monotonic_ns(), wall_time_ns=time.time_ns(),
                observations={str(path): path.read_text().strip() for path in paths})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pairs', type=int, default=200)
    parser.add_argument('--appends', type=int, default=100)
    parser.add_argument('--build-only', action='store_true')
    args = parser.parse_args()
    if not args.output.is_absolute() or args.pairs < 1 or not 1 <= args.appends <= 10000:
        parser.error('absolute fresh output, positive pairs and 1..10000 appends required')
    args.output.mkdir(parents=True)
    probe = build(args.output)
    if args.build_only:
        return
    libraries = {arm: prefix / 'cpu/hermoslib/lib/libhermos.so'
                 for arm, prefix in PREFIXES.items()}
    before = {arm: digest(path) for arm, path in libraries.items()}
    metadata = {arm: dict(path=str(path), sha256=before[arm],
                         mtime_ns=path.stat().st_mtime_ns, bytes=path.stat().st_size)
                for arm, path in libraries.items()}
    state_before = host_state()
    (args.output / 'protocol.json').write_text(json.dumps(dict(
        pairs=args.pairs, appends=args.appends, libraries=metadata,
        probe_sha256=digest(probe), environment_before=state_before), indent=2) + '\n')
    records = []
    for pair, arm in order(args.pairs):
        with tempfile.TemporaryDirectory(prefix='hermos-registry-bench-', dir='/dev/shm') as name:
            env = dict(environment(PREFIXES[arm]), HERMOS_TMPFS_DIR=name)
            completed = subprocess.run([str(probe), str(args.appends)], env=env,
                                       capture_output=True, text=True, timeout=10, check=True)
            record = json.loads(completed.stdout)
            validate(record, libraries[arm], args.appends, Path(name))
            record.update(pair=pair, arm=arm, stderr=completed.stderr,
                          observed_monotonic_ns=time.monotonic_ns())
            records.append(record)
            with (args.output / 'raw.jsonl').open('a') as stream:
                stream.write(json.dumps(record) + '\n')
    if before != {arm: digest(path) for arm, path in libraries.items()}:
        raise RuntimeError('library changed during measurement')
    result = dict(pairs=args.pairs, appends=args.appends, unit='ns',
                  library_sha256=before, probe_sha256=digest(probe),
                  libraries={arm: str(path) for arm, path in libraries.items()},
                  kernel=platform.release(), affinity=sorted(os.sched_getaffinity(0)),
                  uid=os.geteuid(), filesystem='/dev/shm tmpfs',
                  environment_before=state_before, environment_after=host_state(), arms={})
    for arm in libraries:
        rows = [row for row in records if row['arm'] == arm]
        result['arms'][arm] = dict(first=stats([row['first_ns'] for row in rows]),
            append_pooled=stats([value for row in rows for value in row['append_ns']]),
            per_process_append_mean=stats([statistics.mean(row['append_ns']) for row in rows]))
    paired = {arm: [row for row in records if row['arm'] == arm] for arm in libraries}
    result['paired_first_delta_ns'] = stats([
        new['first_ns'] - old['first_ns']
        for old, new in zip(paired['baseline'], paired['candidate'])])
    result['limitations'] = [
        'First call excludes process/ELF loading and singleton construction.',
        'Fresh registry directories per process; CPU/filesystem caches are not flushed.',
        'Appends are a burst of equal metadata rows into the cached fd, with file growth.',
        'No heaphook, endpoint/kmod creation, GPU operations or discovery reader.']
    (args.output / 'analysis.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
