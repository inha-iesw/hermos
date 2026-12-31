"""Confirm through kernel counters that subscribers handled every published Image."""

import ctypes
import time

from ros2hermos_discovery_agent.observation.snapshot import (
    COUNTERS, configure_endpoint_stats, read_endpoint_stats)

REQUIRED = [(bit, name) for bit, name in COUNTERS if name in ('queued_entries', 'retained_entries')]


def unread_images(topic, domain_id):
    """
    Return a reader of (unread, still held) message totals over the topic's live subscribers.

    Closing a publisher makes the kernel drop messages no subscriber has read. Closed and dead
    subscribers have no counters, so they never hold the publisher back. The reader raises
    RuntimeError when a counter is unavailable instead of reporting an unconfirmed zero.
    """
    library = ctypes.CDLL('libhermos_ioctl_wrapper.so')
    configure_endpoint_stats(library)

    def unread():
        status, rows = read_endpoint_stats(library, topic, domain_id, False)
        if status != 'available':
            raise RuntimeError(f'subscriber counters of {topic}: {status}')
        # An unsupported counter also reads as zero; only its bit tells the two apart.
        missing = [name for bit, name in REQUIRED
                   if any(not row.supported_fields & bit for row in rows)]
        if missing:
            raise RuntimeError(f'subscriber counters of {topic}: no {", ".join(missing)}')
        return sum(row.queued_entries for row in rows), sum(row.retained_entries for row in rows)

    return unread


def _unless_stopped(operation, stopped):
    """Run one counter operation; a signal already handled takes precedence over its failure."""
    try:
        return operation()
    except (OSError, RuntimeError):
        if not stopped:
            raise


def wait_until_received(topic, domain_id, executor, stopped, deadline, waiting):
    """
    Spin until the counters show every Image released, or until a signal arrives.

    The first reading and every later one follow the same rules: none starts after a signal or the
    deadline, and one completed after the deadline is not used. waiting is called once, with the
    first totals that are not zero. Raise RuntimeError with the last totals read in time.
    """
    unread = _unless_stopped(lambda: unread_images(topic, domain_id), stopped)
    left = None
    while not stopped and time.monotonic() < deadline:
        latest = _unless_stopped(unread, stopped)
        if stopped or time.monotonic() >= deadline:
            break
        if not any(latest):
            return
        if left is None:
            waiting(queued=latest[0], retained=latest[1])
        left = latest
        # spin_once returns at once while DDS traffic is pending, so pace the kernel queries here.
        pause = min(time.monotonic() + 0.01, deadline)
        while not stopped and (remaining := pause - time.monotonic()) > 0:
            executor.spin_once(timeout_sec=remaining)
    if stopped:
        return
    if left is None:
        raise RuntimeError('Image receive timeout: receipt was not confirmed before the deadline')
    raise RuntimeError(f'Image receive timeout: {left[0]} queued, {left[1]} retained')
