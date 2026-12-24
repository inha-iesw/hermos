"""Executor context selection and shutdown across independent ROS contexts."""

from threading import Event, Thread
from time import monotonic

import rclpy
from rclpy.context import Context
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from std_msgs.msg import UInt64
from std_srvs.srv import SetBool


def test_default_executor_spins_node_from_another_context(ros_env):
    rclpy.init(args=[])
    other = Context()
    other.init(args=[])
    node = rclpy.create_node('other_context', context=other)
    try:
        assert rclpy.get_global_executor().context is not other
        received = []
        node.create_subscription(UInt64, 'numbers', received.append, 10)
        pub = node.create_publisher(UInt64, 'numbers', 10)

        def echo(request, response):
            response.success = request.data
            return response

        node.create_service(SetBool, 'echo', echo)
        client = node.create_client(SetBool, 'echo')
        deadline = monotonic() + 5
        while not pub.get_subscription_count() or not client.service_is_ready():
            assert monotonic() < deadline
            rclpy.spin_once(node, timeout_sec=0.05)
        pub.publish(UInt64(data=42))
        future = client.call_async(SetBool.Request(data=True))
        while not received or not future.done():
            assert monotonic() < deadline
            rclpy.spin_once(node, timeout_sec=0.05)
        assert [message.data for message in received] == [42]
        assert future.result().success
    finally:
        node.destroy_node()
        other.shutdown()
        rclpy.shutdown()


def test_shutdown_while_waiting_and_restart(ros_env):
    for _ in range(3):
        context = Context()
        context.init(args=[])
        node = rclpy.create_node('waiting', context=context)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        started = Event()
        stopped = Event()
        errors = []

        def run():
            try:
                executor.spin()
            except ExternalShutdownException:
                pass
            except Exception as error:
                errors.append(error)
            finally:
                stopped.set()

        executor.create_task(started.set)
        worker = Thread(target=run, daemon=True)
        worker.start()
        try:
            assert started.wait(3)
            assert not stopped.wait(0.05)
        finally:
            context.shutdown()
            worker.join(timeout=3)
            executor.shutdown(timeout_sec=1)
            node.destroy_node()
        assert not worker.is_alive()
        assert not errors
