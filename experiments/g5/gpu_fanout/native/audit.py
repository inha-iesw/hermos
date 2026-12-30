"""Replay a completed payload fanout stage without importing ROS or using the GPU."""

import argparse
import json
from pathlib import Path
import re

from experiments.g5.evaluation.provenance import verify_archive
from experiments.g5.harness import verify_teardown
from ..analysis import analyze_fanout, paired_effects
from ..diagnostics.close import check_close
from ..run import matrix as baseline_matrix, validate_record
from .build import roots
from .matrix import comparisons, matrix
from .run import validate_receiver


def check_session(session, complete):
    """Loss remains a failed performance comparison even when all peers exited normally."""
    expected = 0 if complete else 2
    if (session.get('test_exit_code') != expected or session.get('runner_exit_code') != expected or
            session.get('rmmod_exit_code') != 0 or not all(session.get(field) is True for field in (
                'preexisting_sockets_preserved', 'metadata_preserved', 'preexisting_module_preserved',
                'owned_module_unloaded')) or not session.get('cuda_shm_before') or
            session['cuda_shm_before'] != session.get('cuda_shm_after')):
        raise ValueError('unexpected device runner verdict or cleanup state')


def expected_cases(settings, cases):
    """Only the supervisor PID embedded in the ROS topic varies on replay."""
    def normalized(case):
        return dict(case, topic=re.sub(r'^/g5/p[0-9]+/', '/g5/p/', case['topic']))

    generate = matrix if 'build_id' in settings else baseline_matrix
    if list(map(normalized, generate(settings))) != list(map(normalized, cases)):
        raise ValueError('planned matrix and recorded conditions differ')


def check_peers(case, peers):
    """Reject a repeated peer report even when all payload IDs happen to match."""
    ids = [peer.get('pid') for peer in peers]
    if ([peer.get('role') for peer in peers] != ['publisher'] + ['subscriber'] * case['subscribers']
            or any(type(pid) is not int or pid <= 0 for pid in ids) or len(set(ids)) != len(ids)
            or any(peer.get('resource_diagnostics') is not case['resource_diagnostics'] for peer in peers)):
        raise ValueError('unexpected process identity or instrumentation')


def _read(path):
    return json.loads(path.read_text())


def _case(path, case, install):
    if _read(path / 'config.json') != case:
        raise ValueError(f'case config changed in {path}')
    n = case['subscribers']
    if case.get('serial_close'):
        check_close(path, ['publisher', *(f'subscriber-{i}' for i in range(1, n + 1))])
    publisher = _read(path / 'publisher.json')
    readers = [_read(path / f'subscriber-{index}.json') for index in range(1, n + 1)]
    check_peers(case, [publisher, *readers])
    if case.get('nsys_trace'):
        from ..diagnostics.trace import verify_trace
        verify_trace(path, [publisher, *readers])
    else:
        verify_teardown(_read(path / 'teardown.json'), n + 1)
    validate_record(publisher, case)
    for reader in readers:
        if install:
            validate_receiver(reader, case, install=install)
        else:
            validate_record(reader, case)
    result = analyze_fanout(case, publisher, readers)
    if case.get('timing_diagnostics'):
        from .costs import load_costs
        result['receiver_costs'] = load_costs(path, case, readers)
    if result != _read(path / 'analysis.json'):
        raise ValueError(f'analysis does not match peer records in {path}')
    return result


def _local(output, settings, cases):
    from ..diagnostics.analysis import summarize
    from ..diagnostics.run import cases as generate

    if cases != list(generate(settings)):
        raise ValueError('local control matrix changed')
    results = []
    observations = 0
    for case in cases:
        path = output / case['name']
        peers = [_read(path / f'reader-{i}.json') for i in range(case['readers'])]
        result = summarize(case, peers)
        if any(peer['case'] != case for peer in peers) or result != _read(path / 'analysis.json'):
            raise ValueError(f'inconsistent local observations in {path}')
        observations += case['readers'] * case['samples']
        results.append(dict(case=case, **result))
    if _read(output / 'summary.json') != dict(protocol=settings, results=results):
        raise ValueError('local timing summary cannot be reproduced')
    return dict(cases=len(cases), reader_observations=observations)


def audit(stage):
    """Check the archived source, peer identities, timing summaries and loss-aware comparisons."""
    output = stage / 'results'
    before = _read(output / 'provenance.json')
    if before != _read(output / 'provenance-end.json'):
        raise ValueError('provenance changed')
    verify_archive(output / 'sources.tar.gz', before['source_sha256'])
    plan = _read(output / 'protocol.json')
    settings, cases = plan['protocol'], plan['cases']
    if settings.get('scope') == 'local CUDA diagnostic, no transport':
        check_session(_read(stage / 'device-session.json'), True)
        return _local(output, settings, cases)
    expected_cases(settings, cases)
    install = roots(settings['build_id'])[1] if 'build_id' in settings else None
    results = [_case(output / case['name'], case, install) for case in cases]
    complete = all(r['complete'] for r in results)
    check_session(_read(stage / 'device-session.json'), complete)
    effects = (comparisons if install else paired_effects)(results)
    if (effects != _read(output / 'comparisons.json') or _read(output / 'summary.json') !=
            dict(protocol=settings, results=results, all_messages_received=complete)):
        raise ValueError('recorded summary or comparisons cannot be reproduced')
    counts = dict(cases=len(results), expected=sum(row['expected_receipts'] for row in results),
                  lost=sum(row['lost'] for row in results), groups=len(effects))
    if install:
        counts['valid_factorial'] = sum(item['factorial_valid'] for item in effects)
        counts['valid_vanilla_vs_C11'] = sum('C11' in item['vanilla_speedup'] for item in effects)
    else:
        counts['valid_vanilla_vs_production'] = sum(item['valid'] for item in effects)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stages', nargs='+', type=Path)
    for stage in parser.parse_args().stages:
        print(stage.name, json.dumps(audit(stage)))


if __name__ == '__main__':
    main()
