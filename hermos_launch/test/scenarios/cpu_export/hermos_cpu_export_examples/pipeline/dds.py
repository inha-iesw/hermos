"""Outside DDS observer; it never imports the native payload runtime."""

import argparse
import os
from pathlib import Path
import signal
import time

from .protocol import write


def image_record(message):
    """Preserve every Image field, including padding bytes and timestamp precision."""
    return dict(header=dict(stamp=dict(sec=message.header.stamp.sec,
        nanosec=message.header.stamp.nanosec), frame_id=message.header.frame_id),
        height=message.height, width=message.width, encoding=message.encoding,
        is_bigendian=message.is_bigendian, step=message.step, data=list(message.data))


def main():
    """Record DDS delivery and discovery until the owning test requests SIGINT."""
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import Image
    from std_msgs.msg import String

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('topic')
    parser.add_argument('output', type=Path)
    parser.add_argument('--type', default='sensor_msgs/msg/Image',
                        choices=('sensor_msgs/msg/Image', 'std_msgs/msg/String'))
    args = parser.parse_args()
    assert not os.environ.get('LD_PRELOAD')
    context = Context()
    context.init(args=[])
    node = Node('e4_dds_probe', context=context)
    records = []
    state = dict(pid=os.getpid(), module=str(Path(__file__).resolve()),
                 preload=os.environ.get('LD_PRELOAD', ''), received=records,
                 received_at=[], publishers=[], subscribers=[], ipc=os.readlink('/proc/self/ns/ipc'))
    stopping = False

    def stop(number, frame):
        nonlocal stopping
        stopping = True

    def receive(message):
        state['received_at'].append(time.monotonic())
        records.append(image_record(message) if args.type == 'sensor_msgs/msg/Image'
                       else dict(data=message.data))

    message_type = Image if args.type == 'sensor_msgs/msg/Image' else String
    node.create_subscription(message_type, args.topic, receive,
                             QoSProfile(depth=128, reliability=ReliabilityPolicy.BEST_EFFORT))
    old = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    started = time.monotonic()
    try:
        while not stopping and time.monotonic() - started < 90:
            executor.spin_once(timeout_sec=0.02)
            state['publishers'] = [item.node_name for item in node.get_publishers_info_by_topic(args.topic)]
            state['subscribers'] = [item.node_name for item in node.get_subscriptions_info_by_topic(args.topic)]
            write(args.output, state)
    finally:
        executor.remove_node(node)
        executor.shutdown()
        node.destroy_node()
        context.shutdown()
        for number, handler in old.items():
            signal.signal(number, handler)
    return 0
