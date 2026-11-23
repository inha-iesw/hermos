"""Regression tests for common G5 source and installation checks."""

import json
import tarfile

import pytest

from experiments.g5.evaluation.provenance import (
    bind_frozen_inputs, digest, verify_build_inputs, verify_bundle, verify_frozen_cpu,
    verify_performance_hook)


def test_legacy_build_inputs_require_exact_bytes_and_reject_new_omissions(tmp_path):
    name = 'phase4_gpu_core_probe/repair/patches/core-lifecycle.patch'
    patch = tmp_path / name
    patch.parent.mkdir(parents=True)
    patch.write_bytes(b'compiled patch')
    inputs = {name: digest(patch)}
    verify_build_inputs(tmp_path, inputs, {})
    patch.write_bytes(b'later patch')
    with pytest.raises(ValueError, match='bound input changed'):
        verify_build_inputs(tmp_path, inputs, {})
    verify_build_inputs(tmp_path, inputs, inputs.copy())
    with pytest.raises(ValueError, match='unarchived compilation input'):
        verify_build_inputs(tmp_path, {'other.patch': digest(patch)}, {})


def test_frozen_bundle_checks_snapshot_and_elf_even_after_live_source_changes(tmp_path):
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    (tmp_path / 'source.py').write_text('new')
    saved = tmp_path / 'snapshot.py'
    saved.write_text('old')
    artifact = bundle / 'lib.so'
    artifact.write_bytes(b'ELF')
    sources = {'source.py': digest(saved)}
    manifest = {'artifacts': {'lib.so': {'bytes': 3, 'sha256': digest(artifact)}}}
    (bundle / 'source-before.json').write_text(json.dumps(sources))
    (bundle / 'artifacts.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='bound input changed'):
        verify_bundle(tmp_path, bundle)
    replacements = {'source.py': saved}
    assert verify_bundle(tmp_path, bundle, replacements=replacements) == dict(
        source_sha256={'snapshot.py': digest(saved)}, artifact_manifest=manifest)
    artifact.write_bytes(b'BAD')
    with pytest.raises(ValueError, match='bound artifact changed'):
        verify_bundle(tmp_path, bundle, replacements=replacements)


def test_historical_source_can_rebind_but_loaded_install_must_match(tmp_path):
    source = tmp_path / 'patches/core.patch'
    source.parent.mkdir()
    source.write_bytes(b'archived')
    compiled = digest(source)
    archive = tmp_path / 'historical.tar.gz'
    with tarfile.open(archive, 'w:gz') as records:
        records.add(source, arcname='patches/core.patch')
        records.add(source, arcname='install/package/code.py')
    source.write_bytes(b'current')
    assert bind_frozen_inputs(tmp_path, {'patches/core.patch': compiled}, archives=(archive,)) == {
        'historical.tar.gz': digest(archive)}
    with pytest.raises(ValueError, match='install/package/code.py'):
        bind_frozen_inputs(tmp_path, {'install/package/code.py': compiled}, archives=(archive,))


def test_frozen_build_manifest_cannot_drop_a_recorded_compilation_input(tmp_path):
    build = tmp_path / 'build'
    build.mkdir()
    inputs = build / 'build-inputs.json'
    inputs.write_text('{"core.patch": "built"}')
    before = {'source_sha256': {'build/build-inputs.json': digest(inputs)}}
    for name in ('provenance.json', 'provenance-end.json'):
        (tmp_path / name).write_text(json.dumps(before))
    with tarfile.open(tmp_path / 'sources.tar.gz', 'w:gz') as archive:
        archive.add(inputs, arcname='build/build-inputs.json')
    inputs.write_text('{}')
    with pytest.raises(ValueError, match='compilation input manifest differs'):
        verify_frozen_cpu(tmp_path, tmp_path, build, tmp_path, tmp_path, dict)


def test_replacement_hook_must_match_its_own_uninstrumented_build(tmp_path, monkeypatch):
    prefix = tmp_path / 'install'
    release = tmp_path / 'release'
    installed = prefix / 'hermoslib/lib/libhermos_heaphook.so'
    installed.parent.mkdir(parents=True)
    fp = release / '.fingerprint/hermos_heaphook-1/lib-hermos_heaphook.json'
    fp.parent.mkdir(parents=True)
    fp.write_text('{"features": "[]"}')
    (release / installed.name).write_bytes(b'production hook')
    installed.write_bytes(b'old hook')
    with pytest.raises(ValueError, match='differs'):
        verify_performance_hook(prefix, release)
    installed.write_bytes(b'production hook')
    monkeypatch.setattr('subprocess.check_output', lambda *args, **kwargs: '')
    assert verify_performance_hook(prefix, release) == {'features': '[]'}
    fp.write_text('{"features": "test"}')
    with pytest.raises(ValueError, match='features'):
        verify_performance_hook(prefix, release)
