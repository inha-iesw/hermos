"""Reject competitor code from an old install or modified after observation."""

import pytest

from experiments.g5.pynitros_comparison import provenance


def competitor(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, 'INSTALL', tmp_path)
    modules = {}
    for name in ('isaac_ros_pynitros', 'isaac_ros_nitros_bridge_interfaces', 'posix_ipc'):
        path = tmp_path / 'python' / name / '__init__.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        modules[str(path)] = provenance.digest(path)
    case = dict(transport='pynitros')
    return dict(config=case, loaded_objects=[], competitor_modules=modules), case


def test_competitor_may_have_no_hermos_objects(tmp_path, monkeypatch):
    record, case = competitor(tmp_path, monkeypatch)
    provenance.verify_record(record, case)


def test_competitor_cannot_load_old_python_copy(tmp_path, monkeypatch):
    record, case = competitor(tmp_path, monkeypatch)
    outside = tmp_path.parent / 'old-pynitros.py'
    outside.write_text('old')
    del record['competitor_modules'][str(tmp_path / 'python/isaac_ros_pynitros/__init__.py')]
    record['competitor_modules'][str(outside)] = provenance.digest(outside)
    with pytest.raises(RuntimeError, match='competitor'):
        provenance.verify_record(record, case)


def test_competitor_source_changed_after_load_is_rejected(tmp_path, monkeypatch):
    record, case = competitor(tmp_path, monkeypatch)
    (tmp_path / 'python/isaac_ros_pynitros/__init__.py').write_text('changed')
    with pytest.raises(RuntimeError, match='competitor'):
        provenance.verify_record(record, case)


def test_competitor_requires_the_runtime_inventory(tmp_path, monkeypatch):
    record, case = competitor(tmp_path, monkeypatch)
    del record['competitor_modules'][str(tmp_path / 'python/posix_ipc/__init__.py')]
    with pytest.raises(RuntimeError, match='competitor'):
        provenance.verify_record(record, case)


def test_competitor_cannot_load_hermos_heaphook(tmp_path, monkeypatch):
    record, case = competitor(tmp_path, monkeypatch)
    record['loaded_objects'] = [str(tmp_path / 'python/libhermos_heaphook.so')]
    with pytest.raises(RuntimeError, match='heaphook'):
        provenance.verify_record(record, case)


def test_cache_variant_uses_separate_artifact_paths():
    strict = provenance.variant_paths('strict')
    cache = provenance.variant_paths('import-cache')
    assert strict[0].name == strict[1].name == 'pynitros-comparison-01'
    assert cache[0].name == cache[1].name == 'pynitros-cache-01'
    assert cache[2].name == 'pynitros-cache-build-01'
    assert all(before != after for before, after in zip(strict, cache))


def test_unknown_variant_fails_before_build():
    with pytest.raises(ValueError, match='variant'):
        provenance.variant_paths('cache-typo')


def test_batch_variant_preserves_both_previous_installs(monkeypatch):
    paths = provenance.variant_paths('publisher-batch')
    assert paths[0].name == paths[1].name == 'pynitros-publisher-batch-01'
    for variant in ('strict', 'import-cache'):
        assert all(before != after for before, after in zip(provenance.variant_paths(variant), paths))
    monkeypatch.setenv('ROS2_CUDA_IPC_IMPORT_CACHE', '64')
    assert provenance.cache_capacity('publisher-batch') == 64


def test_modified_cache_patch_is_rejected(tmp_path):
    path = tmp_path / 'changed.patch'
    path.write_text('different implementation')
    with pytest.raises(RuntimeError, match='cache patch'):
        provenance.require_cache_patch(path)


def test_cache_variant_requires_the_agreed_capacity(monkeypatch):
    monkeypatch.setenv('ROS2_CUDA_IPC_IMPORT_CACHE', '16')
    with pytest.raises(RuntimeError, match='64'):
        provenance.cache_capacity('import-cache')
    monkeypatch.setenv('ROS2_CUDA_IPC_IMPORT_CACHE', '64')
    assert provenance.cache_capacity('import-cache') == 64


def test_strict_variant_rejects_inherited_cache_setting(monkeypatch):
    monkeypatch.setenv('ROS2_CUDA_IPC_IMPORT_CACHE', '64')
    with pytest.raises(RuntimeError, match='strict'):
        provenance.cache_capacity('strict')
    monkeypatch.delenv('ROS2_CUDA_IPC_IMPORT_CACHE')
    assert provenance.cache_capacity('strict') == 0
