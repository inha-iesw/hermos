"""Isolated compilation inputs and strict receiver-only variant selection."""

from pathlib import Path
import json

import pytest

from experiments.g5.gpu_fanout.native.build import inputs, prepare, roots
from experiments.g5.gpu_fanout.native.run import receiver_environment, verify_counters


@pytest.mark.parametrize('tag', ['', '../overlap', '/absolute', 'a/b', '..', 'production'])
def test_overlay_stage_is_a_positive_decimal_id(tag):
    with pytest.raises(ValueError):
        roots(tag)


def test_canonical_reconstruction_must_match_the_production_build(tmp_path):
    from experiments.g5.cpu_latency.provenance import digest
    from experiments.g5.gpu_fanout.native.build import check_core

    core = tmp_path / 'repaired'
    core.mkdir()
    source = core / 'memory_importer.cpp'
    source.write_text('original')
    proof = tmp_path / 'canonical.json'
    proof.write_text(json.dumps(dict(source=str(core), patch_sha256='locked',
                                     reconstruction_verified=True,
                                     source_sha256={source.name: digest(source)})))
    check_core(proof, core, 'locked')
    with pytest.raises(ValueError):
        check_core(proof, core, 'different')
    source.write_text('stale')
    with pytest.raises(ValueError):
        check_core(proof, core, 'locked')


def test_overlay_never_reuses_a_build_or_install_directory(tmp_path):
    install = tmp_path / 'install'
    install.mkdir()
    with pytest.raises(FileExistsError):
        prepare(tmp_path / 'build', install)
    assert not (tmp_path / 'build').exists()


def test_native_input_inventory_includes_private_headers_and_patches():
    paths = list(inputs())
    for suffix in ('descriptor/view.hpp', 'descriptor/receive.patch', 'mapping/cache.hpp',
                   'mapping/cache.patch', 'rclpy_zc/src/types/bind_lease_root.cpp',
                   'rclpy_hermos_gpu/src/runtime/bindings.cpp'):
        assert any(name.endswith(suffix) for name in paths)


def test_environment_only_overlays_receivers_in_the_four_experimental_arms(tmp_path, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', '/baseline')
    for arm in ('A', 'B'):
        assert receiver_environment({'arm': arm}, tmp_path) == {}
    for arm in ('C00', 'C10', 'C01', 'C11'):
        case = dict(arm=arm, native_rx=arm[1] == '1', mapping_cache=arm[2] == '1')
        values = receiver_environment(case, tmp_path)
        assert values['HERMOS_G5_NATIVE_RX'] == arm[1]
        assert values['HERMOS_G5_VMM_CACHE'] == arm[2]
        assert Path(values['PYTHONPATH'].split(':')[0]).is_relative_to(tmp_path)
        assert values['PYTHONPATH'].endswith(':/baseline')
        assert 'LD_PRELOAD' not in values


def test_counters_bind_snapshots_and_ready_events_to_actual_receipts():
    case = dict(native_rx=True, mapping_cache=True)
    stats = dict(native_snapshots=12, cache_enabled=True, cache_hits=4, cache_misses=8,
                 cache_entries=8, cache_bytes=8 << 20, cache_bypasses=0, event_reopens=4)
    verify_counters(case, stats, 12)
    for key, value in [('native_snapshots', 0), ('cache_enabled', False), ('cache_hits', 3),
                       ('cache_entries', 9), ('cache_bytes', (512 << 20) + 1),
                       ('event_reopens', 3), ('cache_bypasses', 1)]:
        with pytest.raises(ValueError):
            verify_counters(case, stats | {key: value}, 12)


def test_disabled_cache_never_silently_reuses_a_mapping():
    case = dict(native_rx=False, mapping_cache=False)
    stats = dict(native_snapshots=0, cache_enabled=False, cache_hits=0, cache_misses=0,
                 cache_entries=0, cache_bytes=0, cache_bypasses=0, event_reopens=0)
    verify_counters(case, stats, 12)
    with pytest.raises(ValueError):
        verify_counters(case, stats | {'cache_hits': 1}, 12)
