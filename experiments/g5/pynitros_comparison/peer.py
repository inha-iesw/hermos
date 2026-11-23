"""Registered PyNITROS GPU peer using the same G5 pacing and checksum workload."""

import argparse
import json
import os
from pathlib import Path
import select
import signal
import sys
import time

from .transport import (PublisherTransport, SubscriberTransport, competitor_modules,
                        private_shm_inventory, sequence_from_frame_id, validate_config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--role', required=True, choices=('publisher', 'subscriber'))
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if (not args.config.is_absolute() or not args.output.is_absolute() or
            os.environ.get('LD_PRELOAD')):
        parser.error('absolute paths and a non-preloaded PyNITROS peer are required')
    if not all(os.environ.get(key) for key in ('G3_RECOVERY_MANIFEST', 'G3_RECOVERY_ACK')):
        raise RuntimeError('PyNITROS benchmark requires its registered private supervisor')
    config = json.loads(args.config.read_text())
    validate_config(config)

    import torch
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.signals import SignalHandlerOptions
    from experiments.g5.cpu_latency.peer import emit, observe_sample_boundary, register, snapshot
    from experiments.g5.cpu_latency.provenance import mapped_objects
    from experiments.g5.gpu_fanout.vanilla_peer import validate_checksum

    size, total = config['size'], config['warmup'] + config['samples']
    torch.cuda.set_device(0)
    stream = torch.cuda.Stream(device=0) if args.role == 'subscriber' else None
    completion = torch.cuda.Event(enable_timing=False) if args.role == 'subscriber' else None
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = Node(f'g5_pynitros_{args.role}_{os.getpid()}')
    executor = SingleThreadedExecutor(context=node.context)
    executor.add_node(node)
    qos = QoSProfile(depth=config['depth'], reliability=ReliabilityPolicy.BEST_EFFORT)
    records = []
    report = dict(config=config, role=args.role, pid=os.getpid(), samples=records,
                  resource_diagnostics=False, time_namespace=os.readlink('/proc/self/ns/time'),
                  diagnostic_dtoh_bytes_per_sample=16 if args.role == 'subscriber' else 0,
                  torch_version=torch.__version__, cuda_version=torch.version.cuda,
                  device_name=torch.cuda.get_device_name(0),
                  callback_boundary='PyNITROS user callback after ready wait and mapping',
                  registration_scope='no supervisor-managed Hermos resources',
                  private_shm_before=private_shm_inventory())
    ready = started = finished = stopped = False
    pending = b''
    endpoint = None

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    def boundary(sequence):
        observe_sample_boundary(report, sequence, warmup=config['warmup'],
                                samples=config['samples'])

    def callback(view):
        entered = time.monotonic_ns()
        view.set_stream(int(stream.cuda_stream))
        with torch.cuda.stream(stream):
            tensor = torch.as_tensor(view, device='cuda:0', dtype=torch.uint8).reshape(-1)
            if tensor.numel() != size:
                raise RuntimeError('unexpected PyNITROS GPU payload layout')
            checksum = tensor.sum(dtype=torch.int64)
            completion.record(stream)
        completion.synchronize()
        gpu_done = time.monotonic_ns()
        with torch.cuda.stream(stream):
            header = tensor[:8].view(torch.int64)
            sequence = int(header.item())
            actual = int(checksum.item())
        validate_checksum(sequence, actual, size=size, total=total,
                          message_sequence=sequence_from_frame_id(view.get_frame_id()))
        del header, checksum, tensor
        records.append([sequence, entered, gpu_done])
        boundary(sequence)

    def publish_one():
        sequence = len(records)
        fill_started = time.monotonic_ns()
        with torch.cuda.stream(endpoint.stream):
            endpoint.input_tensor.fill_(sequence % 251)
            endpoint.input_tensor[:8].view(torch.int64).fill_(sequence)
        published = time.monotonic_ns()
        endpoint.publish(sequence)
        returned = time.monotonic_ns()
        records.append([sequence, fill_started, published, returned])
        boundary(sequence)
        if len(records) == total:
            emit('SENT', count=len(records))

    def commands():
        nonlocal ready, started, finished, pending
        if not ready:
            report['resources_before'] = snapshot()
            report['loaded_objects'] = mapped_objects()
            report['competitor_modules'] = competitor_modules()
            report['pynitros_before'] = endpoint.manifest()
            report['private_shm_ready'] = private_shm_inventory()
            ready = True
            emit('READY', pid=os.getpid())
        if select.select([sys.stdin], [], [], 0)[0]:
            chunk = os.read(sys.stdin.fileno(), 4096)
            if not chunk:
                raise RuntimeError('measurement control closed before supervisor shutdown')
            pending += chunk
        while b'\n' in pending:
            raw, pending = pending.split(b'\n', 1)
            command = raw.decode().strip()
            if command == 'start' and args.role == 'publisher' and not started and not finished:
                started = True
            elif command == 'connections' and args.role == 'subscriber' and not finished:
                emit('CONNECTED', count=node.count_publishers(config['topic']))
            elif command == 'count' and args.role == 'subscriber' and not finished:
                emit('COUNT', count=len(records))
            elif command == 'finish' and not finished:
                if args.role == 'publisher' and len(records) != total:
                    raise RuntimeError('cannot finish an incomplete publication run')
                endpoint.stop_receiving()
                report['resources_after'] = snapshot()
                report['pynitros_after'] = endpoint.manifest()
                report['competitor_modules'] = competitor_modules()
                with args.output.open('x') as output:
                    json.dump(report, output, indent=2)
                finished = True
                emit('SAVED', count=len(records))
            else:
                raise ValueError(f'unexpected {args.role} command: {command}')
        if args.role == 'publisher' and started and not finished and len(records) < total:
            publish_one()

    cleanup = dict(status='fail', role=args.role, pid=os.getpid(), resources_closed=False,
                   reset_used=False, registration_scope=report['registration_scope'],
                   owned_resources=[], after_close_present=[])
    try:
        endpoint = (PublisherTransport(node, config, qos) if args.role == 'publisher' else
                    SubscriberTransport(node, config, qos, callback))
        cleanup['owned_resources'] = endpoint.resources
        node.create_timer(config['period_ns'] / 1e9 if args.role == 'publisher' else .005, commands)
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        register()  # Empty inventory means no supervisor-managed Hermos resources.
        while not stopped:
            executor.spin_once(timeout_sec=.05)
        if not finished:
            raise RuntimeError('measurement interrupted before reports were saved')
    finally:
        try:
            executor.shutdown(timeout_sec=3)
            executor.remove_node(node)
            if endpoint is not None:
                endpoint.close()
                cleanup['resources_closed'] = endpoint.closed
                cleanup['after_close_present'] = [
                    item['path'] for item in endpoint.resources if Path(item['path']).exists()]
            cleanup['status'] = 'pass' if finished and cleanup['resources_closed'] else 'fail'
        except Exception as error:
            cleanup['error'] = repr(error)
            raise
        finally:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()
            cleanup['private_shm_after'] = private_shm_inventory()
            with args.output.with_suffix('.cleanup.json').open('x') as output:
                json.dump(cleanup, output, indent=2)
    emit('STOPPED')


if __name__ == '__main__':
    main()
