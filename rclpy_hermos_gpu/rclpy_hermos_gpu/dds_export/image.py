"""Registered consumer of dense uint8 GPU frames for a separate DDS Image topic."""

import argparse
from collections import deque
import math

from rclpy.clock import Clock, ClockType
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy_hermos import Node, SubscriptionLimits
from sensor_msgs.msg import Image


_UINT32_MAX = (1 << 32) - 1
_UINT8 = (1, 8)  # GpuTensor dtype_code and dtype_bits
# Native CPU queue admission counts the descriptor root and its dynamic fields.
# These image descriptors have at most three dimensions, independent of pixel count.
_DESCRIPTOR_BYTES = 4096


def create(runtime, args):
    """Create a fixed-format observer for hermos_gpu_peer, before its registration ACK.

    --width, --height, --encoding and --frame-id specify the output Image.
    GpuTensor contains no acquisition time, so each Image uses the ROS clock
    at observation. The steady timer publishes at most one queued frame per tick.
    Every input's descriptor must match the configured format. An input is
    mapped and copied only while the DDS output has a matched subscription
    and the queue has room; other inputs are returned without a GPU read.
    """
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--width', required=True, type=int)
    parser.add_argument('--height', required=True, type=int)
    parser.add_argument('--encoding', required=True, choices=('mono8', 'rgb8'))
    parser.add_argument('--frame-id', required=True)
    parser.add_argument('--queue-depth', type=int, default=1)
    parser.add_argument('--rate-hz', type=float, default=30.0)
    config = parser.parse_args(args)
    channels = 1 if config.encoding == 'mono8' else 3
    size = config.width * config.height * channels
    if (min(config.width, config.height) < 1
            or size > min(_UINT32_MAX, runtime.max_message_bytes)):
        raise ValueError('image dimensions exceed the GPU or ROS Image data size limit')
    if not 1 <= config.queue_depth <= _UINT32_MAX:
        raise ValueError('queue-depth must be a positive uint32')
    if not math.isfinite(config.rate_hz) or config.rate_hz <= 0:
        raise ValueError('rate-hz must be finite and positive')
    period = 1.0 / config.rate_hz
    if not 1 <= period * 1e9 < (1 << 63):
        raise ValueError('rate-hz must yield a positive int64 nanosecond timer period')
    if not config.input or not config.output or '\0' in config.frame_id:
        raise ValueError('input/output must be non-empty and frame-id must not contain NUL')

    node = _ImageExporter(context=runtime.ros_context, depth=config.queue_depth)
    try:
        node.configure(runtime, config, channels, period)
    except BaseException:
        node.destroy_node()
        raise
    return node


class _ImageExporter(Node):
    def __init__(self, *, context, depth):
        super().__init__('gpu_image_export', context=context)
        self._pending = deque(maxlen=depth)
        self._copied = 0
        self._skipped_unsubscribed = 0
        self._skipped_pending = 0
        self._published = 0
        self._dropped = 0
        self._reported = False

    def configure(self, runtime, config, channels, period):
        import torch
        from rclpy_hermos_gpu_msgs.msg import GpuTensor

        if self.resolve_topic_name(config.input) == self.resolve_topic_name(config.output):
            raise ValueError('GPU input and DDS output must resolve to distinct topics')
        shape = ((config.height, config.width) if channels == 1
                 else (config.height, config.width, channels))
        # The registered launcher drains native events before it destroys this node.
        self._stream = torch.cuda.Stream(device=runtime.device)
        qos = QoSProfile(depth=config.queue_depth, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        publisher = self.create_publisher(Image, config.output, qos)

        def receive(lease):
            # The descriptor identifies an incompatible stream without a GPU read, so a
            # misconfigured peer fails on its first input even with no DDS reader. The
            # native map admits only dense row-major strides.
            descriptor = lease.descriptor
            if (tuple(descriptor['shape']) != shape
                    or (descriptor['dtype_code'], descriptor['dtype_bits']) != _UINT8):
                raise ValueError('GPU image must match configured shape and uint8 dtype')
            # A skipped lease is never mapped or retained: it returns with this
            # callback and holds no GPU read on the producer's block.
            if not publisher.get_subscription_count():
                self._skipped_unsubscribed += 1
                return
            if len(self._pending) == self._pending.maxlen:
                self._skipped_pending += 1
                return
            stamp = self.get_clock().now().to_msg()
            tensor = lease.as_tensor(stream=self._stream)
            try:
                with torch.cuda.stream(self._stream):
                    host = tensor.to('cpu', non_blocking=False)
            finally:
                del tensor
            image = Image(height=config.height, width=config.width, encoding=config.encoding,
                          is_bigendian=0, step=config.width * channels)
            image.header.stamp = stamp
            image.header.frame_id = config.frame_id
            image.data.frombytes(memoryview(host.numpy()).cast('B'))
            self._pending.append(image)
            self._copied += 1

        def dispatch():
            if not self._pending:
                return
            if not publisher.get_subscription_count():
                # Frames copied for a reader that has left are not kept for the next one.
                self._dropped += len(self._pending)
                self._pending.clear()
                return
            publisher.publish(self._pending[0])
            self._pending.popleft()
            self._published += 1

        self.create_timer(period, dispatch, clock=Clock(clock_type=ClockType.STEADY_TIME))
        limits = SubscriptionLimits(config.queue_depth, config.queue_depth * _DESCRIPTOR_BYTES,
                                    _DESCRIPTOR_BYTES)
        self.create_subscription(GpuTensor, config.input, receive, qos,
                                 transport='hermos', limits=limits)

    def destroy_node(self):
        if not self._reported:
            self.get_logger().info(
                f'GPU image export copied={self._copied} '
                f'skipped_unsubscribed={self._skipped_unsubscribed} '
                f'skipped_pending={self._skipped_pending} published={self._published} '
                f'dropped_unsubscribed={self._dropped} shutdown_discarded={len(self._pending)}')
            self._reported = True
            self._pending.clear()
        return super().destroy_node()
