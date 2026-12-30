"""Balanced receiver-only experiment over the matched G5 payload comparison."""

from ..analysis import matched_rates, pair_key
from ..run import matrix as baseline_matrix


# Four-period Williams design. Each ordered pair occurs once per four repeats.
ROWS = (('C00', 'C10', 'C11', 'C01'), ('C10', 'C01', 'C00', 'C11'),
        ('C01', 'C11', 'C10', 'C00'), ('C11', 'C00', 'C01', 'C10'))
QUANTILES = ('p50', 'p95', 'p99')


def matrix(settings):
    """Keep the original receiver factorial fixed. W and D are a separate publisher pair."""
    pairs = baseline_matrix(settings)
    if settings.get('nsys_trace') and not (settings.get('packed_fill') and settings.get('packed_sum')):
        raise ValueError('Nsight diagnostics require both packed kernels')
    selected = settings.get('arms')
    if selected is not None and (not selected or len(set(selected)) != len(selected) or
                                 set(selected) - {'A', 'B', 'W', 'D', *ROWS[0]}):
        raise ValueError('expected unique, known follow-up arms')
    compiled = bool(settings.get('packed_sum') or settings.get('packed_fill') or
                    {'W', 'D'}.intersection(selected or []))
    if compiled != bool(settings.get('fast_id')):
        raise ValueError('supply --fast-id exactly for W, D or a compiled CUDA workload')
    if selected and settings.get('timing_diagnostics') and 'A' in selected:
        raise ValueError('timing diagnostics require HERM0S arms')
    result = []
    for first, second in zip(pairs[::2], pairs[1::2]):
        pair = {item['transport']: item for item in (first, second)}
        repeat = first['repeat']
        row = ROWS[(repeat - 1) % len(ROWS)]
        order = ('A', 'B', *row) if repeat % 2 else (*row, 'B', 'A')
        if selected:
            order = selected if repeat % 2 else selected[::-1]
        for arm in order:
            if settings.get('timing_diagnostics') and arm == 'A':
                continue
            base = pair['vanilla' if arm == 'A' else 'hermos']
            base = base | {key: settings[key] for key in (
                           'serial_close', 'fast_id', 'packed_sum', 'packed_fill', 'blocking', 'capacity')
                           if settings.get(key)}
            if settings.get('timing_diagnostics'):
                base = dict(base, timing_diagnostics=True, headline_eligible=False)
            if settings.get('ready_diagnostics'):
                base = dict(base, ready_diagnostics=True, headline_eligible=False)
            if settings.get('nsys_trace'):
                base = dict(base, nsys_trace=True, headline_eligible=False)
                if settings.get('trace_clocks'):
                    base['trace_clocks'] = True
            result.append(dict(base, name=f"{base['name']}-{arm}", topic=f"{base['topic']}_{arm}",
                               arm=arm, native_rx=arm in ('C10', 'C11', 'W', 'D'),
                               mapping_cache=arm in ('C01', 'C11', 'W', 'D')))
    return result


def _valid(group, arms):
    return all(arm in group and group[arm]['complete'] and
               not group[arm]['case'].get('capacity') and
               not group[arm]['case'].get('timing_diagnostics') and
               not group[arm]['case'].get('ready_diagnostics') and
               not group[arm]['case'].get('nsys_trace') and
               not group[arm]['case'].get('resource_diagnostics') and
               group[arm]['all_subscribers_completion_ns'] and
               all(group[arm]['all_subscribers_completion_ns'][key] > 0 for key in QUANTILES)
               for arm in arms) and matched_rates([group[arm] for arm in arms])


def _compare(group):
    def latency(arm, key):
        return group[arm]['all_subscribers_completion_ns'][key]

    valid = _valid(group, ROWS[0])
    overlay = _valid(group, ('B', 'C00'))
    effects = None
    if valid:
        effects = {}
        for key in QUANTILES:
            a, b, c, d = (latency(arm, key) for arm in ('C00', 'C10', 'C01', 'C11'))
            effects[key] = dict(native_strict=b-a, native_cached=d-c, cache_legacy=c-a,
                                cache_native=d-b, interaction=d-c-b+a,
                                overlay_minus_production=a-latency('B', key) if overlay else None)
    target = ({key: latency('A', key) / 50 for key in QUANTILES} if _valid(group, ('A',)) else None)
    ratios = {arm: {key: latency('A', key) / latency(arm, key) for key in QUANTILES}
              for arm in ('B', *ROWS[0], 'W', 'D') if _valid(group, ('A', arm))}
    extra = {}
    if 'W' in group or 'D' in group:
        extra['caller_minus_worker_ns'] = (
            {key: latency('D', key) - latency('W', key) for key in QUANTILES}
            if _valid(group, ('W', 'D')) else None)
    return dict(cases={arm: item['case']['name'] for arm, item in group.items()},
                factorial_valid=valid, effects_ns=effects, target_ns=target,
                vanilla_speedup=ratios, **extra)


def comparisons(results):
    """Keep partial runs visible. Require complete matched cells for each contrast."""
    groups = {}
    for item in results:
        case = item['case']
        group = groups.setdefault(pair_key(case), {})
        arm = case['arm']
        if arm in group:
            raise ValueError(f'duplicate arm {arm}')
        group[arm] = item
    return [_compare(group) for group in groups.values()]
