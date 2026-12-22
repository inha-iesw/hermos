"""Compare GPU paths with matched readers, clock and validation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from experiments.g5.gpu_fanout.epoch import execute_fanout
from experiments.g5.gpu_fanout.registered_input.placement import validate as validate_cpus
from experiments.g5.harness import peer_environment

ROOT = Path.cwd()
HERE = Path(__file__).resolve().parent
PREFIX = ROOT / 'install/hermos/ecosystem-wp3-after-02'
BASE = ROOT / 'build/hermos/ecosystem-wp3-after-02/bundle-01'
ARMS = ('bound', 'vanilla', 'strict')
SIZES = {'vga': (640, 480), 'hd': (1920, 1080), '4k': (3840, 2160)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(bundle):
    files = json.loads((bundle / 'source-before.json').read_text())
    for name, expected in files.items():
        if digest(ROOT / name) != expected:
            raise RuntimeError(f'measurement input changed: {name}')
    return files


def bundle(stage, target):
    files = verify(BASE)
    paths = [HERE.parent / 'epoch.py', HERE.parents[1] / 'harness.py', stage / 'libvalidate.so',
             HERE.parents[1] / 'pynitros_comparison/import_cache/import-cache.patch']
    for directory in (HERE, stage / 'core', stage / 'pkg', stage / 'install'):
        paths.extend(p for p in directory.rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    if reader_path(stage).is_file():
        paths.append(BASE.parent / 'rclpy_hermos/CMakeFiles/_native.dir/flags.make')
    files.update({str(p.relative_to(ROOT)): digest(p) for p in paths})
    shutil.copytree(BASE, target)
    (target / 'source-before.json').write_text(json.dumps(files, indent=2) + '\n')


def reader_path(stage):
    package = stage / 'install/rclpy_hermos_gpu/local/lib/python3.10/dist-packages/rclpy_hermos_gpu'
    return package / 'descriptor_reader.so'


def run_case(stage, path, config):
    path.mkdir()
    cfg = path / 'config.json'
    cfg.write_text(json.dumps(config, indent=2) + '\n')
    arm = config['arm']
    hermos = arm != 'vanilla'
    env = peer_environment('rmw_fastrtps_cpp', hermos=hermos,
                           heaphook=PREFIX / 'hermoslib/lib/libhermos_heaphook.so')
    env['ROS_DOMAIN_ID'] = str(140 + (os.getpid() + config['rep']) % 50)
    env['FASTRTPS_DEFAULT_PROFILES_FILE'] = str(HERE / 'shm.xml')
    prefix = PREFIX
    if arm in ('bound', 'direct'):
        prefix = stage / 'install/rclpy_hermos_gpu/local/lib/python3.10/dist-packages'
        env['PYTHONPATH'] = str(prefix) + ':' + os.environ['PYTHONPATH']
        env['ROS2_CUDA_IPC_IMPORT_CACHE'] = str(config['blocks'])
    commands = []
    for index in range(1 + config['subscribers']):
        argv = [sys.executable, '-B', '-u', '-m']
        if 'peer_cpus' in config:
            argv += ['experiments.g5.gpu_fanout.registered_input.placement', str(config['peer_cpus'][index])]
        if hermos:
            size = str(config['width'] * config['height'] * 3)
            argv += ['rclpy_hermos_gpu.launch', '--blocks', '0' if index else str(config['blocks']),
                     '--block-bytes', size, '--max-reads', str(config['reads']),
                     '--max-message-bytes', size, 'gpupeer:factory']
        else:
            argv += ['gpupeer']
        commands.append(dict(argv=argv + [str(cfg), str(index)], env=env))
    (path / 'commands.json').write_text(json.dumps(commands, indent=2) + '\n')
    total = config['samples'] + config['warmup']
    execute_fanout(commands, path, expected=total, period_ns=config['period_ns'])
    peers = [json.loads((path / f'peer-{i}.json').read_text()) for i in range(len(commands))]
    assert len({p['pid'] for p in peers}) == len(peers) and len({p['time_ns'] for p in peers}) == 1
    if config.get('serialized_destroy'):
        from experiments.g5.gpu_fanout.registered_input.node_close import verify as verify_close
        verify_close(path, peers)
    for index, peer in enumerate(peers):
        using_reader = bool(config.get('native_reader') and arm in ('bound', 'direct') and index)
        assert (str(reader_path(stage)) in peer['mapped']) == using_reader
        if using_reader:
            assert peer['descriptor_reads'] == len(peer['records'])
            assert peer['compared_descriptors'] == min(config['warmup'], len(peer['records']))
        if hermos:
            assert any(str(prefix) in lib and '/rclpy_hermos_gpu/_native.' in lib
                       for lib in peer['mapped'])
            stats = peer['runtime_after']
            assert not stats['active_owners'] and not stats['pending_owners']
        else:
            assert not any('/rclpy_hermos_gpu/' in lib or 'heaphook' in lib for lib in peer['mapped'])
    missing = [sorted(set(range(total)) - {r[0] for r in p['records']}) for p in peers]
    (path / 'missing.json').write_text(json.dumps(missing) + '\n')
    print(path.name, 'missing incl warmup', list(map(len, missing)), flush=True)
    return not any(missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['bundle', 'run'])
    parser.add_argument('stage', type=Path)
    parser.add_argument('out', nargs='?', type=Path)
    parser.add_argument('--resolution', choices=SIZES, default='4k')
    parser.add_argument('--hz', type=int, choices=(5, 30, 60, 120, 240), default=30)
    parser.add_argument('--subscribers', type=int, choices=(1, 2, 8), default=2)
    parser.add_argument('--peer-cpus', type=int, nargs='+', metavar='CPU',
                        help='Pin the publisher then each subscriber to distinct inherited CPUs.')
    parser.add_argument('--native-reader', action='store_true',
                        help='Use the native GpuTensor reader on bound and direct subscribers.')
    parser.add_argument('--serial-destroy', action='store_true',
                        help='Serialize node destruction after each trial on all paths.')
    parser.add_argument('--sync-ready', action='store_true',
                        help='Time reader stream completion before launching the full payload check.')
    parser.add_argument('--compare-producer', action='store_true',
                        help='Add a producer writing into the loan and time all arms from before generation.')
    parser.add_argument('--samples', type=int, default=1000)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--reps', type=int, default=3)
    args = parser.parse_args()
    manifest = Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE'])
    if args.native_reader and not reader_path(args.stage).is_file():
        parser.error('build a new stage with --native-reader first')
    if args.samples < 2 or min(args.warmup, args.reps) < 1 or (args.mode == 'run' and not args.out):
        parser.error('need output, at least two samples, one warmup and one repeat')
    if args.peer_cpus is not None:
        try:
            validate_cpus(args.peer_cpus, args.subscribers)
        except ValueError as error:
            parser.error(str(error))
    if args.mode == 'bundle':
        bundle(args.stage, manifest)
        return 0
    args.out.mkdir()
    verify(manifest)
    width, height = SIZES[args.resolution]
    success = True
    arms = ARMS + ('direct',) if args.compare_producer else ARMS
    try:
        for i in range(args.reps):
            offset = i % len(arms)
            for arm in arms[offset:] + arms[:offset]:
                cfg = dict(arm=arm, resolution=args.resolution, width=width, height=height, rep=i + 1,
                           hz=args.hz, period_ns=round(1e9 / args.hz), subscribers=args.subscribers,
                           blocks=max(12, round(args.hz * .14) + 4), reads=16, depth=4,
                           warmup=args.warmup, samples=args.samples, topic=f'/target50/p{os.getpid()}/image',
                           validator=str(args.stage / 'libvalidate.so'))
                if args.peer_cpus is not None:
                    cfg['peer_cpus'] = args.peer_cpus
                if args.native_reader:
                    cfg['native_reader'] = True
                if args.serial_destroy:
                    cfg['serialized_destroy'] = True
                if args.sync_ready:
                    cfg['sync_ready'] = True
                if args.compare_producer:
                    cfg['compare_producer'] = True
                path = args.out / f'{args.resolution}_{args.hz}_n{args.subscribers}_r{i+1}_{arm}'
                print('running', path.name, flush=True)
                success &= run_case(args.stage, path, cfg)
    finally:
        verify(manifest)
        print('input hashes verified', flush=True)
    return 0 if success else 2


if __name__ == '__main__':
    sys.exit(main())
