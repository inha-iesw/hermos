"""Compile fresh, private receiver overlays from the verified G5 Release source trees."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

from experiments.g5.cpu_latency.provenance import (
    ROOT, digest, hash_artifacts, hash_sources, require_release)
from experiments.g5.gpu_latency.run import identity


HERE = Path(__file__).resolve().parent
CORE = 'build/g3/repaired/ros2_cuda_ipc/ros2_cuda_ipc_core'
PACKAGES = ('rclpy_hermos', 'ros2_cuda_ipc_core', 'rclpy_hermos_gpu')


def roots(tag):
    """Restrict every output to the experimental build/install/log paths."""
    if not re.fullmatch(r'[0-9]+', tag) or not int(tag):
        raise ValueError('expected a positive decimal build ID')
    return tuple(ROOT / kind / 'hermos/g5/gpu-native' / tag for kind in ('build', 'install', 'log'))


def inputs():
    """Include header-only experimental code and both patches in the source archive."""
    result = hash_sources(('rclpy_zc', 'rclpy_hermos_gpu', 'rclpy_hermos_gpu_msgs', CORE))
    for path in (HERE / 'build.py', HERE / 'build.sh', HERE / 'descriptor/receive.patch',
                 HERE / 'mapping/cache.patch', ROOT / 'phase4_gpu_core_probe/repair/patches/core-lifecycle.patch',
                 *HERE.glob('*/*.hpp')):
        result[str(path.relative_to(ROOT))] = digest(path)
    return result


def check_core(proof, source, patch_hash):
    """Require the exact reconstructed source that produced the stock Release core."""
    record = json.loads(proof.read_text())
    if (record.get('source') != str(source) or record.get('reconstruction_verified') is not True
            or record.get('patch_sha256') != patch_hash or record.get('source_sha256') != {
                str(path.relative_to(source)): digest(path)
                for path in source.rglob('*') if path.is_file() and '__pycache__' not in path.parts}):
        raise ValueError('repaired source differs from the verified production reconstruction')


def verified_inputs(production):
    proof = ROOT / 'log/hermos/g5/gpu-comparison/canonical-source-verification.json'
    check_core(proof, (ROOT / CORE).parent, production['canonical_patch_sha256'])
    return inputs() | {str(proof.relative_to(ROOT)): digest(proof)}


def prepare(build, install):
    """Patch only copies, with no fuzzy matching or reuse of a previous build."""
    if build.exists() or install.exists():
        raise FileExistsError('use a fresh build ID')
    source = build / 'source'
    before = verified_inputs(identity())
    # The workspace host gate scans ".". It must never discover experimental
    # copies as additional instances of the product packages.
    build.parent.mkdir(parents=True, exist_ok=True)
    (build.parent / 'COLCON_IGNORE').touch(exist_ok=True)
    for name in ('rclpy_zc', 'rclpy_hermos_gpu', CORE):
        shutil.copytree(ROOT / name, source / Path(name).name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.pytest_cache'))
    for folder, names in (
            ('rclpy_zc/src/types', ('view.hpp', 'reader.hpp')),
            ('rclpy_hermos_gpu/src/runtime', ('view.hpp', 'snapshot.hpp'))):
        for name in names:
            shutil.copy2(HERE / 'descriptor' / name, source / folder / name)
    shutil.copy2(HERE / 'mapping/cache.hpp', source / 'ros2_cuda_ipc_core/src/subscriber/cache.hpp')
    for name in ('descriptor/receive.patch', 'mapping/cache.patch'):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', HERE / name],
                       cwd=source, check=True)
    (build / 'inputs.json').write_text(json.dumps(before, indent=2) + '\n')
    return before, hash_sources((source,))


def artifacts(build, install):
    """Prove the selected prefix contains the expected Release packages and native modules."""
    for package in PACKAGES:
        require_release(build / 'colcon' / package / 'CMakeCache.txt')
    cache = (build / 'colcon/rclpy_hermos_gpu/CMakeCache.txt').read_text().splitlines()
    core = install / 'ros2_cuda_ipc_core/share/ros2_cuda_ipc_core/cmake'
    if f'ros2_cuda_ipc_core_DIR:PATH={core}' not in cache:
        raise ValueError('GPU binding did not select the experimental CUDA core')
    for package in ('rclpy_hermos', 'rclpy_hermos_gpu'):
        if len(list((install / package).rglob('_native.*.so'))) != 1:
            raise ValueError(f'missing or ambiguous native module for {package}')
    if not (install / 'ros2_cuda_ipc_core/lib/libros2_cuda_ipc_core.a').is_file():
        raise ValueError('missing experimental static CUDA core')
    return hash_artifacts(install)


def capture(tag):
    """Reject edited sources, mixed libraries or stale compiled overlays before measuring."""
    build, install, _ = roots(tag)
    production = identity()
    original = json.loads((build / 'inputs.json').read_text())
    manifest = json.loads((build / 'artifacts.json').read_text())
    compiled = hash_sources((build / 'source',))
    if (original != verified_inputs(production) or manifest['source'] != compiled or
            manifest['artifacts'] != artifacts(build, install)):
        raise RuntimeError('experimental inputs changed, use a fresh build ID')
    production['source_sha256'].update(original)
    production['source_sha256'].update(compiled)
    for name in ('inputs.json', 'artifacts.json'):
        path = build / name
        production['source_sha256'][str(path.relative_to(ROOT))] = digest(path)
    production['experimental_artifacts'] = manifest['artifacts']
    return production


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    args = parser.parse_args()
    build, install, log = roots(args.tag)
    original, compiled = prepare(build, install)
    subprocess.run([
        'colcon', '--log-base', log, 'build', '--executor', 'sequential',
        '--base-paths', build / 'source', '--packages-select', *PACKAGES,
        '--build-base', build / 'colcon', '--install-base', install,
        '--cmake-args', '-DCMAKE_BUILD_TYPE=Release', '-DBUILD_TESTING=OFF',
        '-DAMENT_CMAKE_SYMLINK_INSTALL=OFF', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
        '-DPython3_EXECUTABLE=/usr/bin/python3', '-DCUDAToolkit_ROOT=/usr/local/cuda-13.2'],
        cwd=ROOT, check=True)
    if original != verified_inputs(identity()) or compiled != hash_sources((build / 'source',)):
        raise RuntimeError('experimental sources changed during build')
    manifest = dict(source=compiled, artifacts=artifacts(build, install))
    (build / 'artifacts.json').write_text(json.dumps(manifest, indent=2) + '\n')
    capture(args.tag)


if __name__ == '__main__':
    main()
