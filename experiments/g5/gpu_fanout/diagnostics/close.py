"""Measure and serialize peer node destruction only after the final SAVED."""

import fcntl
import json
import time


def audit_intervals(intervals, peers, last_saved):
    """Return the close span in ns, rejecting missing, premature or concurrent work."""
    if len(intervals) != peers or not peers:
        raise ValueError('missing node destruction')
    end = last_saved
    for start, stop in sorted(intervals):
        if start < end or stop <= start:
            raise ValueError('premature or overlapping node destruction')
        end = stop
    return end - min(start for start, _ in intervals)


def serialized_destroy(destroy, lock_path, trace):
    """Use a per-epoch advisory lock. Exceptions propagate and leave no success trace."""
    requested = time.monotonic_ns()
    with lock_path.open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        start = time.monotonic_ns()
        result = destroy()
        end = time.monotonic_ns()
    trace.write_text(json.dumps([requested, start, end]) + '\n')
    return result


def guard_node(node, config, config_path, output_path):
    """Install the experiment-only close gate on this one benchmark node."""
    if config.get('serial_close'):
        destroy = node.destroy_node
        trace = output_path.with_suffix('.close.json')

        def close_once():
            del node.destroy_node
            return serialized_destroy(destroy, config_path, trace)

        node.destroy_node = close_once


def check_close(path, roles):
    """Require a distinct successful close trace for each peer after the last SAVED."""
    saved = json.loads((path / 'last-saved.json').read_text())
    intervals = []
    for role in roles:
        requested, start, stop = json.loads((path / f'{role}.close.json').read_text())
        if not saved <= requested <= start:
            raise ValueError('unexpected node destruction request')
        intervals.append((start, stop))
    return audit_intervals(intervals, len(roles), saved)
