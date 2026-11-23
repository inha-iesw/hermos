"""A controlled native writer using only installed public Python APIs."""

import os
from pathlib import Path
import signal
import sys
import time

from .protocol import read, write


def _write_bytes(field, data):
    with field.buffer() as view:
        view[:] = data


def create(context, arguments):
    """Create endpoints before registration; send commands only after dispatch."""
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy_hermos import Node
    from sensor_msgs.msg import Image
    from std_msgs.msg import String

    output, topic, type_name = arguments
    directory = Path(output)
    message_type = {'sensor_msgs/msg/Image': Image, 'std_msgs/msg/String': String}[type_name]
    node = Node('e4_writer', context=context)
    publisher = node.create_publisher(message_type, topic,
        QoSProfile(depth=4, reliability=ReliabilityPolicy.BEST_EFFORT),
        transport='hermos', max_message_bytes=65536)
    state = dict(previous=None, published=0, ready=False, pending=None, index=0, next_send=0.)

    def progress():
        if not state['ready']:
            write(directory / 'writer-ready.json', dict(pid=os.getpid(),
                topic=node.resolve_topic_name(topic), type=type_name,
                factory_module=str(Path(__file__).resolve()),
                ipc=os.readlink('/proc/self/ns/ipc'), mnt=os.readlink('/proc/self/ns/mnt')))
            state['ready'] = True
        request = read(directory / 'writer-command.json')
        if request is None or request['id'] == state['previous']:
            return
        if request['action'] == 'snapshot':
            from ros2hermos._ioctl import self_ns_snapshot
            from rosidl_runtime_py.convert import message_to_ordereddict
            result = message_to_ordereddict(self_ns_snapshot(domain_id=context.get_domain_id()))
        elif request['action'] == 'send':
            if state['pending'] != request['id']:
                state.update(pending=request['id'], index=0, next_send=0.)
            if time.monotonic() < state['next_send']:
                return
            payload = request['messages'][state['index']]
            with publisher.borrow_message() as message:
                if message_type is String:
                    data = payload['data'].encode('utf-8')
                    message.data.resize(len(data))
                    _write_bytes(message.data, data)
                else:
                    frame_id = payload['header']['frame_id'].encode('utf-8')
                    encoding = payload['encoding'].encode('utf-8')
                    # Complete PREPARE before any write/export. Each resize
                    # invalidates child proxies; reacquire them from the root.
                    message.header.frame_id.resize(len(frame_id))
                    message.encoding.resize(len(encoding))
                    message.data.resize(len(payload['data']))
                    message.header.stamp.sec = payload['header']['stamp']['sec']
                    message.header.stamp.nanosec = payload['header']['stamp']['nanosec']
                    for key in ('height', 'width', 'is_bigendian', 'step'):
                        setattr(message, key, payload[key])
                    _write_bytes(message.header.frame_id, frame_id)
                    _write_bytes(message.encoding, encoding)
                    _write_bytes(message.data, bytes(payload['data']))
                publisher.publish(message)
            state['published'] += 1
            state['index'] += 1
            state['next_send'] = time.monotonic() + request.get('interval', 0.05)
            if state['index'] < len(request['messages']):
                return
            result = dict(published=state['published'])
        else:
            raise ValueError('unknown E4 writer command')
        state['previous'] = request['id']
        write(directory / 'writer-reply.json', dict(id=request['id'], result=result))

    node.create_timer(0.002, progress)
    return node


def main():
    """Run the same writer behind the installed standalone CPU bootstrap."""
    from rclpy.context import Context
    from rclpy.executors import SingleThreadedExecutor
    context = Context()
    context.init(args=[], initialize_logging=True)
    node = create(context, sys.argv[1:])
    stopping = False

    def stop(number, frame):
        nonlocal stopping
        stopping = True

    old = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    try:
        while context.ok() and not stopping:
            executor.spin_once(timeout_sec=0.01)
    finally:
        executor.remove_node(node)
        executor.shutdown()
        node.destroy_node()
        if context.ok():
            context.shutdown()
        for number, handler in old.items():
            signal.signal(number, handler)
    return 0
