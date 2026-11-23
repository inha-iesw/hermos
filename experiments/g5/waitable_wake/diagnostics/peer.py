"""Measure M18 check and wake behavior separately from headline latency runs."""

import json
from pathlib import Path
import sys
from threading import current_thread
import time


def main():
    from rclpy_hermos.subscription.typed import TypedSubscription
    from rclpy_hermos.subscription.waitable import SubscriptionWaitable
    from experiments.g5.cpu_latency import peer as cpu_peer
    from experiments.g5.waitable_wake.peer import main as run_peer

    output = Path(sys.argv[sys.argv.index('--output') + 1])
    trace = dict(check=[], add=[], take=[], trigger=[], micro=[])
    subscriptions = []
    original_init = SubscriptionWaitable.__init__
    original_check = TypedSubscription._has_queued_roots
    original_add = SubscriptionWaitable.add_to_wait_set
    original_take = SubscriptionWaitable.take_data
    original_emit = cpu_peer.emit

    def initialize(self, subscription, callback_group):
        original_init(self, subscription, callback_group)
        subscriptions.append(subscription)
        trigger = self.guard.trigger

        def notify():
            entered = time.monotonic_ns()
            trigger()
            trace['trigger'].append([entered, time.monotonic_ns(),
                                     current_thread() is subscription._notifier])

        self.guard.trigger = notify

    def check(self):
        start = time.monotonic_ns()
        result = original_check(self)
        trace['check'].append([start, time.monotonic_ns(), result])
        return result

    def add(self, wait_set):
        start = time.monotonic_ns()
        latched = self._ready
        original_add(self, wait_set)
        trace['add'].append([start, time.monotonic_ns(), latched])

    def take(self):
        start = time.monotonic_ns()
        result = original_take(self)
        trace['take'].append([start, time.monotonic_ns(), result[0] is not None])
        return result

    def emit(event, **values):
        if event == 'SAVED' and subscriptions:
            sub, = subscriptions
            assert sub.stats.queued_leases == 0 and sub._dispatching == 0
            # All timed samples and their resource end snapshot are already saved.
            # Use the unwrapped method, a real Release endpoint, and an empty queue.
            operations = dict(empty=lambda: False,
                              stats=lambda: sub._handle.stats,
                              has_queued=lambda: original_check(sub))
            for batch in range(5):
                for name in (operations if batch % 2 == 0 else reversed(operations)):
                    operation = operations[name]
                    for _ in range(100):
                        operation()
                    wall_start, cpu_start = time.monotonic_ns(), time.process_time_ns()
                    for _ in range(10000):
                        operation()
                    cpu_end, wall_end = time.process_time_ns(), time.monotonic_ns()
                    trace['micro'].append(dict(batch=batch, operation=name, calls=10000,
                                                cpu_ns=cpu_end-cpu_start,
                                                wall_ns=wall_end-wall_start))
        original_emit(event, **values)

    SubscriptionWaitable.__init__ = initialize
    TypedSubscription._has_queued_roots = check
    SubscriptionWaitable.add_to_wait_set = add
    SubscriptionWaitable.take_data = take
    cpu_peer.emit = emit
    run_peer()
    output.with_suffix('.diagnostic.json').write_text(json.dumps(trace)+'\n')


if __name__ == '__main__':
    main()
