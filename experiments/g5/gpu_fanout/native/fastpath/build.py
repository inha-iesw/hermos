"""Build and attest the private G5 publisher and the paired CUDA byte reduction."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from experiments.g5.cpu_latency.provenance import ROOT, digest, hash_artifacts, hash_sources, require_release

HERE = Path(__file__).resolve().parent
CUDA = Path('/usr/local/cuda-13.2')


def roots(tag):
    """Reserve a prefix separate from the already verified receiver overlay."""
    if not re.fullmatch('[0-9]+', tag) or not int(tag):
        raise ValueError('expected a positive decimal fast build ID')
    return tuple(ROOT / kind / 'hermos/g5/gpu-native-fast' / tag for kind in ('build', 'install', 'log'))


def kernel(tag):
    return roots(tag)[1] / 'libg5_sum.so'


def _inputs():
    return hash_sources(('rclpy_zc',)) | {
        str(path.relative_to(ROOT)): digest(path)
        for path in (HERE / 'build.py', HERE / 'direct.patch', HERE / 'sum.cu')}


def _manifest(tag):
    build, install, _ = roots(tag)
    require_release(build / 'colcon/rclpy_hermos/CMakeCache.txt')
    if (not kernel(tag).is_file() or
            len(list((install / 'rclpy_hermos').rglob('_native.*.so'))) != 1):
        raise RuntimeError('missing publisher or consumer library')
    return dict(inputs=_inputs(), compiled=hash_sources((build / 'source',)),
                artifacts=hash_artifacts(install))


def capture(identity, tag):
    """Reject stale binaries and archive the exact patch, CUDA input and compiled source."""
    manifest = roots(tag)[0] / 'manifest.json'
    current = _manifest(tag)
    if current != json.loads(manifest.read_text()):
        raise RuntimeError('fast-path inputs or artifacts changed, use a new build ID')
    identity['source_sha256'].update(current['inputs'] | current['compiled'])
    identity['source_sha256'][str(manifest.relative_to(ROOT))] = digest(manifest)
    identity['fast_artifacts'] = current['artifacts']
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    args = parser.parse_args()
    build, install, log = roots(args.tag)
    if any(path.exists() for path in (build, install, log)):
        raise FileExistsError('choose a fresh fast build ID')
    original = _inputs()
    build.mkdir(parents=True)
    (build.parent / 'COLCON_IGNORE').touch(exist_ok=True)
    source = build / 'source'
    shutil.copytree(ROOT / 'rclpy_zc', source / 'rclpy_zc',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.pytest_cache'))
    subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', HERE / 'direct.patch'],
                   cwd=source, check=True)
    compiled = hash_sources((source,))
    subprocess.run([
        'colcon', '--log-base', log, 'build', '--executor', 'sequential',
        '--base-paths', source, '--packages-select', 'rclpy_hermos',
        '--build-base', build / 'colcon', '--install-base', install,
        '--cmake-args', '-DCMAKE_BUILD_TYPE=Release', '-DBUILD_TESTING=OFF',
        '-DAMENT_CMAKE_SYMLINK_INSTALL=OFF', '-DPython3_EXECUTABLE=/usr/bin/python3'],
        cwd=ROOT, env=os.environ | {'CMAKE_BUILD_PARALLEL_LEVEL': '2'}, check=True)
    subprocess.run([CUDA / 'bin/nvcc', '-O3', '-std=c++17', '-arch=sm_110', '--shared',
                    '--cudart=shared', '-Xcompiler=-fPIC', '-Xlinker=-rpath',
                    f'-Xlinker={CUDA}/lib64', HERE / 'sum.cu', '-o', kernel(args.tag)], check=True)
    final = _manifest(args.tag)
    if final['inputs'] != original or final['compiled'] != compiled:
        raise RuntimeError('fast-path source changed during build')
    (build / 'manifest.json').write_text(json.dumps(final, indent=2) + '\n')


if __name__ == '__main__':
    main()
