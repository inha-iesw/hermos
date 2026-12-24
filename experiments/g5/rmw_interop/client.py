"""Measure a single rclpy client against the WP8 C++ echo node."""

import array
import csv
import json
import os
from pathlib import Path
import sys
from time import monotonic, monotonic_ns, process_time_ns

import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.utilities import get_rmw_implementation_identifier
from sensor_msgs.msg import Image
from std_msgs.msg import UInt64


def exercise(node, executor, topic, warmup, samples):
    if topic == 'image':
        outgoing = Image(width=640, height=480, encoding='rgb8', step=1920,
                         data=array.array('B', range(256)) * 3600)
        outgoing.header.frame_id = 'front'
    else:
        outgoing = UInt64()
    pub = node.create_publisher(type(outgoing), topic + '/in', 10)
    inbox = []

    def receive(message):
        inbox.append((monotonic_ns(), message))

    sub = node.create_subscription(type(outgoing), topic + '/out', receive, 10)
    deadline = monotonic() + 8
    while pub.get_subscription_count() != 1 or node.count_publishers(topic + '/out') != 1:
        if monotonic() >= deadline:
            raise TimeoutError(f'{topic} discovery timed out')
        executor.spin_once(timeout_sec=0.01)

    # The remote writer can discover us after we have discovered it. Only
    # the unmeasured sequence-zero probe is allowed to retry.
    while not inbox:
        if monotonic() >= deadline:
            raise TimeoutError(f'{topic} echo handshake failed')
        pub.publish(outgoing)
        executor.spin_once(timeout_sec=0.1)
    if inbox.pop()[1] != outgoing:
        raise ValueError(f'{topic} invalid probe')

    rows = []
    for sequence in range(1, warmup + samples + 1):
        if topic == 'image':
            outgoing.header.stamp.nanosec = sequence
            outgoing.data[0] = sequence & 0xff
            outgoing.data[-1] = (sequence >> 8) & 0xff
        else:
            outgoing.data = sequence
        if sequence == warmup + 1:
            start_cpu = process_time_ns()
            start = monotonic_ns()
        before = monotonic_ns()
        pub.publish(outgoing)
        returned = monotonic_ns()
        while True:
            if monotonic_ns() - before >= 5_000_000_000:
                raise TimeoutError(f'{topic} missing reply {sequence}')
            executor.spin_once(timeout_sec=0.1)
            if inbox:
                arrived, reply = inbox.pop()
                actual = reply.header.stamp.nanosec if topic == 'image' else reply.data
                if sequence == 1 and actual == 0:
                    continue
                break
        if actual != sequence or reply != outgoing:
            raise ValueError(f'{topic} out of order or corrupt response {actual} at {sequence}')
        if sequence > warmup:
            rows.append((topic, sequence, returned - before, arrived - before))
    elapsed = monotonic_ns() - start
    cpu = process_time_ns() - start_cpu
    executor.spin_once(timeout_sec=0.025)
    if inbox:
        raise ValueError(f'{topic} duplicate at end of trial')
    node.destroy_subscription(sub)
    node.destroy_publisher(pub)
    return rows, dict(received=len(rows), warmup=warmup, elapsed_ns=elapsed, python_cpu_ns=cpu,
                      effective_hz=1e9 * samples / elapsed)


def main(directory, namespace, warmup, samples):
    rclpy.init(args=[])
    node = rclpy.create_node('client', namespace=namespace)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    rmw = get_rmw_implementation_identifier()
    metadata = dict(rmw=rmw, domain=node.context.get_domain_id(),
                    affinity=sorted(os.sched_getaffinity(0)))
    try:
        if rmw != os.environ['RMW_IMPLEMENTATION']:
            raise RuntimeError(f'unexpected RMW {rmw}')
        with (directory / 'samples.csv').open('x', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['topic', 'sequence', 'publish_ns', 'roundtrip_ns'])
            for topic in ('fixed', 'image'):
                rows, metadata[topic] = exercise(node, executor, topic, warmup, samples)
                writer.writerows(rows)
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.shutdown()
    (directory / 'client.json').write_text(json.dumps(metadata, indent=2) + '\n')


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
