"""Bind H1's candidate to current sources and its baseline to the frozen batch build."""

import json

from experiments.g5.pynitros_comparison import provenance as current
from experiments.g5.evaluation.provenance import verify_frozen_cpu


REFERENCE = current.ROOT / 'log/hermos/g5/pynitros-publisher-batch-full-01/results'
CHANGED = {
    'hermos/src/hermoslib/src/internal/type_registry_writer.cpp',
    'hermos/src/hermoslib/include/hermos/internal/type_registry_writer.hpp',
    'hermos/src/hermoslib/include/hermos/hermos_utils.hpp',
    'hermos/src/hermoslib/CMakeLists.txt',
    'hermos/src/hermoslib/test/unit/test_type_registry_writer.cpp',
}


def capture():
    if current.VARIANT != 'registry':
        raise ValueError('registry comparison requires the registry candidate environment')
    identity = current.capture()
    old_build, old_install, _ = current.variant_paths('publisher-batch')
    before, expected, legacy_inputs = verify_frozen_cpu(current.ROOT, REFERENCE, old_build,
        old_install, old_install / 'cpu', current.hash_artifacts)
    if (before['hermos_variant'] != 'publisher-batch' or
            before['import_cache_capacity'] != 64 or
            before['import_cache_patch_sha256'] != current.require_cache_patch()):
        raise ValueError('baseline must be the frozen batched cache64 build')
    if current.digest(old_build / 'bundle/artifacts.json') != before['kernel_bundle_sha256']:
        raise ValueError('baseline kernel bundle changed')
    old_inputs = json.loads((old_build / 'build-inputs.json').read_text())
    new_inputs = current.check_build_inputs()
    changes, matched = {}, set()
    old_prefix, new_prefix = (str(p.relative_to(current.ROOT)) for p in (old_build, current.BUILD))
    for name, sha in old_inputs.items():
        target = new_prefix + name[len(old_prefix):] if name.startswith(old_prefix + '/') else name
        matched.add(target)
        if new_inputs.get(target) != sha:
            if name not in CHANGED:
                raise ValueError(f'unexpected product difference: {name}')
            changes[name] = dict(before=sha, after=new_inputs[target])
    added = {name: sha for name, sha in new_inputs.items() if name not in matched}
    if any(not name.startswith('hermos/src/hermoslib/test/registry/') for name in added):
        raise ValueError(f'unexpected added build input: {added}')
    for field in ('kernel', 'architecture', 'srcversion', 'devmode'):
        old = json.loads((old_build / 'bundle/artifacts.json').read_text())
        new = json.loads((current.BUILD / 'bundle/artifacts.json').read_text())
        if old[field] != new[field]:
            raise ValueError(f'kernel identity differs: {field}')
    references = [REFERENCE / name for name in
                  ('provenance.json', 'provenance-end.json', 'sources.tar.gz')]
    references += [old_build / 'build-inputs.json', old_build / 'bundle/artifacts.json']
    identity['source_sha256'].update({str(path.relative_to(current.ROOT)): current.digest(path)
                                      for path in references})
    identity['artifact_sha256'].update(expected)
    identity['source_sha256'].update(legacy_inputs)
    identity['baseline_build_reference'] = dict(build_sources=before['build_sources'],
                                                source_sha256=before['source_sha256'])
    identity['registry_build_changes'] = dict(changed=changes, added=added)
    identity['registry_install_prefixes'] = dict(before=str(old_install), after=str(current.INSTALL))
    return identity
