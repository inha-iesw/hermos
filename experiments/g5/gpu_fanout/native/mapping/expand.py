"""Build the 32-entry cache variant without changing the original eight-entry inputs."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.g5.cpu_latency.provenance import ROOT, digest, hash_sources
from experiments.g5.gpu_latency.run import identity
from ..build import PACKAGES, artifacts, capture, prepare, roots, verified_inputs


HEADER = Path(__file__).with_name('cache.hpp')
RELATIVE = Path('source/ros2_cuda_ipc_core/src/subscriber/cache.hpp')


def expanded_header():
    """Only raise the number of slots. Byte budget, keys and cleanup stay identical."""
    original = HEADER.read_text()
    if original.count('std::array<Entry, 8>') != 1:
        raise ValueError('unexpected base cache layout')
    return original.replace('std::array<Entry, 8>', 'std::array<Entry, 32>')


def slots(path):
    """Recognize the exact header used in the private receiver build."""
    code = path.read_text()
    if code == HEADER.read_text():
        return 8
    if code == expanded_header():
        return 32
    raise ValueError('unrecognized mapping cache')


def verified_slots(build):
    """Pair the expanded header with its build recipe, including on a device rerun."""
    count = slots(build / RELATIVE)
    manifest = json.loads((build / 'artifacts.json').read_text())
    expected = digest(Path(__file__)) if count == 32 else None
    if manifest.get('expansion') != expected:
        raise ValueError('mapping cache does not match build recipe')
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    args = parser.parse_args()
    build, install, log = roots(args.tag)
    if log.exists():
        raise FileExistsError('use a fresh build ID')
    script = digest(Path(__file__))
    original, _ = prepare(build, install)
    (build / RELATIVE).write_text(expanded_header())
    compiled = hash_sources((build / 'source',))
    subprocess.run([
        'colcon', '--log-base', log, 'build', '--executor', 'sequential',
        '--base-paths', build / 'source', '--packages-select', *PACKAGES,
        '--build-base', build / 'colcon', '--install-base', install,
        '--cmake-args', '-DCMAKE_BUILD_TYPE=Release', '-DBUILD_TESTING=OFF',
        '-DAMENT_CMAKE_SYMLINK_INSTALL=OFF', '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
        '-DPython3_EXECUTABLE=/usr/bin/python3', '-DCUDAToolkit_ROOT=/usr/local/cuda-13.2'],
        cwd=ROOT, check=True)
    if (original != verified_inputs(identity()) or compiled != hash_sources((build / 'source',))
            or digest(Path(__file__)) != script):
        raise RuntimeError('experimental sources changed during build')
    manifest = dict(source=compiled, artifacts=artifacts(build, install), expansion=script)
    (build / 'artifacts.json').write_text(json.dumps(manifest, indent=2) + '\n')
    capture(args.tag)
    verified_slots(build)


if __name__ == '__main__':
    main()
