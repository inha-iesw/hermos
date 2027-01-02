"""Raw-buffer notification delivery on real rclpy executors, without a device."""

from contextlib import contextmanager
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from threading import current_thread, Event, RLock, Thread
import time
from types import SimpleNamespace

from ament_index_python.packages import get_package_prefix
import pytest
import rclpy
from rclpy.context import Context
from rclpy.executors import MultiThreadedExecutor, SingleThreadedExecutor
from rclpy.impl.implementation_singleton import rclpy_implementation

from rclpy_hermos import _native, SubscriptionLimits
from rclpy_hermos import runtime as runtime_module
from rclpy_hermos import types
from rclpy_hermos.subscription import Subscription

from subscriber.fakes import Node, runtime_for_test

MIDDLEWARE = "librmw_fastrtps_shared_cpp.so"

# Report the verdict for the middleware this process really loaded.
VERSION_PROBE = """
import rclpy
from rclpy_hermos import runtime
rclpy.init()
node = rclpy.create_node('middleware_version')
print('loaded', *(path for path in runtime._loaded_object_paths()
                  if path.name == 'librmw_fastrtps_shared_cpp.so'))
try:
    runtime._require_lossless_guards()
    print('accepted')
except RuntimeError as error:
    print('rejected', error)
node.destroy_node()
rclpy.shutdown()
"""


@contextmanager
def executor_harness(threads):
    """Yield subscribe() and start(); tear down in executor, endpoint, node order."""
    context = Context()
    rclpy.init(context=context)
    node = rclpy.create_node(f"guard_delivery_{os.getpid()}", context=context)
    owner = SimpleNamespace(_rclpy_node=node, _subscriptions=set(), _lifecycle_lock=RLock())
    executor = (SingleThreadedExecutor(context=context) if threads == 1
                else MultiThreadedExecutor(num_threads=threads, context=context))
    executor.add_node(node)
    failures = []

    def spin():
        try:
            executor.spin()
        except BaseException as error:
            failures.append(error)

    worker = Thread(target=spin)

    def subscribe(callback, count=8):
        handle = _native._TestSubscription(count, 64)
        subscription = Subscription(handle, callback, runtime_owner=owner)
        owner._subscriptions.add(subscription)
        return subscription, handle

    try:
        yield subscribe, worker.start
    finally:
        assert executor.shutdown(timeout_sec=3)
        if worker.ident is not None:
            worker.join(timeout=3)
            assert not worker.is_alive()
        for subscription in tuple(owner._subscriptions):
            subscription.close()
        node.destroy_node()
        rclpy.shutdown(context=context)
    assert not failures, repr(failures)


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("delay_at", ["before_wait", "after_wait", "before_take"])
def test_late_first_take_keeps_one_notification(monkeypatch, threads, delay_at):
    delayed, delivered = Event(), Event()
    triggers, dispatches, seen = [], [], []

    def delay():
        if not delayed.is_set():
            delayed.set()
            time.sleep(0.25)

    def callback(lease):
        seen.append(lease.sequence)
        lease.release()
        delivered.set()

    with monkeypatch.context() as patch, executor_harness(threads) as (subscribe, start):
        subscription, handle = subscribe(callback)
        guard = subscription._guard
        trigger, dispatch = guard.trigger, guard.callback

        def record_trigger():
            # rclpy may repeat a guard it has already taken; count only our notifier.
            if current_thread() is subscription._notifier:
                triggers.append(time.monotonic())
            trigger()

        def record_dispatch():
            dispatches.append(time.monotonic())
            return dispatch()

        guard.trigger, guard.callback = record_trigger, record_dispatch
        wait_set = rclpy_implementation.WaitSet
        if delay_at == "before_wait":
            wait = wait_set.wait

            def delayed_wait(self, *args):
                delay()
                return wait(self, *args)

            patch.setattr(wait_set, "wait", delayed_wait)
        elif delay_at == "after_wait":
            ready_entities = wait_set.get_ready_entities

            def delayed_ready(self, kind):
                ready = ready_entities(self, kind)
                if kind == "guard_condition" and guard.handle.pointer in ready:
                    delay()
                return ready

            patch.setattr(wait_set, "get_ready_entities", delayed_ready)
        else:
            group = guard.callback_group
            begin = group.beginning_execution

            def delayed_begin(entity):
                delay()
                return begin(entity)

            patch.setattr(group, "beginning_execution", delayed_begin)

        assert handle.push(1, b"x")
        time.sleep(0.13)  # The executor starts well after the notification.
        start()
        assert delivered.wait(3), f"message stayed queued: {handle.stats.queued_leases}"
        time.sleep(0.35)
        assert delayed.is_set()
        assert seen == [1]
        assert len(triggers) == 1
        assert len(dispatches) == 1


@pytest.mark.parametrize("threads", [1, 4])
def test_close_arrivals_never_stall(threads):
    delivered = [0, 0]
    arrived = Event()

    def receiver(index):
        def callback(lease):
            lease.release()
            delivered[index] += 1
            arrived.set()
        return callback

    gap = random.Random(9)
    with executor_harness(threads) as (subscribe, start):
        handles = [subscribe(receiver(index))[1] for index in range(2)]
        start()
        pairs = 0
        end = time.monotonic() + 20
        while time.monotonic() < end:
            # The second guard arrives while the executor reads and clears the first.
            assert handles[0].push(pairs, b"x")
            second = time.perf_counter_ns() + gap.randrange(150_000)
            while time.perf_counter_ns() < second:
                pass
            assert handles[1].push(pairs, b"x")
            pairs += 1
            deadline = time.monotonic() + 3
            while delivered != [pairs, pairs]:
                arrived.wait(0.1)
                arrived.clear()
                assert time.monotonic() < deadline, (
                    f"stalled after {pairs} pairs: delivered={delivered}, "
                    f"queued={[handle.stats.queued_leases for handle in handles]}")
        assert pairs > 1000


def test_stalled_subscription_can_be_closed_and_recreated():
    first_seen, second_seen = [], []
    received = Event()

    def receive(lease):
        second_seen.append(lease.sequence)
        lease.release()
        received.set()

    with executor_harness(1) as (subscribe, start):
        stalled, handle = subscribe(lambda lease: first_seen.append(lease.sequence))
        lost = Event()
        stalled._guard.trigger = lost.set  # Model a notification taken by a stopped executor.
        start()
        assert handle.push(1, b"x")
        assert lost.wait(3)
        assert handle.push(2, b"x")
        time.sleep(0.25)
        assert first_seen == []
        assert handle.stats.queued_leases == 2
        stalled.close()
        assert handle.stats.outstanding_leases == 0
        _, replacement = subscribe(receive)
        assert replacement.push(3, b"x")
        assert received.wait(3)
        assert second_seen == [3]


def middleware_manifest(prefix, version):
    manifest = prefix / "share/rmw_fastrtps_shared_cpp/package.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f"<package><name>rmw_fastrtps_shared_cpp</name>{version}</package>")


@pytest.mark.parametrize("version,verdict", [
    (None, "accepted"),  # Installed middleware.
    ("<version>6.2.10</version>", "rejected"),
    ("<version>6.2.11</version>", "accepted"),
    ("<version>6.10.0</version>", "accepted"),
    ("<version>next</version>", "rejected"),
    ("", "rejected"),
    ("no manifest", "rejected"),
])
def test_version_of_the_loaded_middleware_decides(tmp_path, version, verdict):
    environment = dict(os.environ, RMW_IMPLEMENTATION="rmw_fastrtps_cpp",
                       ROS_LOG_DIR=str(tmp_path / "ros-log"))
    library = Path(get_package_prefix("rmw_fastrtps_shared_cpp")) / "lib" / MIDDLEWARE
    if version is not None:
        installed, library = library, tmp_path / "lib" / MIDDLEWARE
        library.parent.mkdir()
        shutil.copyfile(installed, library)
        if version != "no manifest":
            middleware_manifest(tmp_path, version)
        environment["LD_LIBRARY_PATH"] = os.pathsep.join(
            (str(library.parent), environment["LD_LIBRARY_PATH"]))
    result = subprocess.run([sys.executable, "-c", VERSION_PROBE], env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=15)
    assert result.returncode == 0, result.stdout
    assert f"loaded {library.resolve()}\n" in result.stdout
    assert verdict in result.stdout, result.stdout
    if verdict == "rejected":
        for text in ("6.2.11", "ros-humble-rmw-fastrtps-shared-cpp",
                     "ros-humble-rmw-fastrtps-cpp"):
            assert text in result.stdout


def test_other_middleware_is_accepted(tmp_path):
    try:
        get_package_prefix("rmw_cyclonedds_cpp")
    except LookupError:
        pytest.skip("rmw_cyclonedds_cpp is not installed")
    result = subprocess.run(
        [sys.executable, "-c", VERSION_PROBE], stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=15,
        env=dict(os.environ, RMW_IMPLEMENTATION="rmw_cyclonedds_cpp",
                 ROS_LOG_DIR=str(tmp_path / "ros-log")))
    assert result.returncode == 0, result.stdout
    assert "loaded\naccepted" in result.stdout


@pytest.mark.parametrize("ros_type", [
    None, "test/msg/Typed", "rclpy_hermos_gpu_msgs/msg/GpuTensor"])
def test_unsupported_middleware_prevents_native_subscription(monkeypatch, tmp_path, ros_type):
    middleware_manifest(tmp_path, "<version>6.2.10</version>")
    monkeypatch.setattr(runtime_module, "_loaded_object_paths",
                        lambda: {tmp_path / "lib" / MIDDLEWARE})
    node = Node()
    node.default_callback_group = None
    runtime = runtime_for_test(SimpleNamespace(
        state=_native.RuntimeState.OPEN, close=lambda: None,
        create_subscription=lambda *args: pytest.fail("created raw subscription"),
        create_typed_subscription=lambda *args: pytest.fail("created typed subscription")), node)
    with pytest.raises(RuntimeError, match="has version 6.2.10"):
        if ros_type is None:
            runtime.create_subscription("/raw", lambda lease: None, depth=1, max_payload_bytes=8)
        else:
            if "Gpu" in ros_type:
                monkeypatch.setitem(sys.modules, "rclpy_hermos_gpu.runtime",
                                    SimpleNamespace(current_runtime=object))
                monkeypatch.setitem(sys.modules, "rclpy_hermos_gpu.endpoint.subscription",
                                    SimpleNamespace(TensorSubscription=object))
            monkeypatch.setattr(types, "resolve_adapter", lambda _: {"ros_type": ros_type})
            runtime.create_typed_subscription(object(), "/typed", lambda message: None, depth=1,
                                              limits=SubscriptionLimits(1, 64, 64))
    assert runtime._subscriptions == set()
    assert node.guards == []
