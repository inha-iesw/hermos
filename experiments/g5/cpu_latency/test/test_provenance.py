"""Real payload mappings must not be mistaken for loaded executable artifacts."""

import json
import runpy
import shutil
import tarfile

import pytest

from experiments.g5.cpu_latency import provenance
from experiments.g5.evaluation import provenance as evaluation


@pytest.mark.parametrize('legacy_name', ['agnocast', 'herm0s'])
def test_legacy_library_remains_visible_and_fails_new_prefix_validation(tmp_path, monkeypatch, legacy_name):
    legacy = f'/old/install/{legacy_name}lib/lib/lib{legacy_name}.so'
    monkeypatch.setattr(provenance.Path, 'read_text', lambda self:
                        f'1000-2000 r-xp 00000000 00:01 1 {legacy}\n'
                        '2000-3000 r--s 00000000 00:02 2 /dev/shm/hermos@123\n')
    assert provenance.mapped_objects() == [legacy]
    with pytest.raises(RuntimeError, match='non-production'):
        provenance.verify_peer({'loaded_objects': provenance.mapped_objects()},
                               False, prefixes=(tmp_path,))


def test_production_libraries_allow_the_separate_shared_payload_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, 'PREFIX', tmp_path)
    paths = [str(tmp_path / name) for name in (
        '_native.cpython-test.so', '_types.cpython-test.so',
        'libhermos.so', 'libhermos_heaphook.so')]
    provenance.verify_peer({'loaded_objects': paths + ['/dev/shm/hermos@123']}, True)


def test_debug_library_outside_production_prefix_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, 'PREFIX', tmp_path)
    with pytest.raises(RuntimeError, match='non-production'):
        provenance.verify_peer({'loaded_objects': ['/unrelated/libhermos.so']}, True)


def test_dds_peer_rejects_heaphook_even_inside_production_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, 'PREFIX', tmp_path)
    with pytest.raises(RuntimeError, match='DDS.*heaphook'):
        provenance.verify_peer(
            {'loaded_objects': [str(tmp_path / 'libhermos_heaphook.so')]}, False)


@pytest.mark.parametrize('missing', ['_types.cpython-test.so', 'libhermos_heaphook.so'])
def test_hermos_peer_requires_complete_project_library_inventory(tmp_path, monkeypatch, missing):
    monkeypatch.setattr(provenance, 'PREFIX', tmp_path)
    paths = [str(tmp_path / name) for name in (
        '_native.cpython-test.so', '_types.cpython-test.so',
        'libhermos.so', 'libhermos_heaphook.so') if name != missing]
    with pytest.raises(RuntimeError, match='inventory is incomplete'):
        provenance.verify_peer({'loaded_objects': paths}, True)


def test_source_archive_inputs_cover_c_headers_templates_and_cargo_config(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, 'ROOT', tmp_path)
    wanted = ['src/trace.c', 'src/dlpack.h', 'src/version.hpp.in', 'src/.cargo/config.toml']
    for name in wanted + ['src/target/old.c', 'src/__pycache__/old.py']:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('content\n')
    assert set(provenance.hash_sources(['src'])) == set(wanted)


@pytest.fixture
def production_identity(tmp_path, monkeypatch):
    root = provenance.ROOT
    prefix = tmp_path / 'install/hermos/g5/production'
    producers = {
        'backend': 'hermos/src/hermoslib/cmake/generate_source_identity.py',
        'outer': 'hermos_runtime/hermos_runtime/environment/build_manifest.py',
    }
    for relative in producers.values():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, path)
    monkeypatch.setattr(provenance, 'ROOT', tmp_path)
    monkeypatch.setattr(provenance, 'PREFIX', prefix)
    sources = {name: runpy.run_path(str(tmp_path / relative))['source_identity'](
        tmp_path / 'hermos' if name == 'backend' else tmp_path)
        for name, relative in producers.items()}
    artifacts = {}
    for role, package, relative in (
            ('library', 'hermoslib', 'lib/libhermos.so'),
            ('registry', 'rclpy_hermos', 'lib/librclpy_hermos_types.so'),
            ('session', 'rclpy_hermos', 'lib/librclpy_hermos_session.so'),
            ('native', 'rclpy_hermos', 'lib/python/_native.so')):
        path = prefix / package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(role.encode())
        artifacts[role] = dict(package=package, path=relative, sha256=provenance.digest(path))
    backend = prefix / 'hermoslib/share/hermoslib/source-identity.json'
    manifest = prefix / 'hermos_runtime/share/hermos_runtime/cpu-manifest.json'
    backend.parent.mkdir(parents=True)
    manifest.parent.mkdir(parents=True)
    backend.write_text(json.dumps(sources['backend']))
    manifest.write_text(json.dumps(dict(sources=sources, artifacts=artifacts)))
    return sources, backend, manifest


def test_matching_installed_identity_binds_current_sources_and_cpu_artifacts(production_identity):
    sources, _, _ = production_identity
    assert provenance.require_current_sources() == sources


@pytest.mark.parametrize('relative', ['hermos/src/hermoslib/new.cpp', 'rclpy_zc/new.cpp'])
def test_changed_source_rejects_stale_production_install(production_identity, relative):
    path = provenance.ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('changed source\n')
    with pytest.raises(RuntimeError, match='rerun.*production.sh'):
        provenance.require_current_sources()


@pytest.mark.parametrize('index', [1, 2])
def test_missing_build_identity_rejects_production_install(production_identity, index):
    production_identity[index].unlink()
    with pytest.raises(RuntimeError, match='rerun.*production.sh'):
        provenance.require_current_sources()


@pytest.mark.parametrize('component', ['backend', 'outer'])
def test_runtime_manifest_must_match_both_source_identities(production_identity, component):
    _, _, path = production_identity
    value = json.loads(path.read_text())
    value['sources'][component]['tree_sha256'] = '0' * 64
    path.write_text(json.dumps(value))
    with pytest.raises(RuntimeError, match='rerun.*production.sh'):
        provenance.require_current_sources()


def test_current_install_requires_session_in_manifest(production_identity):
    _, _, path = production_identity
    manifest = json.loads(path.read_text())
    del manifest['artifacts']['session']
    path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='session'):
        provenance.require_current_sources()


def test_frozen_pre_session_install_still_requires_exact_inventory(
        production_identity, monkeypatch):
    sources, _, path = production_identity
    manifest = json.loads(path.read_text())
    session = manifest['artifacts'].pop('session')
    prefix = provenance.PREFIX
    (prefix / session['package'] / session['path']).unlink()
    path.write_text(json.dumps(manifest))
    root = provenance.ROOT
    inventory = provenance.hash_artifacts(prefix)
    record = dict(source_sha256={}, build_sources=sources, artifact_sha256=inventory)
    for name in ('provenance.json', 'provenance-end.json'):
        (root / name).write_text(json.dumps(record))
    (root / 'build-inputs.json').write_text('{}')
    with tarfile.open(root / 'sources.tar.gz', 'w:gz'):
        pass
    monkeypatch.setattr(evaluation, 'verify_performance_hook', lambda *args: None)
    args = (root, root, root, prefix, prefix, provenance.hash_artifacts)
    assert evaluation.verify_frozen_cpu(*args)[1] == inventory
    path.write_text('{}')
    with pytest.raises(ValueError, match='frozen installation'):
        evaluation.verify_frozen_cpu(*args)


@pytest.mark.parametrize('role', ['library', 'registry', 'session', 'native'])
def test_modified_installed_binary_rejects_matching_source_manifest(production_identity, role):
    _, _, path = production_identity
    artifact = json.loads(path.read_text())['artifacts'][role]
    (provenance.PREFIX / artifact['package'] / artifact['path']).write_bytes(b'stale binary')
    with pytest.raises(RuntimeError, match='rerun.*production.sh'):
        provenance.require_current_sources()


def test_capture_checks_source_binding_before_accepting_production_inputs(production_identity):
    production_identity[1].unlink()
    with pytest.raises(RuntimeError, match='rerun.*production.sh'):
        provenance.capture()
