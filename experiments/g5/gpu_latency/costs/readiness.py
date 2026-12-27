"""Host observation of an explicit marker on each reader's CUDA stream."""

import time


def readiness_observer(report, stream, completion):
    """Reuse the reader's event before its checksum in separate diagnostic runs.

    The first synchronization completes before the checksum can re-record this
    event. Record in callback order, since reading the sequence earlier would
    add a scalar device-to-host transfer ahead of the normal completion marker.
    """
    if report['role'] != 'subscriber' or not report['config'].get('ready_diagnostics'):
        return None
    timestamps = report['gpu_ready_ns'] = []

    def observe():
        completion.record(stream)
        completion.synchronize()
        timestamps.append(time.monotonic_ns())

    return observe


def readiness_by_id(reader):
    """Join each pre-checksum observation to its validated receipt, including warm-up."""
    stamps = reader.get('gpu_ready_ns')
    if not isinstance(stamps, list) or len(stamps) != len(reader['samples']):
        raise ValueError('missing or extra readiness observations')
    by_id = {}
    for stamp, (sequence, entered, done) in zip(stamps, reader['samples']):
        if type(stamp) is not int or not entered <= stamp <= done:
            raise ValueError('readiness observation outside the callback')
        by_id[sequence] = stamp
    return by_id
