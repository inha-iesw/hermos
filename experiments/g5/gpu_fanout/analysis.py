"""Per-branch delivery and same-ID completion, with loss-aware paired effects."""

import json
from statistics import quantiles

from experiments.g5.cpu_latency.analysis import _distribution
from experiments.g5.evaluation.analysis import evaluate
from experiments.g5.evaluation.external import audit_case
from experiments.g5.gpu_latency.costs.readiness import readiness_by_id


def timing(values):
    """Use G5 linear percentiles, including p95 for the native comparisons."""
    result = _distribution(values)
    if result:
        result['p95'] = quantiles(values, n=100, method='inclusive')[94] if len(values) > 1 else values[0]
    return result


def analyze_fanout(case, publisher, subscribers):
    """Keep receipt gaps and cadence alongside the all-subscriber completion audit."""
    if len(subscribers) != case['subscribers']:
        raise ValueError('reader count differs from the case')
    settings = {key: case[key] for key in ('warmup', 'samples', 'period_ns')}
    result = audit_case(publisher, subscribers, **settings)
    ready = case.get('ready_diagnostics', False)
    if 'gpu_ready_ns' in publisher or any(('gpu_ready_ns' in sub) != ready for sub in subscribers):
        raise ValueError('unexpected readiness instrumentation')
    result.update(completion_stages(publisher, subscribers, result['all_subscribers_received_ids'],
                                    observe_ready=ready))
    per_subscriber = [evaluate(publisher, subscriber, **settings) for subscriber in subscribers]
    for existing, evaluated in zip(result['per_subscriber'], per_subscriber):
        existing.update({key: evaluated[key] for key in (
            'missing_sequences', 'longest_loss_burst', 'reordered_receipts',
            'callback_gap_ns', 'consumer_period_exceedances', 'subscriber_resources')})
    sender = per_subscriber[0]
    result.update({key: sender[key] for key in (
        'sender_gap_ns', 'sender_drift_ns', 'observed_send_hz', 'publisher_resources')})
    result.update(case=case, lost=sum(item['lost'] for item in per_subscriber),
                  expected_receipts=case['samples'] * len(subscribers),
                  latency_scope='conditional on received IDs; loss invalidates paired acceptance',
                  p99_scope=f"exploratory: {case['samples']} scheduled samples; actual receipts may be fewer")
    if case.get('capacity'):
        from .native.capacity import outcome
        result['capacity'] = outcome(result, publisher, subscribers)
    return result


def completion_stages(publisher, subscribers, common, *, observe_ready=False):
    """Join validated rows by ID. A different reader may be first at each boundary."""
    sends = {seq: (start, publish) for seq, start, publish, _ in publisher['samples']}
    arrivals = [{seq: (cb, done) for seq, cb, done in peer['samples']} for peer in subscribers]
    stages = {key: [] for key in ('all_subscribers_completion_ns', 'publish_to_last_callback_ns',
              'publish_to_last_done_ns', 'fill_to_first_callback_ns', 'first_callback_to_first_done_ns',
              'completion_spread_ns', 'adjacent_completion_gap_ns')}
    if observe_ready:
        markers = [readiness_by_id(reader) for reader in subscribers]
        stages.update(all_subscribers_ready_ns=[], ready_spread_ns=[], last_ready_to_last_done_ns=[])
    for seq in common:
        start, publish = sends[seq]
        callbacks, completions = zip(*(reader[seq] for reader in arrivals))
        done = sorted(completions)
        if observe_ready:
            ready = [marker[seq] for marker in markers]
            stages['all_subscribers_ready_ns'].append(max(ready) - start)
            stages['ready_spread_ns'].append(max(ready) - min(ready))
            stages['last_ready_to_last_done_ns'].append(done[-1] - max(ready))
        stages['all_subscribers_completion_ns'].append(done[-1] - start)
        stages['publish_to_last_callback_ns'].append(max(callbacks) - publish)
        stages['publish_to_last_done_ns'].append(done[-1] - publish)
        stages['fill_to_first_callback_ns'].append(min(callbacks) - start)
        stages['first_callback_to_first_done_ns'].append(done[0] - min(callbacks))
        stages['completion_spread_ns'].append(done[-1] - done[0])
        stages['adjacent_completion_gap_ns'].extend(b - a for a, b in zip(done, done[1:]))
    return {key: timing(values) for key, values in stages.items()}


def pair_key(case):
    return tuple(case.get(key) for key in ('size', 'subscribers', 'rate_hz', 'rmw', 'repeat',
                 'period_ns', 'warmup', 'samples', 'depth', 'dtype', 'blocks', 'max_reads',
                 'descriptor_bytes', 'max_retained_bytes', 'resource_diagnostics',
                 'timing_diagnostics', 'ready_diagnostics', 'dds_shm', 'reuse_staging', 'serial_close',
                 'fast_id', 'packed_sum', 'packed_fill', 'blocking', 'capacity', 'nsys_trace',
                 'trace_clocks'))


def matched_rates(results):
    """Require achieved send rates within 1% of the offer and of each other."""
    rates = [result['observed_send_hz'] for result in results]
    target = results[0]['case']['rate_hz']
    return (all(rate is not None and abs(rate - target) <= target * 0.01 for rate in rates)
            and max(rates) <= min(rates) * 1.01)


def paired_effects(results):
    """Compare the same load/repeat, never pool samples or select complete readers."""
    controls = {pair_key(result['case']): result for result in results
                if result['case']['transport'] == 'vanilla'}
    effects = []
    for result in results:
        if result['case']['transport'] != 'hermos':
            continue
        control = controls.get(pair_key(result['case']))
        effect = dict(case=result['case']['name'], baseline=control['case']['name'] if control else None,
                      valid=False)
        if control is None:
            effect['reason'] = 'missing baseline'
        elif result['case'].get('nsys_trace'):
            effect['reason'] = 'Nsight diagnostics are excluded from performance comparisons'
        elif result['case'].get('ready_diagnostics'):
            effect['reason'] = 'readiness diagnostics are excluded from performance comparisons'
        elif result['case'].get('resource_diagnostics'):
            effect['reason'] = 'resource diagnostics are excluded from performance comparisons'
        elif not result['complete'] or not control['complete']:
            effect['reason'] = 'receipt loss; survivor latency is not paired acceptance'
        elif not matched_rates([control, result]):
            effect['reason'] = 'unavailable or mismatched actual sender rate (1% tolerance)'
        else:
            current = result['all_subscribers_completion_ns']
            reference = control['all_subscribers_completion_ns']
            metrics = ('mean', 'p50', 'p95', 'p99')
            if not current or not reference or any(min(reference[k], current[k]) <= 0 for k in metrics):
                effect['reason'] = 'unavailable or zero completion'
            else:
                speedup = {key: reference[key] / current[key] for key in metrics}
                effect.update(valid=True, speedup=speedup,
                              target_ns={key: reference[key] / 50 for key in metrics},
                              exceeds_50x={key: speedup[key] > 50 for key in metrics},
                              **{key + '_change_percent': 100 * (current[key] / reference[key] - 1)
                                 for key in metrics})
        effects.append(effect)
    return effects


def report(results, output, protocol):
    """Persist every condition, including overload/loss and sparse-tail limitations."""
    comparisons = paired_effects(results)
    (output / 'comparisons.json').write_text(json.dumps(comparisons, indent=2) + '\n')
    lines = ['# GPU Python fanout: host staging versus CUDA IPC', '',
             'One publisher and N separate subscriber processes; full uint8 GPU checksum.',
             'Both publishers use a ROS timer. Rates label offered load, not achieved throughput.',
             'Matched pairs require complete receipts and measured rates within 1% of target and each other.',
             f"P99 is exploratory with {protocol['samples']} scheduled samples; actual receipts may be fewer.",
             'All-subscriber latency is conditional on common received IDs. Missing IDs remain failures.',
             'The offered period is a diagnostic budget, not an application deadline.', '',
             '| Case | Received by each subscriber | Aggregate loss % | Worst loss % | Common IDs | All-reader mean / p99 ms | IDs within period | Sender Hz |',
             '|---|---|---:|---:|---:|---:|---:|---:|']
    if protocol.get('dds_shm'):
        from .native.dds import profile
        lines[2:2] = [f'Vanilla uses the optional {profile(protocol)[1] >> 20} MiB Fast DDS SHM profile.', '']
    if protocol.get('reuse_staging'):
        lines[2:2] = ['Vanilla reuses a pageable message array for the full device-to-host copy.', '']
    for result in results:
        timing = result['all_subscribers_completion_ns']
        latency = f"{timing['mean']/1e6:.3f} / {timing['p99']/1e6:.3f}" if timing else 'unavailable'
        rate = f"{result['observed_send_hz']:.3f}" if result['observed_send_hz'] is not None else 'unavailable'
        lines.append(f"| {result['case']['name']} | {result['received']} | "
                     f"{100*result['aggregate_lost_fraction']:.2f} | "
                     f"{100*result['worst_subscriber_lost_fraction']:.2f} | "
                     f"{len(result['all_subscribers_received_ids'])}/{result['case']['samples']} | "
                     f"{latency} | {result['all_subscribers_within_period'] or 0} | "
                     f"{rate} |")
    lines += ['', 'Per-run Vanilla / HERM0S all-reader completion (strict goal > 50×)', '']
    for effect in comparisons:
        value = (', '.join(f"{key} {effect['speedup'][key]:.3f}× "
                           f"(50× budget {effect['target_ns'][key]/1000:.2f} µs)"
                           for key in ('p50', 'p95', 'p99')) if effect['valid']
                 else f"INVALID ({effect['reason']})")
        lines.append(f"- {effect['case']}: {value}")
    lines += ['', 'This host-staging comparison changes the payload path. It is separate from the',
              'G5 same-CUDA-core DDS/HERM0S descriptor comparison. No reclaim-policy variant is used.',
              'Repeated process runs remain separate; no message-level confidence interval is claimed.', '']
    (output / 'report.md').write_text('\n'.join(lines))
