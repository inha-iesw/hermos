"""Compare complete same-workload runs without hiding lost readers or repeats."""

import json


def comparisons(results):
    def key(result):
        case = result['case']
        return (*[case[name] for name in ('size', 'subscribers', 'rate_hz', 'repeat')],
                case.get('publisher_cpu'), case.get('subscriber_cpu'))

    baselines = {key(row): row for row in results if row['case']['transport'] == 'pynitros'}
    effects = []
    for row in results:
        if row['case']['transport'] != 'hermos':
            continue
        reference = baselines.get(key(row))
        effect = dict(case=row['case']['name'], valid=False,
                      baseline=reference['case']['name'] if reference else None)
        if reference is None:
            effect['reason'] = 'missing same-workload, same-repeat baseline'
        elif not row['complete'] or not reference['complete']:
            effect['reason'] = 'receipt loss; survivor latency cannot establish paired improvement'
        else:
            current, baseline = (value['all_subscribers_completion_ns']
                                 for value in (row, reference))
            if not current or not baseline or any(baseline[k] <= 0 for k in ('mean', 'p50', 'p99')):
                effect['reason'] = 'unavailable completion distribution'
            else:
                effect.update(valid=True, **{k + '_change_percent':
                              100 * (current[k] / baseline[k] - 1)
                              for k in ('mean', 'p50', 'p99')})
        effects.append(effect)
    return effects


def report(results, output, protocol):
    effects = comparisons(results)
    (output / 'comparisons.json').write_text(json.dumps(effects, indent=2) + '\n')
    lines = ['# HERM0S versus PyNITROS 4.6 (documented compatibility variant)', '',
             'Primary boundary: GPU fill start through synchronized whole-payload checksum.',
             'HERM0S writes its shared pool directly; PyNITROS copies an existing GPU input '
             'to its shared pool. This compares supported application paths, not transport alone.',
             'PyNITROS has per-handle ready-event correction, explicit close without device reset, '
             'callback-error reference cleanup, and build-only message packaging changes.',
             'Both paths use the same uint8 checksum, offered rate, pool count and DDS QoS. '
             'HERM0S reuse grace is 100 ms; PyNITROS keeps its 1 ms default.',
             'PyNITROS callback entry follows import/ready synchronization; HERM0S callback entry '
             'precedes map. Callback latency is not a matched transport metric.',
             f"P99 is exploratory with {protocol['samples']} scheduled samples per run.", '',
             '| Case | Received by each reader | Worst loss % | All-reader mean / p99 ms | '
             'Actual sender Hz |', '|---|---|---:|---:|---:|']
    for row in results:
        timing = row['all_subscribers_completion_ns']
        value = f"{timing['mean']/1e6:.3f} / {timing['p99']/1e6:.3f}" if timing else 'N/A'
        rate = row['observed_send_hz']
        rate_text = f'{rate:.3f}' if rate is not None else 'N/A'
        lines.append(f"| {row['case']['name']} | {row['received']} | "
                     f"{100*row['worst_subscriber_lost_fraction']:.2f} | {value} | "
                     f"{rate_text} |")
    lines += ['', 'Paired changes: positive means HERM0S has additional latency.', '']
    for effect in effects:
        value = (f"mean {effect['mean_change_percent']:+.2f}%, "
                 f"p99 {effect['p99_change_percent']:+.2f}%" if effect['valid'] else
                 f"INVALID ({effect['reason']})")
        lines.append(f"- {effect['case']}: {value}")
    lines += ['', 'Loss and achieved pacing remain part of every result. These runs do not '
              'establish saturation throughput, long-run memory stability or production '
              'workload superiority.', '']
    (output / 'report.md').write_text('\n'.join(lines))
