"""Bind the comparison to fresh production builds and pinned competitor bytes."""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from experiments.g5.cpu_latency.provenance import (
    archive_sources, digest, hash_artifacts, hash_sources, require_release, verify_peer)
from experiments.g5.evaluation.provenance import current_cpu_sources, verify_cpu_install, verify_performance_hook


__all__ = ('ROOT', 'BUILD', 'INSTALL', 'CPU_PREFIX', 'CORE_PREFIX', 'GPU_PREFIX', 'VARIANT',
           'capture', 'verify_record', 'archive_sources')
ROOT = Path(__file__).resolve().parents[3]
VARIANT = os.environ.get('HERMOS_COMPARISON_VARIANT', 'strict')
CACHE_PATCH = Path(__file__).resolve().parent / 'import_cache/import-cache.patch'
CACHE_PATCH_SHA256 = 'f63bd3d3de0f017eb2b4988b6adddb7e52914e4eb6d05a81174b0a7abf810c52'


def variant_paths(variant):
    """Keep the measured strict artifact locations as the default."""
    names = {'strict': 'pynitros-comparison', 'import-cache': 'pynitros-cache',
             'publisher-batch': 'pynitros-publisher-batch', 'registry': 'pynitros-registry'}
    if variant not in names:
        raise ValueError(f'unknown HERM0S comparison variant: {variant}')
    name = names[variant]
    return (ROOT / f'build/hermos/g5/{name}-01', ROOT / f'install/hermos/g5/{name}-01',
            ROOT / f'log/hermos/g5/{name}-build-01')


def require_cache_patch(path=CACHE_PATCH):
    """Reject edits to the separately authorized experimental patch."""
    value = digest(path)
    if value != CACHE_PATCH_SHA256:
        raise RuntimeError('import cache patch differs from the approved bytes')
    return value


def cache_capacity(variant):
    """Require the agreed 64-entry experiment, or an inactive strict baseline."""
    value = os.environ.get('ROS2_CUDA_IPC_IMPORT_CACHE', '')
    if variant == 'strict':
        if value not in ('', '0'):
            raise RuntimeError('strict comparison must not inherit an enabled import cache')
        return 0
    if value != '64':
        raise RuntimeError('import-cache comparison requires exactly 64 entries')
    return 64


BUILD, INSTALL, LOGS = variant_paths(VARIANT)
CPU_PREFIX = INSTALL / 'cpu'
CORE_PREFIX = INSTALL / 'core'
GPU_PREFIX = INSTALL / 'gpu'
CORE_SOURCE = BUILD / 'core-source/ros2_cuda_ipc'
PRODUCT_SOURCES = (
    'rclpy_zc', 'rclpy_zc_msgs', 'rclpy_hermos_codegen', 'rclpy_hermos_adapters',
    'hermos_runtime', 'hermos_launch', 'hermos/hermos_heaphook', 'hermos/src',
    'rclpy_hermos_gpu', 'rclpy_hermos_gpu_msgs',
    str((CORE_SOURCE / 'ros2_cuda_ipc_core').relative_to(ROOT)),
    str((CORE_SOURCE / 'ros2_cuda_ipc_msgs').relative_to(ROOT)))


def prepare_core():
    """Reconstruct the adopted patch privately without changing older prepared trees."""
    from phase4_gpu_core_probe.repair.lineage.verify import validate

    scenario = ROOT / 'phase4_gpu_core_probe/repair'
    prepared = subprocess.run(
        [sys.executable, str(scenario.parent / 'scripts/prepare_upstream.py')],
        check=True, capture_output=True, text=True)
    pristine = Path(json.loads(prepared.stdout)['upstream'])
    validate(scenario, pristine)
    patch = scenario / 'patches/core-lifecycle.patch'
    CORE_SOURCE.parent.mkdir(parents=True, exist_ok=True)

    def inventory(directory):
        return {str(p.relative_to(directory)): digest(p) for p in directory.rglob('*')
                if p.is_file() and '__pycache__' not in p.parts}

    with tempfile.TemporaryDirectory(prefix='reconstruct-', dir=CORE_SOURCE.parent) as temporary:
        staged = Path(temporary) / 'source'
        shutil.copytree(pristine, staged, ignore=shutil.ignore_patterns('__pycache__'))
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=staged, check=True, capture_output=True, text=True)
        if VARIANT != 'strict':
            require_cache_patch()
            target = staged / 'ros2_cuda_ipc_core/src/subscriber/buffer_mapper.cpp'
            subprocess.run(['patch', '--batch', '--fuzz=0', str(target), str(CACHE_PATCH)],
                           check=True, capture_output=True, text=True)
        expected = inventory(staged)
        if CORE_SOURCE.exists():
            if inventory(CORE_SOURCE) != expected:
                raise RuntimeError('scenario core differs from reconstructed canonical patch')
        else:
            shutil.copytree(staged, CORE_SOURCE)
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / 'canonical-source.json').write_text(json.dumps(dict(
        source=str(CORE_SOURCE), variant=VARIANT, canonical_patch_sha256=digest(patch),
        import_cache_patch_sha256=require_cache_patch() if VARIANT != 'strict' else None,
        upstream_revision='0e8933c8e58ffa7f1240a4c9efda3a2b84e5398c',
        source_sha256=expected, reconstruction_verified=True), indent=2) + '\n')


def kernel_sources():
    """Use tracked/unignored source bytes, excluding generated kbuild outputs."""
    names = subprocess.check_output([
        'git', '-C', str(ROOT / 'hermos'), 'ls-files', '-z', '--cached', '--others',
        '--exclude-standard', '--', 'hermos_kmod']).split(b'\0')
    return {str(Path('hermos') / os.fsdecode(name)): digest(ROOT / 'hermos' / os.fsdecode(name))
            for name in names if name and (ROOT / 'hermos' / os.fsdecode(name)).is_file()}


def build_inputs():
    values = hash_sources(PRODUCT_SOURCES)
    values.update(kernel_sources())
    for name in ('phase4_gpu_core_probe/repair/patches/core-lifecycle.patch',
                 'build/hermos/device-arm64/host-tools/modpost'):
        values[name] = digest(ROOT / name)
    if VARIANT != 'strict':
        values[str(CACHE_PATCH.relative_to(ROOT))] = require_cache_patch()
    return values


def copy_competitor():
    """Copy the unchanged strict comparator and prove every copied file's identity."""
    before_build, before_install, _ = variant_paths('strict')

    def inventory(directory):
        return {str(p.relative_to(directory)): digest(p) for p in directory.rglob('*')
                if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'}

    evidence = {}
    for source, target in ((before_build / 'upstream', BUILD / 'upstream'),
                           (before_install / 'upstream', INSTALL / 'upstream'),
                           (before_install / 'python', INSTALL / 'python')):
        expected = inventory(source)
        if not expected:
            raise RuntimeError(f'strict competitor installation is absent: {source}')
        if not target.exists():
            shutil.copytree(source, target,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        if inventory(target) != expected:
            raise RuntimeError(f'copied competitor differs from strict baseline: {target}')
        evidence[str(target.relative_to(ROOT))] = dict(
            copied_from=str(source.relative_to(ROOT)), sha256=expected)
    (BUILD / 'competitor-copy.json').write_text(json.dumps(evidence, indent=2) + '\n')


def prepare_build():
    """Freeze compilation inputs and build the module from its own source copy."""
    BUILD.mkdir(parents=True, exist_ok=True)
    prepare_core()
    if VARIANT != 'strict':
        copy_competitor()
    inputs = build_inputs()
    path = BUILD / 'build-inputs.json'
    if path.exists():
        if json.loads(path.read_text()) != inputs:
            raise RuntimeError('build inputs changed; preserve this build and choose a fresh stage')
    else:
        path.write_text(json.dumps(inputs, indent=2) + '\n')
    for name, expected in kernel_sources().items():
        source = ROOT / name
        target = BUILD / 'kmod-source' / source.relative_to(ROOT / 'hermos/hermos_kmod')
        if target.exists():
            if digest(target) != expected:
                raise RuntimeError(f'kernel source copy changed: {target}')
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def check_build_inputs():
    expected = json.loads((BUILD / 'build-inputs.json').read_text())
    if expected != build_inputs():
        raise RuntimeError('current source differs from frozen compilation inputs')
    return expected


def check_cpu_manifest():
    """Retain the CPU installed-source binding and verify each selected artifact."""
    sources = current_cpu_sources(ROOT)
    verify_cpu_install(CPU_PREFIX, sources)
    verify_performance_hook(CPU_PREFIX, BUILD / 'heaphook/release')
    return sources



def finish_build():
    """Create the canonical runner bundle after checking unchanged source bytes."""
    inputs = check_build_inputs()
    check_cpu_manifest()
    module = BUILD / 'kmod-source/hermos_rclpy.ko'
    manifest = {key: subprocess.check_output(['modinfo', '-F', key, str(module)], text=True).strip()
                for key in ('name', 'vermagic', 'srcversion', 'devmode')}
    if (manifest['name'] != 'hermos_rclpy' or manifest['devmode'] != '0660' or
            manifest['vermagic'].split()[0] != os.uname().release):
        raise RuntimeError('kernel module identity or permissions differ')
    bootstrap = Path('/usr/local/libexec/rclpy-zc-gpu/namespace-bootstrap.py')
    if digest(bootstrap) != digest(ROOT / 'hermos_runtime/packaging/system/namespace-bootstrap.py'):
        raise RuntimeError('installed namespace bootstrap differs from inspected source')
    bundle = BUILD / 'bundle'
    bundle.mkdir(exist_ok=False)
    artifacts = {'kmod/hermos_rclpy.ko': module,
                 'lib/libhermos.so': CPU_PREFIX / 'hermoslib/lib/libhermos.so',
                 'lib/libhermos_heaphook.so': CPU_PREFIX / 'hermoslib/lib/libhermos_heaphook.so',
                 'lib/libhermos_ioctl_wrapper.so': CPU_PREFIX /
                 'hermos_ioctl_wrapper/lib/libhermos_ioctl_wrapper.so'}
    manifest.update(kernel=os.uname().release, architecture=os.uname().machine, artifacts={})
    for name, source in artifacts.items():
        target = bundle / name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source, target)
        data = target.read_bytes()
        if int.from_bytes(data[18:20], 'little') != 183:
            raise RuntimeError(f'non-aarch64 artifact: {source}')
        manifest['artifacts'][name] = dict(sha256=digest(target), bytes=len(data), elf_machine=183)
    (bundle / 'artifacts.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (bundle / 'source-before.json').write_text(json.dumps(inputs, indent=2) + '\n')
    (bundle / 'build-evidence.json').write_text(json.dumps(dict(
        module_built_from_current_sources=True, module_source=str(BUILD / 'kmod-source'),
        bootstrap_sha256=digest(bootstrap), build_inputs=str(BUILD / 'build-inputs.json')),
        indent=2) + '\n')
    print(json.dumps(dict(bundle=str(bundle), source_inputs=len(inputs),
                          module_sha256=digest(module), srcversion=manifest['srcversion'])))


def capture():
    """Freeze source, installed code and environment without initializing CUDA."""
    inputs = check_build_inputs()
    capacity = cache_capacity(VARIANT)
    patch_sha = require_cache_patch() if VARIANT != 'strict' else None
    sources = check_cpu_manifest()
    for folder, packages in (
            ('cpu', ('hermoslib', 'rclpy_hermos', 'g5_benchmark_msgs', 'g5_benchmark_adapters')),
            ('core', ('ros2_cuda_ipc_msgs', 'ros2_cuda_ipc_core', 'rclpy_hermos_gpu_msgs')),
            ('gpu', ('rclpy_hermos_gpu',))):
        for package in packages:
            require_release(BUILD / folder / package / 'CMakeCache.txt')
    for path in (INSTALL / 'upstream/local_setup.bash', INSTALL / 'python/isaac_ros_pynitros'):
        if not path.exists():
            raise RuntimeError(f'competitor installation is absent: {path}')
    values = hash_sources((*PRODUCT_SOURCES, 'experiments/g5',
                           'phase4_gpu_core_probe/repair/recovery',
                           'phase4_gpu_core_probe/repair/session'))
    values.update(inputs)
    values.update(hash_sources((str((BUILD / 'upstream').relative_to(ROOT)),)))
    values.update(hash_sources((str((INSTALL / 'python').relative_to(ROOT)),)))
    for path in (BUILD / 'build-inputs.json', BUILD / 'upstream/downloads.json',
                 BUILD / 'upstream/compatibility.patch',
                 INSTALL / 'python/comparison-upstream.json'):
        values[str(path.relative_to(ROOT))] = digest(path)
    if VARIANT != 'strict':
        values[str(CACHE_PATCH.relative_to(ROOT))] = patch_sha
        values[str((BUILD / 'competitor-copy.json').relative_to(ROOT))] = digest(
            BUILD / 'competitor-copy.json')
    dds = ('CYCLONEDDS_URI', 'FASTRTPS_DEFAULT_PROFILES_FILE',
           'FASTDDS_DEFAULT_PROFILES_FILE', 'RMW_FASTRTPS_USE_QOS_FROM_XML',
           'RMW_FASTRTPS_PUBLICATION_MODE', 'SKIP_DEFAULT_XML')
    return dict(source_sha256=values, artifact_sha256=hash_artifacts(INSTALL),
                hermos_variant=VARIANT, import_cache_capacity=capacity,
                import_cache_patch_sha256=patch_sha,
                build_sources=sources, platform=platform.platform(),
                python=platform.python_version(), cpu_affinity=sorted(os.sched_getaffinity(0)),
                dds_environment={key: os.environ.get(key) for key in dds},
                package_versions={name: importlib.metadata.version(name)
                                  for name in ('torch', 'cuda-bindings', 'numpy', 'posix-ipc')},
                ros_distro=os.environ.get('ROS_DISTRO'),
                compiler=subprocess.check_output(
                    ['gcc-12', '--version'], text=True).splitlines()[0],
                cuda_driver=subprocess.check_output([
                    'nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'],
                    text=True).strip(),
                namespace_bootstrap_sha256=digest(Path(
                    '/usr/local/libexec/rclpy-zc-gpu/namespace-bootstrap.py')),
                kernel_bundle_sha256=digest(BUILD / 'bundle/artifacts.json'),
                git_head=subprocess.check_output(
                    ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                hermos_head=subprocess.check_output(
                    ['git', 'rev-parse', 'HEAD'], cwd=ROOT / 'hermos', text=True).strip())


def verify_record(record, case):
    """Reject mixed project libraries and require settled HERM0S runtime owners."""
    if record.get('config') != case:
        raise ValueError('peer configuration differs from the frozen case')
    proposed = case['transport'] == 'hermos'
    if proposed:
        verify_peer(record, True, prefixes=(CPU_PREFIX, CORE_PREFIX, GPU_PREFIX))
        paths = [Path(path) for path in record['loaded_objects']]
        if not any(path.is_relative_to(GPU_PREFIX) and path.name.startswith('_native.')
                   for path in paths):
            raise RuntimeError('selected GPU native module was not loaded')
        after = record['runtime_after']
        if after['active_owners'] or after['pending_owners']:
            raise RuntimeError('HERM0S runtime owners did not settle')
    else:
        paths = [Path(path) for path in record['loaded_objects']]
        if any(path.name == 'libhermos_heaphook.so' for path in paths):
            raise RuntimeError('competitor must not load the Hermos heaphook')
        if any(not path.resolve().is_relative_to(INSTALL) for path in paths):
            raise RuntimeError('competitor loaded project artifacts from another install')
        modules = record.get('competitor_modules', {})
        required = ('isaac_ros_pynitros', 'isaac_ros_nitros_bridge_interfaces', 'posix_ipc')
        if not isinstance(modules, dict) or not all(any(
                name in Path(path).parts or Path(path).name.startswith(name + '.')
                for path in modules) for name in required):
            raise RuntimeError('competitor runtime inventory is incomplete')
        for name, expected in modules.items():
            path = Path(name)
            if (not path.resolve().is_relative_to(INSTALL) or not path.is_file() or
                    digest(path) != expected):
                raise RuntimeError(f'competitor source identity differs: {name}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare-build', action='store_true')
    mode.add_argument('--finish-build', action='store_true')
    arguments = parser.parse_args()
    prepare_build() if arguments.prepare_build else finish_build()
