"""The publisher's receipt check, with kernel counters replaced by recorded values."""

import time
from types import SimpleNamespace

import pytest

from hermos_cpu_examples.image import delivery


class Executor:
    """Count spins; each returns at once, as it does while DDS traffic is pending."""

    def __init__(self, on_spin=lambda: None):
        self.spins = 0
        self.on_spin = on_spin

    def spin_once(self, timeout_sec):
        self.spins += 1
        self.on_spin()


def counters(monkeypatch, status, *rows, supported=30):
    monkeypatch.setattr(delivery.ctypes, 'CDLL', lambda name: SimpleNamespace())
    calls = []

    def read(library, topic, domain_id, is_publisher):
        calls.append((topic, domain_id, is_publisher))
        return status, [SimpleNamespace(queued_entries=q, retained_entries=r,
                                        supported_fields=supported) for q, r in rows]

    monkeypatch.setattr(delivery, 'read_endpoint_stats', read)
    return delivery.unread_images('/launched/frames', 11), calls


@pytest.fixture
def wait(monkeypatch):
    """Run the whole wait on a scripted reading and collect its waiting notices."""
    def run(unread, executor, stopped, deadline, prepare=lambda: None):
        def unread_images(topic, domain_id):
            prepare()
            return unread

        monkeypatch.setattr(delivery, 'unread_images', unread_images)
        delivery.wait_until_received('/launched/frames', 11, executor, stopped, deadline,
                                     lambda **left: run.waiting.append(left))

    run.waiting = []
    return run


def test_no_subscriber_leaves_nothing_to_wait_for(monkeypatch):
    _, calls = counters(monkeypatch, 'available')
    executor = Executor()
    waiting = []
    delivery.wait_until_received('/launched/frames', 11, executor, [], time.monotonic() + 5,
                                 lambda **left: waiting.append(left))
    assert executor.spins == 0 and waiting == []
    assert calls == [('/launched/frames', 11, False)]


def test_totals_cover_every_subscriber(monkeypatch):
    unread, _ = counters(monkeypatch, 'available', (2, 0), (0, 1), (3, 1))
    assert unread() == (5, 2)


@pytest.mark.parametrize('status', ['unsupported', 'permission_denied', 'unavailable'])
def test_unreadable_counters_are_not_a_confirmation(monkeypatch, status):
    unread, _ = counters(monkeypatch, status)
    with pytest.raises(RuntimeError, match=f'/launched/frames: {status}'):
        unread()


@pytest.mark.parametrize('supported, missing', [
    (8, 'no retained_entries'), (16, 'no queued_entries'),
    (0, 'no queued_entries, retained_entries')])
def test_unsupported_counters_are_not_a_confirmation(monkeypatch, supported, missing):
    unread, _ = counters(monkeypatch, 'available', (0, 0), supported=supported)
    with pytest.raises(RuntimeError, match=f'/launched/frames: {missing}$'):
        unread()


def test_one_subscriber_without_a_counter_fails_the_whole_reading(monkeypatch):
    monkeypatch.setattr(delivery.ctypes, 'CDLL', lambda name: SimpleNamespace())
    rows = [SimpleNamespace(queued_entries=0, retained_entries=0, supported_fields=mask)
            for mask in (30, 8)]
    monkeypatch.setattr(delivery, 'read_endpoint_stats', lambda *args: ('available', rows))
    with pytest.raises(RuntimeError, match='no retained_entries$'):
        delivery.unread_images('/launched/frames', 11)()


def test_waits_for_unread_and_held_messages(wait):
    values = [(2, 0), (0, 1), (0, 0)]
    executor = Executor()
    started = time.monotonic()
    wait(lambda: values.pop(0), executor, [], started + 5)
    assert values == [] and wait.waiting == [dict(queued=2, retained=0)]
    # Two waits of 10 ms: a busy executor must not turn into a busy kernel query.
    assert time.monotonic() - started >= 0.02 and executor.spins > 2


def test_signal_ends_the_wait_without_another_reading(wait):
    stopped = []
    executor = Executor(lambda: stopped.append(2))
    readings = [(1, 0)]
    wait(lambda: readings.pop(), executor, stopped, time.monotonic() + 5)
    assert readings == [] and executor.spins == 1 and len(wait.waiting) == 1


@pytest.mark.parametrize('error', [None, OSError('no library')], ids=['prepared', 'failed'])
def test_signal_during_preparation_prevents_the_first_reading(wait, error):
    stopped = []

    def prepare():
        stopped.append(15)
        if error:
            raise error

    wait(lambda: pytest.fail('counters read after the signal'), Executor(), stopped,
         time.monotonic() + 5, prepare)
    assert stopped == [15] and wait.waiting == []


@pytest.mark.parametrize('signalled', [True, False])
@pytest.mark.parametrize('earlier', [0, 1], ids=['first reading', 'later reading'])
def test_only_a_signal_takes_precedence_over_a_failed_reading(wait, earlier, signalled):
    stopped = []
    readings = [(1, 0)] * earlier

    def unread():
        if readings:
            return readings.pop()
        if signalled:
            stopped.append(2)
        raise RuntimeError('subscriber counters of /launched/frames: unavailable')

    if signalled:
        wait(unread, Executor(), stopped, time.monotonic() + 5)
    else:
        with pytest.raises(RuntimeError, match='unavailable$'):
            wait(unread, Executor(), stopped, time.monotonic() + 5)
    assert len(wait.waiting) == earlier


def test_failed_preparation_without_a_signal_is_reported(wait):
    def prepare():
        raise OSError('no library')

    with pytest.raises(OSError, match='no library'):
        wait(lambda: (0, 0), Executor(), [], time.monotonic() + 5, prepare)


def test_deadline_ends_the_wait_with_messages_left(wait):
    started = time.monotonic()
    with pytest.raises(RuntimeError, match='timeout: 0 queued, 1 retained$'):
        wait(lambda: (0, 1), Executor(), [], started + 0.05)
    assert 0.05 <= time.monotonic() - started < 1


# Times in ms. Every reading takes as long as listed; the last one repeats.
@pytest.mark.parametrize('deadline, released, prepare, reading, spin, readings, message', [
    (4, 2, 0, [3], 0, 1, None),
    (15, 5, 0, [1], 0, 2, None),
    (4, 6, 0, [8], 0, 1, 'not confirmed before the deadline'),
    (4, 2, 5, [0], 0, 0, 'not confirmed before the deadline'),
    (4, 8, 0, [0], 0, 1, '1 queued, 0 retained'),
    (4, 8, 0, [0], 20, 1, '1 queued, 0 retained'),
    (11, 15, 0, [0, 20], 0, 2, '1 queued, 0 retained'),
], ids=['first in time', 'later in time', 'late first', 'late preparation', 'short pause',
        'late executor', 'late second'])
def test_only_a_reading_in_time_confirms_receipt(
        wait, monkeypatch, deadline, released, prepare, reading, spin, readings, message):
    """The first and later readings follow the same deadline; the last one in time is reported."""
    now = [0]
    monkeypatch.setattr(delivery.time, 'monotonic', lambda: now[0] / 1000)
    taken = []

    def advance(milliseconds):
        now[0] += milliseconds

    def unread():
        advance(reading[min(len(taken), len(reading) - 1)])
        taken.append(now[0])
        return (0, 0) if now[0] >= released else (1, 0)

    class Clock:
        def spin_once(self, timeout_sec):
            assert timeout_sec * 1000 <= deadline - now[0] + 1e-6
            advance(max(timeout_sec * 1000, spin))

    def run():
        wait(unread, Clock(), [], deadline / 1000, lambda: advance(prepare))

    if message:
        with pytest.raises(RuntimeError, match=f'^Image receive timeout: .*{message}$'):
            run()
    else:
        run()
    assert len(taken) == readings
