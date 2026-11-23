"""Bind an H2-only kernel A/B to one frozen, uninstrumented Release CPU installation."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from experiments.g5.cpu_latency.provenance import digest, hash_artifacts, hash_sources, require_release
from experiments.g5.evaluation.provenance import verify_bundle as verify_recorded_bundle, verify_frozen_cpu

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / 'build/hermos/g5/mq-identity-01'
CPU_BUILD = ROOT / 'build/hermos/g5/pynitros-registry-01'
CPU = ROOT / 'install/hermos/g5/pynitros-registry-01/cpu'
REFERENCE = ROOT / 'log/hermos/g5/pynitros-registry-full-01/results'
SNAPSHOT = ROOT / 'log/hermos/review-fixes/h2-mq-01/before'
H2_BUILD = ROOT / 'build/hermos/review-fixes/h2-mq-01'
KERNEL_FILES = ('Makefile', 'version.txt', 'hermos.h', 'hermos_main.c', 'hermos_init.c',
    'hermos_exit.c', 'hermos_ioctl.c', 'hermos_internal.c', 'hermos_internal.h',
    'hermos_memory_allocator.c', 'hermos_memory_allocator.h',
    'observation/endpoint_stats.c', 'observation/endpoint_stats.h')
CHANGED = {'hermos.h', 'hermos_ioctl.c', 'hermos_internal.c', 'hermos_internal.h'}


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n')


def cpu_identity():
    """Use archived source identity, rather than claiming old CPU binaries were rebuilt today."""
    old, artifacts, legacy_inputs = verify_frozen_cpu(
        ROOT, REFERENCE, CPU_BUILD, CPU, CPU, hash_artifacts)
    for package in ('hermoslib', 'rclpy_hermos', 'g5_benchmark_msgs', 'g5_benchmark_adapters'):
        require_release(CPU_BUILD / 'cpu' / package / 'CMakeCache.txt')
    return dict(artifact_sha256=artifacts, build_sources=old['build_sources'],
                references=legacy_inputs | {
                    str((REFERENCE / name).relative_to(ROOT)): digest(REFERENCE / name)
                    for name in ('provenance.json', 'provenance-end.json', 'sources.tar.gz')})


def prepare():
    identity = cpu_identity()
    BUILD.mkdir(parents=True, exist_ok=False)
    save(BUILD / 'cpu-identity.json', identity)
    saved = json.loads((SNAPSHOT.parent / 'before-sha256.json').read_text())
    fixed = json.loads((H2_BUILD / 'kernel-inputs.json').read_text())
    copies = {}
    for arm in ('before', 'after'):
        directory = BUILD / arm / 'kmod-source'
        files = {}
        for name in KERNEL_FILES:
            relative = Path('hermos/hermos_kmod') / name
            source = H2_BUILD / 'kmod-source' / name
            expected = fixed[str(relative)]
            if arm == 'before' and name in CHANGED:
                source = SNAPSHOT / relative
                expected = saved[str(relative)]
            if digest(source) != expected:
                raise RuntimeError(f'{arm} kernel snapshot changed: {name}')
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            files[name] = digest(target)
        copies[arm] = files
    differences = {name for name in KERNEL_FILES if copies['before'][name] != copies['after'][name]}
    if differences != CHANGED:
        raise RuntimeError(f'kernel differences are not H2-only: {differences}')
    save(BUILD / 'kernel-inputs.json', copies)
    print('frozen 13 kernel inputs per arm and', len(identity['artifact_sha256']), 'CPU artifacts')


def finish():
    identity = json.loads((BUILD / 'cpu-identity.json').read_text())
    if cpu_identity() != identity:
        raise RuntimeError('CPU source/artifact identity changed during build')
    copies = json.loads((BUILD / 'kernel-inputs.json').read_text())
    sources = hash_sources(('experiments/g5/mq_identity', 'experiments/g5/cpu_latency', 'experiments/g5/evaluation',
                            'phase4_gpu_core_probe/repair/session'))
    sources['experiments/g5/harness.py'] = digest(ROOT / 'experiments/g5/harness.py')
    inputs = CPU_BUILD / 'build-inputs.json'
    sources[str(inputs.relative_to(ROOT))] = digest(inputs)
    sources.update(identity['references'])
    sources.update(identity['artifact_sha256'])
    sources['build/hermos/device-arm64/host-tools/modpost'] = digest(
        ROOT / 'build/hermos/device-arm64/host-tools/modpost')
    probe = BUILD / 'registration/mq_registration'
    for arm in ('before', 'after'):
        directory = BUILD / arm
        bindings = dict(sources)
        for name, expected in copies[arm].items():
            path = directory / 'kmod-source' / name
            if digest(path) != expected:
                raise RuntimeError('frozen kernel input changed: ' + str(path))
            bindings[str(path.relative_to(ROOT))] = expected
        module = directory / 'kmod-source/hermos_rclpy.ko'
        manifest = {key: subprocess.check_output(['modinfo', '-F', key, str(module)],
                    text=True).strip() for key in ('name', 'vermagic', 'srcversion', 'devmode')}
        if manifest['name'] != 'hermos_rclpy' or manifest['devmode'] != '0660':
            raise RuntimeError('unexpected private module identity')
        bundle = directory / 'bundle'
        bundle.mkdir(exist_ok=False)
        artifacts = {'kmod/hermos_rclpy.ko': module, 'bin/mq_registration': probe,
                     'lib/libhermos.so': CPU / 'hermoslib/lib/libhermos.so',
                     'lib/libhermos_heaphook.so': CPU / 'hermoslib/lib/libhermos_heaphook.so'}
        manifest.update(kernel=os.uname().release, architecture=os.uname().machine, artifacts={})
        for name, source in artifacts.items():
            target = bundle / name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(source, target)
            data = target.read_bytes()
            manifest['artifacts'][name] = dict(sha256=digest(target), bytes=len(data),
                                               elf_machine=int.from_bytes(data[18:20], 'little'))
        save(bundle / 'source-before.json', bindings)
        save(bundle / 'artifacts.json', manifest)
        save(bundle / 'build-evidence.json', dict(arm=arm, inputs=copies[arm],
             cpu_reference=str(REFERENCE), module_source=str(directory / 'kmod-source'),
             command='make -j2 HERMOS_MODULE_NAME=hermos_rclpy CC=gcc-12 HOSTCC=gcc-12 MODPOST=<recorded>'))
    print('both source-bound device bundles ready')


def verify_bundle(bundle):
    """Recheck all inputs and ELF artifacts before and after an arm's measurement."""
    return verify_recorded_bundle(ROOT, bundle)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('prepare', 'finish'))
    args = parser.parse_args()
    (prepare if args.phase == 'prepare' else finish)()
