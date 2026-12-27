"""Stability claims require continuous cache hits and complete boundary observations."""

import pytest

from experiments.g5.gpu_fanout.native.stability import check_reader


def reader():
    case = dict(warmup=4, samples=6, mapping_cache=True, native_rx=True, blocks=2)
    warm = dict(cache_entries=2, cache_bytes=8192, cache_hits=2, cache_misses=2, cache_bypasses=0,
                native_snapshots=4, event_reopens=2, cache_enabled=True)
    final = warm | dict(cache_hits=8, event_reopens=8, native_snapshots=10,
                        peak_owners=1, active_owners=0, pending_owners=0)
    before = dict(VmRSS=5000, Threads=12, fds=30, memory=None)
    return dict(config=case, warmup_snapshot_count=4, warmup_measured_count=0,
                measurement_end_complete=True, measurement_end_snapshot_count=10,
                samples=[[i, 2*i, 2*i+1] for i in range(10)], runtime_after_warmup=warm,
                runtime_measurement_end=final.copy(), runtime_after=final,
                resources_after_warmup=before, resources_measurement_end=before | dict(VmRSS=5120))


def test_fixed_cache_reports_resource_changes_without_inferring_leaks():
    stats = check_reader(reader())
    assert stats['measured_hits'] == 6 and stats['fds_delta'] == 0
    assert stats['rss_delta_kib'] == 120 and stats['pss_delta_kib'] is None


@pytest.mark.parametrize('field,value', [('cache_misses', 3), ('cache_bytes', 16384),
                                         ('event_reopens', 7), ('cache_bypasses', 1)])
def test_extra_mapping_or_missing_event_invalidates_stability(field, value):
    item = reader()
    item['runtime_measurement_end'][field] = value
    with pytest.raises(ValueError):
        check_reader(item)


def test_missing_or_late_warmup_invalidates_stability():
    item = reader()
    item['warmup_measured_count'] = 1
    with pytest.raises(ValueError):
        check_reader(item)
