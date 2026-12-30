"""Observe Thor devfreq readings in the coordinator without changing device policy."""

from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from threading import Event
import time


def _sample(stop):
    readings = []
    with open('/sys/class/devfreq/gpu-gpc-0/cur_freq') as gpu, \
            open('/sys/class/devfreq/bwmgr/cur_freq') as memory:
        while not stop.is_set():
            before = time.monotonic_ns()
            gpu.seek(0)
            memory.seek(0)
            gpc, bwmgr = int(gpu.readline()), int(memory.readline())
            readings.append([before, time.monotonic_ns(), gpc, bwmgr])
            stop.wait(.002)
    return readings


@contextmanager
def sample_clocks(path):
    """Run after Group.start, outside peer processes. Stop before teardown."""
    stop = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_sample, stop)
        try:
            yield
        finally:
            stop.set()
        with (path / 'clocks.json').open('x') as out:
            json.dump(future.result(), out)


def attach_clocks(rows, publisher, readings):
    """Separate the last pre-fill reading from the fill-to-first-completion window."""
    starts, ends = [], []
    previous = 0
    for before, after, gpu, memory in readings:
        if (not all(type(x) is int for x in (before, after, gpu, memory)) or
                not previous < before <= after or min(gpu, memory) < 0):
            raise ValueError('invalid clock observation')
        starts.append(before)
        ends.append(after)
        previous = after
    if not starts:
        raise ValueError('empty clock series')
    epochs = {seq: start for seq, start, *_ in publisher['samples']}
    windows = {}
    for row in rows:
        seq = row['sequence']
        if row['rank'] == 1:
            start = epochs[seq]
            end = start + row['host_done_ns']
            # Exclude reads straddling either boundary. Age the pre-fill sample
            # from the beginning of the read, without carrying it into the window.
            first = bisect_left(starts, start)
            prior = bisect_right(ends, start, hi=first)
            pre = readings[prior - 1] if prior else None
            samples = readings[first:bisect_right(ends, end)]
            windows[seq] = dict(clock_samples=len(samples),
                                pre_fill_gpc_hz=pre[2] if pre else None,
                                pre_fill_sample_age_ns=start-pre[0] if pre else None,
                                gpc_first_hz=samples[0][2] if samples else None,
                                first_sample_offset_ns=samples[0][0]-start if samples else None,
                                gpc_min_hz=min((r[2] for r in samples), default=None),
                                gpc_max_hz=max((r[2] for r in samples), default=None),
                                bwmgr_min_hz=min((r[3] for r in samples), default=None),
                                bwmgr_max_hz=max((r[3] for r in samples), default=None))
        row.update(windows[seq])
