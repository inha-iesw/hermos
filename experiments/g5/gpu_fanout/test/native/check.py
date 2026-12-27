"""Opt-in checks of one installed overlay. The default mode never starts a CUDA workload."""

import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.g5.cpu_latency.provenance import digest
from experiments.g5.gpu_fanout.native.build import capture, roots
from experiments.g5.gpu_fanout.native.mapping.expand import verified_slots
from experiments.g5.gpu_fanout.native.run import receiver_environment
from experiments.g5.gpu_fanout.native.fastpath.build import capture as capture_fast
from .fast_check import check_gpu, check_worker


def check_cache(build):
    """Use only header paths from the core compilation, with assertions enabled and a fake releaser."""
    commands = json.loads((build / 'colcon/ros2_cuda_ipc_core/compile_commands.json').read_text())
    target, = (item for item in commands if item['file'].endswith('/subscriber/buffer_mapper.cpp'))
    tokens = iter(shlex.split(target['command']))
    includes = ['-I', str(Path(target['file']).parent)]
    for token in tokens:
        if token in ('-I', '-isystem'):
            includes.extend((token, next(tokens)))
        elif token.startswith('-I'):
            includes.append(token)
    with TemporaryDirectory(dir=build) as tmp:
        binary = Path(tmp) / 'test_cache'
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread',
                        f'-DEXPECTED_SLOTS={verified_slots(build)}',
                        *includes, Path(__file__).with_name('cache_test.cpp'), '-o', binary], check=True)
        subprocess.run([binary], check=True)


def check_gated_streams(build, install, tests, env):
    """Four ownership scenarios require a CUDA callback that is absent from Release."""
    root = install.parents[1] / 'gpu-native-gate' / install.name
    extension, = (root / 'rclpy_hermos_gpu').rglob('_native.*.so')
    link = build / 'gate/rclpy_hermos_gpu/CMakeFiles/_native.dir/link.txt'
    if str(install / 'ros2_cuda_ipc_core/lib/libros2_cuda_ipc_core.a') not in link.read_text():
        raise ValueError('test-only GPU binding linked the wrong CUDA core')
    initial = digest(extension)
    print('Gated test binding', str(extension), initial, flush=True)
    gated = env | {'PYTHONPATH': str(extension.parents[1]) + os.pathsep + env['PYTHONPATH']}
    subprocess.run([sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-q',
                    *[f'{tests}/test_native.py::test_native_tensor_ownership[{case}]'
                      for case in ('aliases', 'cancel', 'producer_ready', 'joined_streams')]],
                   env=gated, check=True)
    if digest(extension) != initial:
        raise RuntimeError('gated extension changed during tests')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build_id')
    parser.add_argument('--fast-id')
    parser.add_argument('--device', action='store_true')
    parser.add_argument('--cpp-prefix', type=Path, help='also check the stock C++ transport peer')
    args = parser.parse_args()
    build, install, _ = roots(args.build_id)
    if args.device and not os.getenv('G3_PEER_LOG_ROOT'):
        parser.error('device tests require the verified device session runner')
    if args.cpp_prefix and not args.device:
        parser.error('the C++ transport probe requires --device')
    def identity():
        result = capture(args.build_id)
        verified_slots(build)
        return capture_fast(result, args.fast_id) if args.fast_id else result

    before = identity()
    env = os.environ | receiver_environment(
        dict(arm='C11', native_rx=True, mapping_cache=True), install)
    if not args.device:
        check_cache(build)
        if args.fast_id:
            check_worker(args.fast_id)
    subprocess.run([sys.executable, '-B', '-c', """
from pathlib import Path
import sys
from rclpy_hermos import _native as cpu
from rclpy_hermos_gpu import _native as gpu
assert not hasattr(gpu, '_TestGate')
for module in (cpu, gpu):
    assert Path(module.__file__).is_relative_to(sys.argv[1]), module.__file__
try:
    gpu.Runtime._snapshot_lease(object())
except ValueError as error:
    assert 'immutable CPU lease owner' in str(error)
else:
    raise RuntimeError('invalid CPU lease owner accepted')
""", str(install)], env=env, check=True)
    if args.device:
        tests = 'rclpy_hermos_gpu/test/integration'
        env['G4_RUN_DEVICE'] = '1'
        check_gated_streams(build, install, tests, env)
        selection = [f'{tests}/test_transport.py::test_tensor_transport[python-python-{dtype}]'
                     for dtype in ('uint8', 'float32')]
        if args.cpp_prefix:
            prefix = args.cpp_prefix.resolve(strict=True)
            peer = prefix / 'lib/phase4_gpu_core_probe/g3_transport_peer'
            peer_sha = digest(peer)
            print('C++ peer', str(peer), peer_sha, flush=True)
            env['AMENT_PREFIX_PATH'] = str(prefix) + os.pathsep + env['AMENT_PREFIX_PATH']
            selection = [f'{tests}/test_transport.py::test_tensor_transport']
        subprocess.run([sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-q',
                        *[f'{tests}/test_native.py::test_native_tensor_ownership[{case}]'
                          for case in ('capsule', 'layout', 'generations', 'stream_mismatch')],
                        f'{tests}/test_async.py', *selection,
                        f'{tests}/test_transport.py::test_tensor_crash_recovery_preserves_independent_epoch'],
                       env=env, check=True)
        if args.cpp_prefix and digest(peer) != peer_sha:
            raise RuntimeError('C++ transport peer changed during verification')
        if args.fast_id:
            check_gpu(args.fast_id, tests)
    if before != identity():
        raise RuntimeError('overlay identity changed during verification')
    print('Verified installed C11 bindings' + (' and device lifecycle' if args.device else ' and cache'))


if __name__ == '__main__':
    main()
