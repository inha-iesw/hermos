"""Offline strict/cache comparison from complete, source-linked raw G5 receipts."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median

from experiments.g5.cpu_latency.analysis import analyze, _distribution
from experiments.g5.evaluation.analysis import resource_window
from experiments.g5.harness import verify_teardown


STAGES = ('fill_to_publish_return_ns', 'return_to_callback_ns', 'callback_to_done_ns',
          'return_to_done_ns', 'total_ns')
WORKLOAD = ('size', 'subscribers', 'rate_hz', 'rmw')
MATCH_FIELDS = ('size', 'subscribers', 'rate_hz', 'rmw', 'repeat', 'transport',
                'samples', 'warmup', 'period_ns', 'blocks', 'max_reads', 'depth', 'dtype')


def analyze_case(case, publisher, subscribers):
    """Use one last-finishing reader for every critical-path stage of each ID."""
    if len(subscribers) != case['subscribers'] or not subscribers:
        raise ValueError('reader count differs from case')
    namespace = publisher.get('time_namespace')
    if not isinstance(namespace, str) or not namespace:
        raise ValueError('publisher clock namespace unavailable')
    for peer in [publisher, *subscribers]:
        if peer.get('config') != case:
            raise ValueError('peer case identity differs from manifest')
        if peer.get('time_namespace') != namespace:
            raise ValueError('peer clock namespace mismatch')
    for subscriber in subscribers:
        result = analyze(publisher, subscriber, warmup=case['warmup'], samples=case['samples'])
        if not result['complete']:
            raise ValueError('reader measured IDs differ from scheduled publisher IDs')
    sent = {row[0]: row[1:] for row in publisher['samples']}
    readers = [{row[0]: row[1:] for row in peer['samples']} for peer in subscribers]
    per_reader = [{key: [] for key in STAGES} for _ in readers]
    critical = {key: [] for key in STAGES}
    counts = [0] * len(readers)
    for sequence in range(case['warmup'], case['warmup'] + case['samples']):
        fill, _, returned = sent[sequence]
        selected = max(range(len(readers)), key=lambda index: readers[index][sequence][1])
        counts[selected] += 1
        for index, reader in enumerate(readers):
            callback, done = reader[sequence]
            values = (returned - fill, callback - returned, done - callback,
                      done - returned, done - fill)
            for key, value in zip(STAGES, values):
                per_reader[index][key].append(value)
                if index == selected:
                    critical[key].append(value)
    return dict(case=case, complete=True, critical_reader_counts=counts,
                per_reader=[{key: _distribution(row[key]) for key in STAGES}
                            for row in per_reader],
                pooled_readers={key: _distribution([value for row in per_reader
                                                   for value in row[key]]) for key in STAGES},
                critical_reader={key: _distribution(critical[key]) for key in STAGES},
                publisher_resources=resource_window(publisher, warmup=case['warmup']),
                subscriber_resources=[resource_window(peer, warmup=case['warmup'])
                                      for peer in subscribers])


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest() if hasattr(
            hashlib, 'file_digest') else hashlib.sha256(source.read()).hexdigest()


def peer_artifacts(peer, provenance):
    """Link loaded paths to historical manifests; do not rehash today's installation."""
    expected = dict(provenance['source_sha256'], **provenance['artifact_sha256'])
    links = {}
    observed = peer.get('competitor_modules', {})
    for path in set(peer.get('loaded_objects', ())) | set(observed):
        matches = [(name, sha) for name, sha in expected.items()
                   if path == name or path.endswith('/' + name)]
        if len(matches) != 1:
            raise ValueError(f'loaded object is not uniquely linked to provenance: {path}')
        name, sha = matches[0]
        if path in observed and observed[path] != sha:
            raise ValueError(f'peer-observed artifact hash differs: {path}')
        links[path] = dict(manifest_path=name, sha256=sha,
                           peer_hash_observed=path in observed)
    if not links:
        raise ValueError('peer loaded-object evidence is absent')
    return links


def load_stage(root):
    """Validate every peer and teardown, retaining exact input/provenance identities."""
    hashes = {}

    def read(name):
        path = root / name
        raw = path.read_bytes()
        hashes[str(name)] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    manifest = read('protocol.json')
    before, after = read('provenance.json'), read('provenance-end.json')
    if before != after:
        raise ValueError(f'start/end source or artifact identity changed: {root}')
    if manifest['protocol'].get('resource_diagnostics'):
        raise ValueError('resource diagnostic runs are not performance comparisons')
    rows, loaded, names = [], {}, set()
    for case in manifest['cases']:
        name = case['name']
        if name in names or Path(name).name != name or name in ('.', '..'):
            raise ValueError('invalid or duplicate case name')
        names.add(name)
        if case['transport'] not in ('hermos', 'pynitros'):
            raise ValueError('unsupported comparison transport')
        if case.get('resource_diagnostics') or case.get('timing_diagnostics'):
            raise ValueError('diagnostic case is not performance evidence')
        directory = Path(name)
        publisher = read(directory / 'publisher.json')
        subscribers = [read(directory / f'subscriber-{index}.json')
                       for index in range(1, case['subscribers'] + 1)]
        verify_teardown(read(directory / 'teardown.json'), case['subscribers'] + 1)
        for index, peer in enumerate([publisher, *subscribers]):
            loaded[f'{name}/peer-{index}'] = peer_artifacts(peer, before)
        rows.append(analyze_case(case, publisher, subscribers))
    if (root / 'sources.tar.gz').is_file():
        hashes['sources.tar.gz'] = digest(root / 'sources.tar.gz')
    return dict(root=str(root.resolve()), protocol=manifest['protocol'], results=rows,
                input_sha256=hashes, provenance=before, provenance_end=after,
                loaded_artifact_linkage=loaded)


def aggregate(stage):
    """Summarize independent runs, retaining every repeat rather than pooling runs."""
    grouped = {}
    for row in stage['results']:
        key = tuple(row['case'][name] for name in (*WORKLOAD, 'transport'))
        grouped.setdefault(key, []).append(row)
    result = []
    for key, rows in sorted(grouped.items()):
        repeats = [row['case']['repeat'] for row in rows]
        if sorted(repeats) != list(range(1, stage['protocol']['repeats'] + 1)):
            raise ValueError('missing or duplicate workload repeats')
        item = dict(zip((*WORKLOAD, 'transport'), key), repeats=sorted(repeats))
        for scope in ('critical_reader', 'pooled_readers'):
            item[scope] = {name: {stat: median(row[scope][name][stat] for row in rows)
                                  for stat in ('mean', 'p50', 'p99')} for name in STAGES}
        item['publisher_resources'] = {}
        for field in ('cpu_seconds_per_observed_row',
                      'voluntary_context_switches_per_observed_row'):
            values = [row['publisher_resources'].get(field) for row in rows]
            item['publisher_resources'][field] = median(values) if None not in values else None
        result.append(item)
    return result


def compare_stages(strict, cache):
    """Retain temporal changes and concurrent-control gap changes as descriptions."""
    def keyed(stage):
        result = {}
        for row in stage['results']:
            key = tuple(row['case'][name] for name in (*WORKLOAD, 'repeat', 'transport'))
            if key in result:
                raise ValueError('duplicate workload/transport/repeat')
            result[key] = row
        return result

    old, new = keyed(strict), keyed(cache)
    if set(old) != set(new):
        raise ValueError('strict/cache workload matrices differ')
    for key in old:
        if any(old[key]['case'][field] != new[key]['case'][field] for field in MATCH_FIELDS):
            raise ValueError('strict/cache measurement protocols differ')
    workloads = sorted({key[:len(WORKLOAD)] for key in old})
    effects = []
    for key in workloads:
        repeats = sorted({k[len(WORKLOAD)] for k in old if k[:len(WORKLOAD)] == key})
        effect = dict(zip(WORKLOAD, key), metrics={})
        for stage, stat in (('total_ns', 'mean'), ('total_ns', 'p99'),
                            ('return_to_done_ns', 'p50')):
            values = {label: [] for label in ('strict_h', 'cache_h', 'strict_py', 'cache_py')}
            for repeat in repeats:
                for label, data, transport in (
                        ('strict_h', old, 'hermos'), ('cache_h', new, 'hermos'),
                        ('strict_py', old, 'pynitros'), ('cache_py', new, 'pynitros')):
                    timing = data[(*key, repeat, transport)]['critical_reader'][stage]
                    values[label].append(timing[stat])
            h_old, h_new, p_old, p_new = [values[label] for label in values]
            metric = {label + '_median_ns': median(value) for label, value in values.items()}
            metric.update(
                h_change_ns=median(b - a for a, b in zip(h_old, h_new)),
                py_control_shift_ns=median(b - a for a, b in zip(p_old, p_new)),
                strict_gap_ns=median(h - p for h, p in zip(h_old, p_old)),
                cache_gap_ns=median(h - p for h, p in zip(h_new, p_new)),
                gap_change_ns=median((hn - pn) - (ho - po)
                                     for ho, hn, po, pn in zip(h_old, h_new, p_old, p_new)))
            effect['metrics'][stage + '_' + stat] = metric
        effects.append(effect)
    return effects


def report(data):
    lines = ['# Strict imports versus bounded import cache', '',
             'Historical strict and later cache stages are chronological phases, not randomized '
             'cache crossovers. Clocks, temperature, scheduling and source changes may confound '
             'the difference. Concurrent PyNITROS drift and gap changes are descriptive controls; '
             'they do not remove these confounders or establish causation.', '',
             'Every measured ID is present at every reader. Warm-up is excluded. Critical-reader '
             'stages use the reader with maximum GPU completion timestamp for that same ID; pooled '
             'reader stages include every reader receipt. Return-to-callback and return-to-done '
             'may be negative because publish can return after a receiver runs.', '',
             'Tables show medians of independent run means/quantiles, not pooled-run quantiles. '
             'Stage quantiles must not be added. PyNITROS user callback follows import/ready wait; '
             'HERM0S callback precedes map; callback sub-stages have different semantics.', '',
             '| Bytes / readers | Metric | Strict H ms | Cache H ms | H change ms | '
             'Py shift ms | Strict H−Py ms | Cache H−Py ms | Gap change ms |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for row in data['effects']:
        for metric, values in row['metrics'].items():
            fields = ('strict_h_median_ns', 'cache_h_median_ns', 'h_change_ns',
                      'py_control_shift_ns', 'strict_gap_ns', 'cache_gap_ns', 'gap_change_ns')
            lines.append(f"| {row['size']} / {row['subscribers']} | {metric} | " +
                         ' | '.join(f'{values[name]/1e6:.3f}' for name in fields) + ' |')
    lines += ['', 'Changes and gaps are medians of repeat-matched differences. A difference of '
              'the displayed medians can differ. Negative H change/gap change means lower latency. '
              'Metric names retain their raw nanosecond key; displayed values are ms.', '',
              '| Phase / transport | Bytes / readers | Publisher CPU ms/row | '
              'Voluntary switches/row |',
              '|---|---|---:|---:|']
    for phase in ('strict', 'cache'):
        for row in data['aggregates'][phase]:
            usage = row['publisher_resources']
            cpu = usage['cpu_seconds_per_observed_row']
            switches = usage['voluntary_context_switches_per_observed_row']
            cpu_text = f'{cpu*1000:.3f}' if cpu is not None else 'N/A'
            switches_text = f'{switches:.3f}' if switches is not None else 'N/A'
            lines.append(f"| {phase} / {row['transport']} | {row['size']} / {row['subscribers']} | "
                         f'{cpu_text} | {switches_text} |')
    lines += ['', 'Publisher resource denominators and observation boundaries are retained per '
              'run in JSON. These are process costs, not isolated function durations.', '',
              '| Phase / transport | Bytes / readers | Scope | Fill→return | Return→callback | '
              'Callback→done | Return→done | Total |', '|---|---|---|---:|---:|---:|---:|---:|']
    for phase in ('strict', 'cache'):
        for row in data['aggregates'][phase]:
            for scope in ('critical_reader', 'pooled_readers'):
                cells = [f"{row[scope][name]['mean']/1e6:.3f} / "
                         f"{row[scope][name]['p99']/1e6:.3f}" for name in STAGES]
                lines.append(f"| {phase} / {row['transport']} | {row['size']} / "
                             f"{row['subscribers']} | {scope} | " + ' | '.join(cells) + ' |')
    lines += ['', 'Stage cells are median run mean / median run p99 in milliseconds. JSON also '
              'retains p50 and each reader/run distribution. Source and loaded-artifact identities '
              'are historical evidence; this analysis does not re-certify current installed bytes, '
              'GPU cache hit rates, copy counts, or long-run resource safety.', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--strict-results', required=True, type=Path)
    parser.add_argument('--cache-results', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output must be a fresh directory')
    strict, cache = load_stage(args.strict_results), load_stage(args.cache_results)
    data = dict(strict=strict, cache=cache, effects=compare_stages(strict, cache),
                aggregates={name: aggregate(stage) for name, stage in
                            (('strict', strict), ('cache', cache))})
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'analysis.json').write_text(json.dumps(data, indent=2) + '\n')
    (args.output / 'report.md').write_text(report(data))
    print(json.dumps(dict(output=str(args.output.resolve()), workloads=len(data['effects']),
                          strict_cases=len(strict['results']), cache_cases=len(cache['results']),
                          verdict='descriptive chronological comparison; no causal attribution')))


if __name__ == '__main__':
    main()
