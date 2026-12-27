"""Cross-check optional subscriber stage clocks against actual, validated GPU receipts."""

import json

from experiments.g5.gpu_latency.costs.analysis import summarize


def receiver_costs(case, sidecar, receipts):
    """Require one nested export and one synchronized completion per actual receipt."""
    if (sidecar.get('version') != 1 or sidecar.get('config') != case or
            sidecar.get('role') != 'subscriber' or sidecar.get('timing_diagnostics') is not True
            or sidecar.get('headline_eligible') is not False or
            [item['sequence'] for item in sidecar['samples']] != [row[0] for row in receipts]):
        raise ValueError('cost identity or sequence differs from peer receipts')
    stages = {'descriptor_decode', 'map', 'tensor_export_total', 'gpu_completion_wait'}
    for item, (_, entered, done) in zip(sidecar['samples'], receipts):
        events = item['events']
        if (len(events) != len(stages) or {e['stage'] for e in events} != stages or
                any(e['failed'] or not entered <= e['started_ns'] <= e['finished_ns'] <= done
                    for e in events)):
            raise ValueError('missing, failed or misplaced receiver stage')
    result = summarize(sidecar['samples'], warmup=case['warmup'], samples=case['samples'])
    if result['exclusive_export_unavailable_samples']:
        raise ValueError('invalid nested export timings')
    return result


def load_costs(path, case, readers):
    return [receiver_costs(case, json.loads((path / f'subscriber-{i}-costs.json').read_text()),
                           reader['samples']) for i, reader in enumerate(readers, 1)]
