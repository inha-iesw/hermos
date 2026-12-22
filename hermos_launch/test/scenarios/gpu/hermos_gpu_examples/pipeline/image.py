"""Generate a finite GPU image sequence after the external DDS tools are ready."""

import math
import os
from pathlib import Path
import signal
from threading import Timer
import time


def publish_pending(endpoint, stream, directory):
    """Commit a gated GPU write while an outside reader is already matched."""
    import torch
    from rclpy_hermos_gpu import _native

    with endpoint.borrow_tensor((2, 3, 3), torch.uint8, stream.device, stream) as loan:
        tensor = loan.as_tensor()
        with torch.cuda.stream(stream):
            torch.arange(100, 118, out=tensor.view(-1))
        stream.synchronize()  # Warm this kernel and leave distinguishable old pixels.
        gate = _native._TestGate(stream.cuda_stream)
        # This releases the GPU stream even if a CUDA operation unexpectedly
        # synchronizes inside publish, or the outside test disappears.
        watchdog = Timer(12, gate.release)
        watchdog.daemon = True
        watchdog.start()
        try:
            with torch.cuda.stream(stream):
                torch.arange(0, 18, out=tensor.view(-1))
            alias = tensor.detach()
            del tensor
            try:
                endpoint.publish(loan)
            except RuntimeError as error:
                if 'alias' not in str(error):
                    raise
            else:
                raise AssertionError('published despite a live writable alias')
            del alias
            endpoint.publish(loan)
            (directory / 'published-pending').touch(exist_ok=False)
            while not (directory / 'release').exists():
                if not watchdog.is_alive():
                    raise RuntimeError('producer stream gate timed out')
                time.sleep(0.01)
        finally:
            gate.release()
            watchdog.cancel()
            watchdog.join()


def writer(runtime, arguments):
    import torch
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy_hermos import Node
    from rclpy_hermos_gpu_msgs.msg import GpuTensor

    directory, encoding = arguments
    directory = Path(directory)
    shape = (2, 3) if encoding == 'mono8' else (2, 3, 3)
    node = Node('image_writer', context=runtime.ros_context)
    stream = torch.cuda.Stream(device=runtime.device)
    node.image_stream = stream
    endpoint = node.create_publisher(GpuTensor, '/camera/tensor',
        QoSProfile(depth=4, reliability=ReliabilityPolicy.BEST_EFFORT),
        transport='hermos', max_message_bytes=4096)
    index = 0

    def tick():
        nonlocal index
        if (directory / 'stop').exists():
            os.kill(os.getpid(), signal.SIGTERM)
            return
        if index == 16 or not (directory / 'send').exists():
            return
        if (directory / 'gate-first').exists():
            if index == 0:
                publish_pending(endpoint, stream, directory)
                index = 1
            return
        with endpoint.borrow_tensor(shape, torch.uint8, f'cuda:{runtime.device}', stream) as loan:
            tensor = loan.as_tensor()
            start = index * 11
            with torch.cuda.stream(stream):
                torch.arange(start, start + math.prod(shape), out=tensor.view(-1))
            del tensor
            endpoint.publish(loan)
        index += 1
        if index == 8:
            (directory / 'half-sent').touch(exist_ok=False)
        if index == 16:
            (directory / 'sent').touch(exist_ok=False)

    node.create_timer(0.15, tick)
    return node


def controlled_exporter(runtime, arguments):
    """Exercise the installed exporter's normal drain from inside its own process."""
    from rclpy_hermos_gpu.dds_export.image import create

    stop = Path(arguments[0]) / 'stop-exporter'
    node = create(runtime, arguments[1:])

    def check_stop():
        if stop.exists():
            os.kill(os.getpid(), signal.SIGTERM)

    node.create_timer(0.02, check_stop)
    return node


def reader(runtime, arguments):
    """Check every GPU frame across the exporter's exit, recording receive times."""
    import torch
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy_hermos import Node, SubscriptionLimits
    from rclpy_hermos_gpu_msgs.msg import GpuTensor
    from .peer import write_proof

    directory = Path(arguments[0])
    node = Node('image_reader', context=runtime.ros_context)
    stream = node.image_stream = torch.cuda.Stream(device=runtime.device)
    received = []

    def receive(lease):
        arrival = time.monotonic_ns()
        tensor = lease.as_tensor(stream=stream)
        start = len(received) * 11
        with torch.cuda.stream(stream):
            expected = torch.arange(start, start + tensor.numel(), dtype=torch.uint8, device=stream.device)
            if not torch.equal(tensor.view(-1), expected):
                raise RuntimeError('missing or corrupt GPU frame')
        received.append(arrival)
        write_proof(directory / 'received.json', received)

    node.create_subscription(GpuTensor, '/camera/tensor', receive,
        QoSProfile(depth=4, reliability=ReliabilityPolicy.BEST_EFFORT),
        transport='hermos', limits=SubscriptionLimits(4, 16384, 4096))
    return node
