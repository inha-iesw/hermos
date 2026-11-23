"""Reuse one frozen cache installation without weakening current-source checks."""

import json

from experiments.g5.evaluation.provenance import verify_frozen_cpu
from experiments.g5.evaluation.provenance import verify_archive as verify_archive
from experiments.g5.pynitros_comparison import provenance as current


BASELINE = current.ROOT / 'log/hermos/g5/pynitros-subscriber-affinity-full-01/results'


def frozen_baseline():
    """Bind the old install to its old sources, never to today's product source."""
    root = current.ROOT
    build, install, _ = current.variant_paths('import-cache')
    before, _, legacy_inputs = verify_frozen_cpu(root, BASELINE, build, install, install / 'cpu',
                                                 current.hash_artifacts)
    if (before['hermos_variant'] != 'import-cache' or
            before['import_cache_capacity'] != 64 or
            before['import_cache_patch_sha256'] != current.require_cache_patch()):
        raise ValueError('baseline is not the approved cache64 build')
    bundle = build / 'bundle/artifacts.json'
    if current.digest(bundle) != before['kernel_bundle_sha256']:
        raise ValueError('baseline bundle identity changed')
    references = [BASELINE / name for name in
                  ('provenance.json', 'provenance-end.json', 'sources.tar.gz')]
    references += [build / 'build-inputs.json', bundle]
    return dict(source_sha256=before['source_sha256'],
                artifact_sha256=before['artifact_sha256'], build_sources=before['build_sources'],
                reference_sha256=legacy_inputs | {str(path.relative_to(root)): current.digest(path)
                                                  for path in references})


def capture():
    """Use the fresh candidate device bundle and independently verify both installs."""
    if current.VARIANT != 'publisher-batch':
        raise RuntimeError('batch matrix supervisor requires the publisher-batch environment')
    identity = current.capture()
    baseline = frozen_baseline()
    old_build, old_install, _ = current.variant_paths('import-cache')
    old_inputs = json.loads((old_build / 'build-inputs.json').read_text())
    new_inputs = current.check_build_inputs()
    for name in current.kernel_sources():
        if old_inputs[name] != new_inputs[name]:
            raise ValueError('baseline/candidate kernel inputs differ')
    old_bundle = json.loads((old_build / 'bundle/artifacts.json').read_text())
    new_bundle = json.loads((current.BUILD / 'bundle/artifacts.json').read_text())
    for field in ('kernel', 'architecture', 'srcversion', 'devmode'):
        if old_bundle[field] != new_bundle[field]:
            raise ValueError(f'baseline/candidate kernel identity differs: {field}')
    # Source copies may have different build prefixes; their relative bytes must match.
    def inventory(directory):
        return {str(path.relative_to(directory)): current.digest(path)
                for path in directory.rglob('*') if path.is_file() and
                '__pycache__' not in path.parts and path.suffix != '.pyc'}
    for suffix in ('core-source/ros2_cuda_ipc/ros2_cuda_ipc_core',
                   'core-source/ros2_cuda_ipc/ros2_cuda_ipc_msgs'):
        if inventory(old_build / suffix) != inventory(current.BUILD / suffix):
            raise ValueError('baseline/candidate CUDA IPC core sources differ')
    for suffix in ('python', 'upstream'):
        if inventory(old_install / suffix) != inventory(current.INSTALL / suffix):
            raise ValueError('baseline/candidate competitor installations differ')
    identity['baseline_build_reference'] = baseline
    identity['batch_install_prefixes'] = dict(baseline=str(old_install),
                                              candidate=str(current.INSTALL),
                                              pynitros=str(current.INSTALL))
    identity['source_sha256'].update(baseline['reference_sha256'])
    identity['artifact_sha256'].update(baseline['artifact_sha256'])
    return identity
