"""Build an isolated Thor device bundle for the stock G5 Release prefixes."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from experiments.g5.cpu_latency.provenance import PREFIX, ROOT, digest
from experiments.g5.evaluation.provenance import verify_bundle
from experiments.g5.gpu_latency.run import identity


def validate_module(info):
    """Reject the wrong target or device policy before starting a privileged session."""
    if (info['name'] != 'hermos_rclpy' or info['devmode'] != '0660' or
            info['architecture'] != 'aarch64' or not info['srcversion'] or
            info['vermagic'].split()[:1] != [info['kernel']]):
        raise ValueError(f'unexpected Thor module identity: {info}')


def sources():
    """Bind the measured release binaries, their sources, and all kbuild inputs."""
    current = identity()
    inputs = {name: sha for name, sha in current['source_sha256'].items()
              if not name.startswith('experiments/g5/')}
    inputs.update(current['artifact_sha256'])
    inputs.update(current['gpu_artifacts'])
    inputs['phase4_gpu_core_probe/repair/patches/core-lifecycle.patch'] = current['canonical_patch_sha256']
    for name in ('experiments/g5/messages', 'experiments/g5/adapters', 'hermos/hermos_kmod',
                 'hermos/src/hermos_ioctl_wrapper', 'rclpy_zc_msgs'):
        for path in (ROOT / name).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                inputs[str(path.relative_to(ROOT))] = digest(path)
    return inputs


def package(directory):
    """Build from a private copy and never modify the submodule or system tools."""
    inputs = sources()
    kernel = os.uname().release
    bootstrap = Path('/usr/local/libexec/rclpy-zc-gpu/namespace-bootstrap.py')
    if digest(bootstrap) != digest(ROOT / 'hermos_runtime/packaging/system/namespace-bootstrap.py'):
        raise ValueError('namespace bootstrap mismatch')
    kmod = directory / 'kmod-source'
    shutil.copytree(ROOT / 'hermos/hermos_kmod', kmod)
    # The installed kernel headers ship a modpost that can require a newer glibc.
    tool = directory / 'host-tools/modpost'
    tool.parent.mkdir()
    source = Path('/lib/modules') / kernel / 'build/scripts/mod'
    subprocess.run(['gcc-12', '-O2', '-o', tool, *(source / f'{name}.c' for name in
                    ('modpost', 'file2alias', 'sumversion', 'symsearch'))], check=True)
    subprocess.run(['make', '-C', kmod, '-j2', 'CC=gcc-12', 'HOSTCC=gcc-12',
                    'HERMOS_MODULE_NAME=hermos_rclpy', f'MODPOST={tool}'], check=True)
    module = kmod / 'hermos_rclpy.ko'
    info = {name: subprocess.check_output(['modinfo', '-F', name, module], text=True).strip()
            for name in ('name', 'srcversion', 'vermagic', 'devmode')}
    info.update(kernel=kernel, architecture=os.uname().machine, artifacts={})
    validate_module(info)
    files = {'kmod/hermos_rclpy.ko': module,
             'lib/libhermos.so': PREFIX / 'hermoslib/lib/libhermos.so',
             'lib/libhermos_heaphook.so': PREFIX / 'hermoslib/lib/libhermos_heaphook.so',
             'lib/libhermos_ioctl_wrapper.so': PREFIX /
             'hermos_ioctl_wrapper/lib/libhermos_ioctl_wrapper.so'}
    for name, original in files.items():
        target = directory / name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(original, target)
        data = target.read_bytes()
        if data[:4] != b'\x7fELF' or int.from_bytes(data[18:20], 'little') != 183:
            raise ValueError(f'expected an AArch64 ELF file: {name}')
        info['artifacts'][name] = dict(bytes=len(data), sha256=digest(target), elf_machine=183)
    if sources() != inputs:
        raise RuntimeError('production inputs changed during the build')
    (directory / 'source-before.json').write_text(json.dumps(inputs, indent=2) + '\n')
    (directory / 'artifacts.json').write_text(json.dumps(info, indent=2) + '\n')
    verify_bundle(ROOT, directory)


def main():
    """Publish a fresh bundle only after host checks pass. Never load the module."""
    target = ROOT / 'build/hermos/device-arm64'
    if target.exists():
        raise FileExistsError(f'preserve existing device bundle: {target}')
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='device-') as temporary:
        staged = Path(temporary) / 'bundle'
        staged.mkdir()
        package(staged)
        staged.rename(target)
    print(target)


if __name__ == '__main__':
    main()
