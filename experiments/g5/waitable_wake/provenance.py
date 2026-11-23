"""Freeze M18-only Python variants over identical, previously verified Release binaries."""

import json
from pathlib import Path
import shutil

from experiments.g5.cpu_latency.provenance import digest, hash_sources, require_release
from experiments.g5.evaluation.provenance import verify_bundle as verify_recorded_bundle

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / 'build/hermos/g5/waitable-wake-01'
INSTALL = ROOT / 'install/hermos/g5/waitable-wake-01'
CPU = ROOT / 'install/hermos/g5/pynitros-registry-01/cpu'
REFERENCE = ROOT / 'log/hermos/g5/mq-identity-full-01/repeat-1-after/results'
OLD_BUNDLE = ROOT / 'build/hermos/g5/mq-identity-01/after/bundle'
FIX = ROOT / 'log/hermos/review-fixes/m18-wake-01'
SOURCE = 'rclpy_zc/rclpy_hermos/subscription/waitable.py'
PACKAGE = Path('rclpy_hermos/local/lib/python3.10/dist-packages/rclpy_hermos')


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def files_under(path):
    return {str(p.relative_to(path)): digest(p) for p in sorted(path.rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'}


def verify_bundle(bundle):
    return verify_recorded_bundle(ROOT, bundle)


def prepare():
    reference = json.loads((REFERENCE / 'identity-before.json').read_text())
    if reference != json.loads((REFERENCE / 'identity-after.json').read_text()):
        raise RuntimeError('reference changed during its measurement')
    sources = reference['source_sha256']
    manifest = reference['artifact_manifest']
    baseline_source = FIX / 'before' / SOURCE
    fixed_source = FIX / 'after' / SOURCE
    saved = verify_recorded_bundle(ROOT, OLD_BUNDLE, expected=reference,
        replacements={SOURCE: baseline_source}, archives=(
            ROOT / 'build/hermos/review-fixes/h2-mq-01/sources.tar.gz',
            ROOT / 'log/hermos/g5/pynitros-registry-full-01/results/sources.tar.gz',
            ROOT / 'build/hermos/g5/mq-identity-01/scenario-sources.tar.gz'))
    fixed = json.loads((FIX / 'summary.json').read_text())['source_sha256'][SOURCE]
    if digest(fixed_source) != fixed:
        raise RuntimeError('archived waitable differs from tested M18 fix')
    if digest(CPU / PACKAGE / 'subscription/waitable.py') != sources[SOURCE]:
        raise RuntimeError('installed baseline differs from pre-M18 snapshot')
    for package in ('hermoslib', 'rclpy_hermos', 'g5_benchmark_msgs', 'g5_benchmark_adapters'):
        require_release(ROOT / 'build/hermos/g5/pynitros-registry-01/cpu' /
                        package / 'CMakeCache.txt')

    BUILD.mkdir(parents=True, exist_ok=False)
    INSTALL.mkdir(parents=True, exist_ok=False)
    baseline = files_under(CPU)
    copies = {}
    for arm in ('before', 'after'):
        prefix = INSTALL / arm
        shutil.copytree(CPU, prefix, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        if files_under(prefix) != baseline:
            raise RuntimeError('CPU copy differs from frozen Release install')
        if arm == 'after':
            shutil.copy2(fixed_source, prefix / PACKAGE / 'subscription/waitable.py')
        copies[arm] = files_under(prefix)
    differences = [name for name in baseline if copies['before'][name] != copies['after'][name]]
    if differences != [str(PACKAGE / 'subscription/waitable.py')]:
        raise RuntimeError('arms differ beyond M18: ' + repr(differences))
    evidence = dict(reference=str(REFERENCE), reused_kernel=str(OLD_BUNDLE),
                    reused_cpu=str(CPU), arm_files=copies, differences=differences,
                    note='Historical compiled-source manifests retained; only interpreted Python changed')
    save(BUILD / 'inputs.json', evidence)

    # Bind actual arm files as well as the unchanged historical source evidence.
    bindings = saved['source_sha256']
    for path in (FIX / 'before' / SOURCE, FIX / 'after' / SOURCE,
                 FIX / 'summary.json', BUILD / 'inputs.json',
                 REFERENCE / 'identity-before.json', REFERENCE / 'identity-after.json'):
        bindings[str(path.relative_to(ROOT))] = digest(path)
    bindings.update(hash_sources(('experiments/g5/waitable_wake',
                                  'experiments/g5/evaluation')))
    for arm, files in copies.items():
        for name, expected in files.items():
            bindings[str((INSTALL / arm / name).relative_to(ROOT))] = expected
    bundle = BUILD / 'bundle'
    bundle.mkdir()
    for name in manifest['artifacts']:
        target = bundle / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OLD_BUNDLE / name, target)
    save(bundle / 'source-before.json', bindings)
    save(bundle / 'artifacts.json', manifest)
    save(bundle / 'build-evidence.json', evidence)
    verify_bundle(bundle)
    print(f'Bound {len(bindings)} inputs; {len(baseline)} files per arm; only {differences[0]} differs')


if __name__ == '__main__':
    prepare()
