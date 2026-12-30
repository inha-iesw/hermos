"""Bounded GPU timing peers hosted by the existing registered G4 launcher."""

import json
import importlib
import os
from pathlib import Path
import select
import sys
import time

import torch
from rclpy.qos import QoSProfile, ReliabilityPolicy

from experiments.g5.cpu_latency.peer import (
    emit, observe_sample_boundary, snapshot, warmup_snapshot_due)
from experiments.g5.cpu_latency.provenance import mapped_objects, require_uninstrumented
from experiments.g5.gpu_latency.costs.readiness import readiness_observer
from rclpy_hermos_gpu_msgs.msg import GpuTensor


def factory(runtime, arguments, *, observer=None):
    """Create one peer; registration, execution and teardown belong to the launcher.

    Arguments are role, configuration JSON path and fresh result JSON path.
    Consumer completion ends at a synchronized read-only GPU checksum. Two scalar
    DtoH diagnostics follow that timestamp and are excluded from its duration.
    Their 16 bytes per publication are explicit and are not payload staging.
    An optional diagnostic observer adds clocks only in separately labeled runs.
    """
    if len(arguments) != 3 or arguments[0] not in ('publisher', 'subscriber'):
        raise ValueError('expected publisher/subscriber, configuration path, output path')
    if not all(os.environ.get(key) for key in ('G3_RECOVERY_MANIFEST', 'G3_RECOVERY_ACK')):
        raise RuntimeError('GPU benchmark requires its registered supervisor')
    role, config_name, output_name = arguments
    config_path, output_path = Path(config_name), Path(output_name)
    if not config_path.is_absolute() or not output_path.is_absolute():
        raise ValueError('configuration and output paths must be absolute')
    config = json.loads(config_path.read_text())
    transport = config['descriptor_transport']
    require_uninstrumented(importlib.import_module('rclpy_hermos_gpu._native'))
    if transport == 'dds':
        from rclpy.node import Node
        from .dds_endpoint import DDSPublisher, DDSSubscription
        if os.environ.get('LD_PRELOAD'):
            raise RuntimeError('DDS descriptor baseline must not preload Hermos')
    elif transport == 'hermos':
        from rclpy_hermos import Node, SubscriptionLimits, _native
        require_uninstrumented(_native)
    else:
        raise ValueError('unsupported GPU descriptor transport')
    for key, minimum in (('size', 1024), ('samples', 1), ('warmup', 0), ('period_ns', 1)):
        if type(config[key]) is not int or config[key] < minimum:
            raise ValueError(f'{key} must be an integer >= {minimum}')
    total_count = config['warmup'] + config['samples']
    if total_count >= 2**63:
        raise ValueError('sequence must fit a nonnegative int64')
    size = config['size']
    node = Node(f'g5_gpu_{role}_{os.getpid()}', context=runtime.ros_context)
    if config.get('serial_close'):
        from experiments.g5.gpu_fanout.diagnostics.close import guard_node
        guard_node(node, config, config_path, output_path)
    stream = torch.cuda.Stream(device=runtime.device)
    blocking = role == 'subscriber' and config.get('blocking', False)
    completion = torch.cuda.Event(blocking=blocking) if role == 'subscriber' else None
    packed = None
    fill = None
    if role == 'publisher' and config.get('packed_fill'):
        from experiments.g5.gpu_fanout.native.fastpath.runtime import PackedFill
        fill = PackedFill(torch, stream, config['fast_id'])
    if role == 'subscriber' and config.get('packed_sum'):
        from experiments.g5.gpu_fanout.native.fastpath.runtime import PackedSum
        packed = PackedSum(torch, stream, config['fast_id'])
    # These caller-owned objects must outlive every pending owner during shutdown.
    node.gpu_benchmark_stream = stream
    node.gpu_benchmark_completion = completion
    qos = QoSProfile(depth=config['depth'], reliability=ReliabilityPolicy.BEST_EFFORT)
    records = []
    report = dict(config=config, role=role, pid=os.getpid(), samples=records,
                  resource_diagnostics=config.get('resource_diagnostics', False),
                  time_namespace=os.readlink('/proc/self/ns/time'),
                  diagnostic_dtoh_bytes_per_sample=16 if role == 'subscriber' else 0)
    observe_ready = readiness_observer(report, stream, completion)
    nvtx = torch.cuda.nvtx if config.get('nsys_trace') else None
    ready = started = finished = False
    pending = b''

    def sample_boundary(sequence):
        if (warmup_snapshot_due(report, sequence, config['warmup']) or
                sequence == total_count - 1):
            runtime.poll()
        for boundary in observe_sample_boundary(
                report, sequence, warmup=config['warmup'], samples=config['samples'],
                resource_diagnostics=config.get('resource_diagnostics', False)):
            report['runtime_' + boundary] = runtime.stats

    def callback(lease):
        if observer is not None:
            observer.begin()
        if nvtx:
            nvtx.range_push(f'g5.read.{len(records)}')
        entered = time.monotonic_ns()
        tensor = lease.as_tensor(stream=stream)
        if tuple(tensor.shape) != (size,) or tensor.dtype != torch.uint8:
            raise RuntimeError('unexpected GPU payload layout')
        with torch.cuda.stream(stream):
            if observe_ready is not None:
                observe_ready()
            if nvtx:
                nvtx.mark('g5.sum')
            checksum = packed(tensor) if packed is not None else tensor.sum(dtype=torch.int64)
            completion.record(stream)
        if observer is None:
            completion.synchronize()
        else:
            observer.call('gpu_completion_wait', completion.synchronize)
        gpu_done = time.monotonic_ns()
        if nvtx:
            nvtx.range_pop()
        # Only these scalar diagnostics copy to the host, after the timed GPU read.
        with torch.cuda.stream(stream):
            header = tensor[:8].view(torch.int64)
            sequence = int(header.item())
            actual_sum = int(checksum.item())
        if sequence < 0 or sequence >= total_count:
            raise RuntimeError('GPU sequence is outside the scheduled range')
        expected_sum = ((size - 8) * (sequence % 251) +
                        sum(sequence.to_bytes(8, 'little')))
        if actual_sum != expected_sum:
            raise RuntimeError(f'GPU checksum mismatch for sequence {sequence}')
        del header, checksum, tensor
        records.append([sequence, entered, gpu_done])
        if observer is not None:
            observer.end(sequence)
        sample_boundary(sequence)

    if transport == 'dds':
        endpoint = (DDSPublisher(node, config['topic'], qos, runtime) if role == 'publisher' else
                    DDSSubscription(node, config['topic'], callback, qos, runtime))
    elif role == 'publisher':
        endpoint = node.create_publisher(
            GpuTensor, config['topic'], qos, transport='hermos',
            max_message_bytes=config['descriptor_bytes'])
    else:
        endpoint = node.create_subscription(
            GpuTensor, config['topic'], callback, qos, transport='hermos',
            limits=SubscriptionLimits(config['max_reads'], config['max_retained_bytes'],
                                      config['descriptor_bytes']))

    if role == 'publisher' and config.get('capacity'):
        report['pool_full'] = []

    def publish_one():
        sequence = len(records)
        if observer is not None:
            observer.begin()
        if nvtx:
            nvtx.range_push(f'g5.publish.{sequence}')
        fill_started = time.monotonic_ns()
        try:
            borrowed = endpoint.borrow_tensor((size,), torch.uint8, f'cuda:{runtime.device}', stream)
        except RuntimeError as error:
            # A skipped timer tick invalidates capacity even if every ID eventually arrives.
            # Never retry a failed publication or a committed generation.
            if not config.get('capacity') or str(error) != 'GPU pool full':
                raise
            report['pool_full'].append([sequence, fill_started])
            if len(report['pool_full']) > total_count * 2:
                raise RuntimeError('persistent GPU pool exhaustion') from error
            return
        with borrowed as loan:
            tensor = loan.as_tensor()
            if observer is not None:
                fill_commands_started = time.monotonic_ns()
            with torch.cuda.stream(stream):
                if fill is None:
                    tensor.fill_(sequence % 251)
                    header = tensor[:8].view(torch.int64)
                    header.fill_(sequence)
                    del header
                else:
                    fill(tensor, sequence)
            # Public publish rejects surviving writable aliases.
            del tensor
            published = time.monotonic_ns()
            if observer is not None:
                observer.record_span('fill_and_alias_release', fill_commands_started, published)
            endpoint.publish(loan)
            returned = time.monotonic_ns()
        if nvtx:
            nvtx.range_pop()
        records.append([sequence, fill_started, published, returned])
        if observer is not None:
            observer.end(sequence)
        sample_boundary(sequence)
        if len(records) == total_count:
            emit('SENT', count=len(records))

    def commands():
        nonlocal ready, started, finished, pending
        if not runtime.registered:
            raise RuntimeError('GPU dispatch started before supervisor registration')
        if not ready:
            report['resources_before'] = snapshot()
            report['runtime_before'] = runtime.stats
            report['torch_version'] = torch.__version__
            report['cuda_version'] = torch.version.cuda
            report['device_name'] = torch.cuda.get_device_name(runtime.device)
            report['loaded_objects'] = mapped_objects()
            ready = True
            emit('READY', pid=os.getpid())
        if select.select([sys.stdin], [], [], 0)[0]:
            chunk = os.read(sys.stdin.fileno(), 4096)
            if not chunk:
                raise RuntimeError('GPU measurement control closed before launcher shutdown')
            pending += chunk
        while b'\n' in pending:
            raw, pending = pending.split(b'\n', 1)
            command = raw.decode().strip()
            if command == 'start' and role == 'publisher' and not started and not finished:
                started = True
            elif command == 'connections' and role == 'subscriber' and not finished:
                emit('CONNECTED', count=endpoint.publisher_count)
            elif command == 'count' and role == 'subscriber' and not finished:
                emit('COUNT', count=len(records))
            elif command == 'finish' and not finished:
                if role == 'publisher' and len(records) != total_count:
                    raise RuntimeError('cannot finish an incomplete GPU publication run')
                runtime.poll()
                report['resources_after'] = snapshot()
                report['runtime_after'] = runtime.stats
                if packed is not None:
                    report['packed_calls'] = packed.calls
                if fill is not None:
                    report['fill_calls'] = fill.calls
                if blocking:
                    report['blocking_wait'] = True
                if role == 'publisher' and config.get('arm') in ('W', 'D'):
                    report['publisher_counts'] = _native._g5_publisher_counts()
                if observer is not None:
                    observer.save(output_path, config, role)
                with output_path.open('x') as output:
                    json.dump(report, output, indent=2)
                finished = True
                emit('SAVED', count=len(records))
            else:
                raise ValueError(f'unexpected {role} command: {command}')
        if role == 'publisher' and started and not finished and len(records) < total_count:
            publish_one()

    node.create_timer(config['period_ns'] / 1e9 if role == 'publisher' else 0.005, commands)
    return node
