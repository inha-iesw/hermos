"""Replay G5 packed kernels from a process-tree Nsight Systems SQLite export."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys


@dataclass(frozen=True)
class Launch:
    """One launch and its device interval, in the single exported trace clock."""

    tid: int
    call: int
    returned: int
    start: int
    end: int
    stream: tuple


def _pid(global_id):
    return (global_id >> 24) & 0xffffff


def _launches(db):
    # Correlations can collide between PIDs. Match the full Nsight process
    # identity before using the local PID to find the saved peer report.
    result = defaultdict(list)
    correlations = set()
    query = """
        SELECT k.globalPid, a.globalTid, a.start, a.end, k.start, k.end,
               k.deviceId, k.contextId, k.streamId, name.value, a.returnValue, k.correlationId
        FROM CUPTI_ACTIVITY_KIND_KERNEL k
        JOIN CUPTI_ACTIVITY_KIND_RUNTIME a
          ON (a.globalTid >> 24) = (k.globalPid >> 24) AND a.correlationId = k.correlationId
        JOIN StringIds name ON name.id = k.shortName
        JOIN StringIds api ON api.id = a.nameId
        WHERE api.value LIKE 'cudaLaunchKernel%'
        ORDER BY a.start
    """
    for pid, tid, call, returned, start, end, dev, ctx, stream, name, error, key in db.execute(query):
        if (pid, key) in correlations:
            raise ValueError('ambiguous CUDA kernel correlation')
        correlations.add((pid, key))
        if error != 0 or end <= start or returned < call:
            raise ValueError('invalid CUDA launch or kernel interval')
        result[_pid(pid), name].append(Launch(tid, call, returned, start, end, (dev, ctx, stream)))
    count, = db.execute('SELECT count(*) FROM CUPTI_ACTIVITY_KIND_KERNEL').fetchone()
    if count != len(correlations):
        raise ValueError('unmatched CUDA kernel correlation')
    return result


def _spans(db):
    spans, marks = {}, defaultdict(list)
    for tid, start, end, name in db.execute("""
            SELECT globalTid, start, end, coalesce(n.text, s.value) AS label
            FROM NVTX_EVENTS n LEFT JOIN StringIds s ON n.textId=s.id
            WHERE coalesce(n.text, s.value) LIKE 'g5.%' ORDER BY start"""):
        if name == 'g5.sum' and end is None:
            marks[_pid(tid)].append((tid, start))
            continue
        key = _pid(tid), name
        if key in spans or end is None or end <= start:
            raise ValueError('duplicate or incomplete NVTX range')
        spans[key] = (tid, start, end)
    return spans, marks


def _match(db, records):
    launches = _launches(db)
    spans, marks = _spans(db)
    copies = Counter((_pid(pid), size, kind) for pid, size, kind in db.execute(
        'SELECT globalPid, bytes, copyKind FROM CUPTI_ACTIVITY_KIND_MEMCPY'))
    expected = Counter()
    peers = []
    for index, peer in enumerate(records):
        pid = peer['pid']
        n = len(peer['samples'])
        if peer['config']['transport'] == 'vanilla':
            expected[pid, peer['config']['size'], 1 if index else 2] = n
        if index:
            expected[pid, 8, 2] = 2 * n
        names = ('reduce_bytes', 'finish') if index else ('fill_bytes',)
        work = [launches.pop((pid, name), []) for name in names]
        markers = marks.pop(pid, [])
        if any(len(k) != n for k in work) or len(markers) != (n if index else 0):
            raise ValueError('missing or extra launch or sum marker')
        by_id = {}
        previous = 0
        # NVTX uses receipt order. The true payload ID only becomes known
        # after the existing sync and scalar checks. Never read it any earlier.
        kind = 'read' if index else 'publish'
        for ordinal, (seq, *times) in enumerate(peer['samples']):
            # Publisher ranges carry the payload ID. Reader ranges carry the local
            # receipt ordinal, so rows must follow the serial callbacks. Payload
            # IDs may still be missing or out of order at a reader.
            if index:
                entered, done = times
                if not previous <= entered < done:
                    raise ValueError('reader rows are not in callback order')
                previous = done
            elif seq != ordinal:
                raise ValueError('publisher rows are not in sequence order')
            span = spans.pop((pid, f'g5.{kind}.{ordinal}'), None)
            kernels = [items[ordinal] for items in work]
            if not span or seq in by_id or any(
                    k.tid != span[0] or not span[1] <= k.call <= k.returned <= span[2] or
                    k.stream != kernels[0].stream for k in kernels):
                raise ValueError('launch does not match the peer range, stream or sequence')
            if index:
                tid, mark = markers[ordinal]
                if (tid != span[0] or not span[1] <= mark <= kernels[0].call or
                        kernels[0].end > kernels[1].start or kernels[1].end > span[2]):
                    raise ValueError('invalid consumer marker or kernel order')
            by_id[seq] = (span[1], span[2], *kernels)
        peers.append(by_id)
    if spans or marks or launches or copies != expected:
        raise ValueError('unexpected NVTX, kernel or CUDA copy inventory')
    return peers


def timeline(database, records):
    """Return one row per reader on complete measured IDs, in host completion order.

    Host durations come from peer reports. All CUDA and NVTX times use only
    the trace clock. A kernel interval includes interruptions. Launch return
    can follow kernel start, so preserve the signed difference.
    """
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        sends, *receipts = _match(db, records)
    warmup = records[0]['config']['warmup']
    times = [{seq: (cb, done) for seq, cb, done in peer['samples']} for peer in records[1:]]
    rows = []
    for seq, t0, *_ in records[0]['samples']:
        if seq < warmup or any(seq not in peer for peer in receipts):
            continue
        origin, _, fill = sends[seq]
        order = sorted(range(len(times)), key=lambda i: times[i][seq][1])
        first, last = (times[i][seq][1] for i in (order[0], order[-1]))
        batch = [peer[seq][2] for peer in receipts]
        earliest_end = min(k.end for k in batch)
        started = sum(k.start < earliest_end for k in batch)
        for rank, i in enumerate(order, 1):
            enter, leave, read, finish = receipts[i][seq]
            cb, done = times[i][seq]
            rows.append(dict(
                sequence=seq, reader=i + 1, rank=rank, pid=records[i+1]['pid'],
                host_callback_ns=cb-t0, host_read_ns=done-cb, host_done_ns=done-t0,
                host_total_ns=last-t0, host_spread_ns=last-first,
                fill_launch_ns=fill.returned-fill.call, fill_start_ns=fill.start-origin,
                fill_ns=fill.end-fill.start, fill_end_ns=fill.end-origin,
                before_launch_ns=read.call-enter, launch_ns=read.returned-read.call,
                launch_return_ns=read.returned-origin, launch_to_start_ns=read.start-read.returned,
                reduce_start_ns=read.start-origin, reduce_end_ns=read.end-origin,
                reduce_ns=read.end-read.start, gap_ns=finish.start-read.end,
                finish_ns=finish.end-finish.start, finish_end_ns=finish.end-origin,
                post_finish_ns=leave-finish.end, started_before_first_end=started))
    clocks = database.with_name('clocks.json')
    if clocks.exists() != bool(records[0]['config'].get('trace_clocks')):
        raise ValueError('unexpected or missing clock observations')
    if clocks.exists():
        from .clocks import attach_clocks
        attach_clocks(rows, records[0], json.loads(clocks.read_text()))
    return rows


def main():
    """Validate the stage before exporting per-reader diagnostic CSV to stdout."""
    from ..native.audit import audit

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    stage = parser.parse_args().stage
    audit(stage)
    results = stage / 'results'
    plan = json.loads((results / 'protocol.json').read_text())
    if not plan['protocol'].get('nsys_trace'):
        parser.error('requires a --native --nsys-trace stage')
    writer = None
    for case in plan['cases']:
        path = results / case['name']
        roles = ['publisher'] + [f'subscriber-{i+1}' for i in range(case['subscribers'])]
        records = [json.loads((path / f'{role}.json').read_text()) for role in roles]
        for row in timeline(path / 'trace.sqlite', records):
            fields = dict(case=case['name'], **row)
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=list(fields), lineterminator='\n')
                writer.writeheader()
            writer.writerow(fields)


if __name__ == '__main__':
    main()
