"""Replay stationary mapping-cache runs after normal transport and teardown audit."""

import argparse
import json
from pathlib import Path

from .audit import audit
from .run import verify_counters


def check_reader(record):
    """Require a fully populated cache, one ready event per hit and no new mappings."""
    case = record['config']
    warmup, samples = case['warmup'], case['samples']
    total = warmup + samples
    if (not case['mapping_cache'] or record.get('warmup_snapshot_count') != warmup or
            record.get('warmup_measured_count') != 0 or record.get('measurement_end_complete') is not True or
            record.get('measurement_end_snapshot_count') != total or
            [row[0] for row in record['samples']] != list(range(total))):
        raise ValueError('cache replay requires ordered complete warmup and measurement windows')
    initial = record['runtime_after_warmup']
    for key, receipts in (('after_warmup', warmup), ('measurement_end', total), ('after', total)):
        counters = record['runtime_' + key]
        verify_counters(case, counters, receipts)
        if (counters['cache_misses'] != case['blocks'] or counters['cache_bypasses'] or
                counters['cache_bytes'] != initial['cache_bytes']):
            raise ValueError('cache not steady across measured window')
    final = record['runtime_after']
    if final['active_owners'] or final['pending_owners']:
        raise ValueError('reader did not settle')
    start, end = record['resources_after_warmup'], record['resources_measurement_end']
    pss = None
    if start['memory'] and end['memory']:
        pss = (end['memory']['smaps']['process']['pss_kib'] -
               start['memory']['smaps']['process']['pss_kib'])
    return dict(measured_hits=final['cache_hits'] - initial['cache_hits'],
                cache_bytes=final['cache_bytes'], peak_owners=final['peak_owners'],
                fds_delta=end['fds'] - start['fds'], thread_delta=end['Threads'] - start['Threads'],
                rss_delta_kib=end['VmRSS'] - start['VmRSS'], pss_delta_kib=pss)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stages', nargs='+', type=Path)
    for stage in parser.parse_args().stages:
        audit(stage)
        root = stage / 'results'
        cases = json.loads((root / 'protocol.json').read_text())['cases']
        selected = [case for case in cases if case.get('mapping_cache')]
        if not selected:
            parser.error('no mapping cache case in this stage')
        for case in selected:
            path = root / case['name']
            readers = [check_reader(json.loads((path / f'subscriber-{i}.json').read_text()))
                       for i in range(1, case['subscribers'] + 1)]
            bounds = {}
            for key in readers[0]:
                values = [reader[key] for reader in readers]
                bounds[key] = [min(values), max(values)] if None not in values else None
            print(json.dumps(dict(stage=stage.name, case=case['name'], reader_ranges=bounds)))


if __name__ == '__main__':
    main()
