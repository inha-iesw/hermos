"""Local CUDA fanout control, launched only through the verified device runner."""

import argparse
from itertools import groupby, product
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import threading

from experiments.g5.cpu_latency.provenance import ROOT, archive_sources, digest, hash_sources
from .analysis import summarize
from .worker import observe


def protocol(*, size=65536, readers=(1, 2, 4, 8), rates=(5, 30, 0),
             work=('header', 'full'), validation=('inline',), blocking=False,
             samples=32, warmup=8, repeats=1):
    """Zero Hz labels barrier-paced continuous work. No ROS or IPC payload is involved."""
    for name, values, allowed in (
            ('readers', readers, (1, 2, 4, 8)), ('rates', rates, (0, 5, 30)),
            ('work', work, ('header', 'full')), ('validation', validation, ('inline', 'deferred'))):
        if (not values or len(set(values)) != len(values) or
                any(type(v) is not type(allowed[0]) or v not in allowed for v in values)):
            raise ValueError(f'invalid {name}')
    if type(size) is not int or size not in (65536, 1 << 20, 4 << 20, 16 << 20, 24883200, 32 << 20, 64 << 20):
        raise ValueError('invalid size')
    if type(blocking) is not bool:
        raise ValueError('invalid blocking wait')
    for name, value, minimum in (('warmup', warmup, 0), ('samples', samples, 1), ('repeats', repeats, 1)):
        if type(value) is not int or value < minimum:
            raise ValueError(f'invalid {name}')
    return dict(size=size, readers=list(readers), rates=list(rates), work=list(work),
                validation=list(validation), blocking=blocking, samples=samples, warmup=warmup,
                repeats=repeats, seed=20261221, scope='local CUDA diagnostic, no transport')


def cases(settings):
    """Reuse worker contexts within each group. Alternate topology order across repeats."""
    randomizer = random.Random(settings['seed'])
    for repeat in range(1, settings['repeats'] + 1):
        modes = ('threads', 'processes') if repeat % 2 else ('processes', 'threads')
        for count in settings['readers']:
            controls = list(product(settings['rates'], settings['work'], settings['validation']))
            randomizer.shuffle(controls)
            for mode, (rate, work, validation) in product(modes, controls):
                yield dict(name=f'r{repeat}-n{count}-{mode}-{rate}hz-{work}-{validation}',
                           readers=count, mode=mode, rate_hz=rate, work=work,
                           validation=validation, repeat=repeat,
                           **{k: settings[k] for k in ('size', 'warmup', 'samples', 'blocking')})


def threaded_group(group, barrier, epoch, output):
    """Exit this process after the group so no idle CUDA context survives the control."""
    workers = [threading.Thread(target=observe, args=(i, group, barrier, epoch, output))
               for i in range(group[0]['readers'])]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()


def run_group(group, output):
    """Start independent, persistent processes or one thread per stream in this process."""
    case = group[0]
    count = case['readers']
    ctx = mp.get_context('spawn')
    barrier = ctx.Barrier(count, timeout=120)
    epoch = ctx.RawValue('q', 0)
    if case['mode'] == 'threads':
        workers = [ctx.Process(target=threaded_group, args=(group, barrier, epoch, output))]
    else:
        workers = [ctx.Process(target=observe, args=(i, group, barrier, epoch, output))
                   for i in range(count)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    if barrier.broken or any(worker.exitcode for worker in workers):
        raise RuntimeError(f"reader failed in {case['name']}")
    for item in group:
        folder = output / item['name']
        peers = [json.loads((folder / f'reader-{i}.json').read_text()) for i in range(count)]
        if any(peer['case'] != item for peer in peers):
            raise ValueError('reader used a different case')
        result = summarize(item, peers)
        (folder / 'analysis.json').write_text(json.dumps(result, indent=2) + '\n')
        yield dict(case=item, **result)


def capture():
    """Record the implementation and read-only power policy, without initializing CUDA."""
    policy = Path('/sys/class/devfreq/gpu-gpc-0')
    inputs = hash_sources(('experiments/g5/gpu_fanout/diagnostics', 'experiments/g5/cpu_latency',
                           'experiments/g5/evaluation', 'phase4_gpu_core_probe/repair/session'))
    for name in ('experiments/g5/gpu_fanout/analysis.py', 'experiments/g5/harness.py'):
        inputs[name] = digest(ROOT / name)
    return dict(kernel=platform.release(), python=platform.python_version(),
                affinity=sorted(os.sched_getaffinity(0)),
                gpu_policy={name: (policy / name).read_text().strip()
                            for name in ('governor', 'min_freq', 'max_freq') if (policy / name).is_file()},
                source_sha256=inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--size', type=int, default=65536)
    parser.add_argument('--readers', type=int, nargs='+', default=[1, 2, 4, 8])
    parser.add_argument('--rates', type=int, nargs='+', default=[5, 30, 0])
    parser.add_argument('--work', nargs='+', default=['header', 'full'])
    parser.add_argument('--validation', nargs='+', default=['inline'])
    parser.add_argument('--blocking', action='store_true')
    parser.add_argument('--samples', type=int, default=32)
    parser.add_argument('--warmup', type=int, default=8)
    parser.add_argument('--repeats', type=int, default=1)
    args = vars(parser.parse_args())
    output = args.pop('output')
    try:
        settings = protocol(**args)
    except ValueError as error:
        parser.error(str(error))
    if (not output.is_absolute() or os.environ.get('LD_PRELOAD') or
            not os.environ.get('RCLPY_HERMOS_KMOD')):
        parser.error('use run_device.py with a fresh absolute path and no preload')
    output.mkdir()
    identity = capture()
    (output / 'provenance.json').write_text(json.dumps(identity, indent=2) + '\n')
    archive_sources(identity, output / 'sources.tar.gz')
    matrix = list(cases(settings))
    (output / 'protocol.json').write_text(json.dumps(dict(protocol=settings, cases=matrix), indent=2) + '\n')
    results = []
    for key, items in groupby(matrix, lambda case: (case['repeat'], case['readers'], case['mode'])):
        print('repeat, readers, topology', *key, flush=True)
        group = list(items)
        for item in group:
            (output / item['name']).mkdir()
        results.extend(run_group(group, output))
    after = capture()
    (output / 'provenance-end.json').write_text(json.dumps(after, indent=2) + '\n')
    if identity != after:
        raise RuntimeError('local control inputs changed during measurement')
    (output / 'summary.json').write_text(json.dumps(dict(protocol=settings, results=results), indent=2) + '\n')


if __name__ == '__main__':
    main()
