"""Scaled pools and their private build recipe retain the original byte bound."""

import json
from pathlib import Path

import pytest

from experiments.g5.cpu_latency.provenance import digest
from experiments.g5.gpu_fanout.native.mapping import expand
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.native.run import verify_counters
from experiments.g5.gpu_fanout.run import arguments, protocol


def test_only_cache_entry_count_can_change(tmp_path):
    code = expand.expanded_header()
    header = tmp_path / expand.RELATIVE
    header.parent.mkdir(parents=True)
    manifest = tmp_path / 'artifacts.json'
    manifest.write_text('{}')
    header.write_text(expand.HEADER.read_text())
    assert expand.verified_slots(tmp_path) == 8
    header.write_text(code)
    with pytest.raises(ValueError, match='recipe'):
        expand.verified_slots(tmp_path)
    manifest.write_text(json.dumps(dict(expansion=digest(Path(expand.__file__)))))
    assert expand.verified_slots(tmp_path) == 32
    header.write_text(code.replace('512u << 20', '1024u << 20'))
    with pytest.raises(ValueError, match='unrecognized'):
        expand.verified_slots(tmp_path)


def test_larger_pool_is_explicit_and_keeps_all_arms_matched():
    settings = protocol(size=4 << 20, pool_blocks=32, repeats=1, rates=(300,))
    cases = matrix(settings | dict(arms=['A', 'C11'], capacity=True))
    assert all(case['blocks'] == 32 and case['max_reads'] == 8 for case in cases)
    case = cases[1]
    stats = dict(native_snapshots=64, cache_enabled=True, cache_hits=32, cache_misses=32,
                 cache_entries=32, cache_bytes=128 << 20, cache_bypasses=0, event_reopens=32)
    verify_counters(case, stats, 64)
    with pytest.raises(ValueError):
        verify_counters(dict(case, blocks=8), stats, 64)


@pytest.mark.parametrize('size,pool', [(32, 32), (64, 16), (4, 0), (4, 33), (4, 16.0)])
def test_pool_cannot_exceed_resident_budget(size, pool):
    with pytest.raises(ValueError):
        protocol(size=size << 20, pool_blocks=pool)


@pytest.mark.parametrize('depth', [4, 8])
def test_paired_history_depth_changes_neither_pool_nor_admission(monkeypatch, tmp_path, depth):
    monkeypatch.delenv('LD_PRELOAD', raising=False)
    monkeypatch.setattr('sys.argv', [
        'fanout', '--output', str(tmp_path / 'unused'), '--build-id', '06', '--arms', 'A', 'C11',
        '--rates', '280', '--size', str(4 << 20), '--subscribers', '8', '--pool-blocks', '32',
        '--repeats', '1', '--capacity', '--history-depth', str(depth)])
    _, settings = arguments(experimental=True)
    a, c = matrix(settings)
    assert a['depth'] == c['depth'] == depth
    assert a['max_reads'] == c['max_reads'] == 8
    assert a['blocks'] == c['blocks'] == 32
    assert protocol()['depth'] == 4


@pytest.mark.parametrize('depth', [0, 16, 4.0, True])
def test_unqualified_history_depth_rejected(depth):
    with pytest.raises(ValueError, match='history depth'):
        protocol(history_depth=depth)
