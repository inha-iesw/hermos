"""Exercise the registered image factory with host-only stream and endpoint probes."""

from contextlib import contextmanager
import sys
from types import SimpleNamespace
import weakref

import numpy as np
import pytest
from builtin_interfaces.msg import Time
from rclpy.clock import ClockType
from rclpy.qos import DurabilityPolicy, ReliabilityPolicy

from rclpy_hermos_gpu.dds_export.image import create


@pytest.fixture
def rig(monkeypatch):
    events = []
    stream = object()
    published = []
    state = SimpleNamespace(events=events, published=published, stream=stream, active=None,
                            remap={}, destroyed=False, subscribers=1)

    @contextmanager
    def bind(value):
        assert value is stream
        state.active = value
        try:
            yield
        finally:
            state.active = None

    torch = SimpleNamespace(cuda=SimpleNamespace(Stream=lambda *, device: stream, stream=bind))
    monkeypatch.setitem(sys.modules, 'torch', torch)
    monkeypatch.setitem(sys.modules, 'rclpy_hermos_gpu_msgs.msg', SimpleNamespace(GpuTensor=object))

    class Node:
        def __init__(self, name, *, context):
            assert context is state.runtime.ros_context

        def resolve_topic_name(self, topic):
            return state.remap.get(topic, topic)

        def create_publisher(self, msg_type, topic, qos):
            state.output_qos = qos
            return SimpleNamespace(publish=published.append,
                                   get_subscription_count=lambda: state.subscribers)

        def create_subscription(self, msg_type, topic, receive, qos, *, transport, limits):
            state.receive = receive
            state.limits = limits

        def create_timer(self, period, callback, *, clock):
            state.tick = callback
            state.clock_type = clock.clock_type
            state.period = period

        def get_clock(self):
            def now():
                events.append('stamp')
                return SimpleNamespace(to_msg=lambda: Time(sec=len(events)))
            return SimpleNamespace(now=now)

        def get_logger(self):
            return SimpleNamespace(info=lambda line: setattr(state, 'summary', line))

        def destroy_node(self):
            state.destroyed = True

    import rclpy_hermos
    for name, method in vars(Node).items():
        if callable(method):
            monkeypatch.setattr(rclpy_hermos.Node, name, method)
    state.runtime = SimpleNamespace(device=0, max_message_bytes=4096, ros_context=object())
    return state


def arguments(*extra):
    return ['--input', '/tensor', '--output', '/image', '--width', '2', '--height', '2',
            '--encoding', 'rgb8', '--frame-id', 'camera', *extra]


def lease(rig, data, *, dtype=(1, 8)):
    class Tensor:
        def to(self, device, *, non_blocking):
            assert rig.active is rig.stream
            assert device == 'cpu' and non_blocking is False
            rig.events.append('D2H')
            return SimpleNamespace(numpy=lambda: data.copy())

    class Lease:
        descriptor = dict(shape=list(data.shape), dtype_code=dtype[0], dtype_bits=dtype[1])

        def as_tensor(self, *, stream):
            assert stream is rig.stream
            tensor = Tensor()
            rig.last_alias = weakref.ref(tensor)
            rig.events.append('map')
            return tensor
    return Lease()


def counters(rig):
    return {key: int(value) for key, value in
            (field.split('=') for field in rig.summary.split()[3:])}


@pytest.mark.parametrize('encoding,shape,step', [('rgb8', (2, 2, 3), 6), ('mono8', (2, 2), 2)])
def test_export_owns_pixels_and_keeps_queued_frames_at_the_steady_timer(rig, encoding, shape, step):
    node = create(rig.runtime, arguments('--encoding', encoding, '--queue-depth', '2'))
    assert rig.clock_type == ClockType.STEADY_TIME
    assert rig.period == pytest.approx(1 / 30)
    assert rig.output_qos.reliability == ReliabilityPolicy.BEST_EFFORT
    assert rig.output_qos.durability == DurabilityPolicy.VOLATILE
    base = np.arange(np.prod(shape), dtype=np.uint8).reshape(shape)
    for offset in (0, 20):
        source = base + offset
        rig.receive(lease(rig, source))
        source.fill(255)
        assert rig.last_alias() is None
    assert rig.events == ['stamp', 'map', 'D2H'] * 2
    rig.receive(lease(rig, base + 50))
    assert rig.events == ['stamp', 'map', 'D2H'] * 2
    assert rig.published == []
    rig.tick()
    assert len(rig.published) == 1
    rig.tick()
    rig.tick()
    assert len(rig.published) == 2
    for image, offset, stamp in zip(rig.published, (0, 20), (1, 4)):
        assert image.header.frame_id == 'camera'
        assert image.header.stamp.sec == stamp
        assert (image.height, image.width, image.step, image.encoding) == (2, 2, step, encoding)
        assert image.is_bigendian == 0
        assert bytes(image.data) == (base + offset).tobytes()
    rig.receive(lease(rig, base))
    node.destroy_node()
    assert counters(rig) == dict(copied=3, skipped_unsubscribed=0, skipped_pending=1, published=2,
                                 dropped_unsubscribed=0, shutdown_discarded=1)


def test_no_dds_subscriber_returns_each_lease_without_map_or_copy(rig):
    node = create(rig.runtime, arguments())
    rig.subscribers = 0
    for _ in range(5):
        held = lease(rig, np.zeros((2, 2, 3), dtype=np.uint8))
        returned = weakref.ref(held)
        rig.receive(held)
        del held
        assert returned() is None
        rig.tick()
    assert rig.events == [] and rig.published == []
    node.destroy_node()
    assert counters(rig) == dict(copied=0, skipped_unsubscribed=5, skipped_pending=0, published=0,
                                 dropped_unsubscribed=0, shutdown_discarded=0)


def test_first_input_after_a_subscriber_matches_is_published_at_the_next_tick(rig):
    create(rig.runtime, arguments())
    rig.subscribers = 0
    rig.receive(lease(rig, np.full((2, 2, 3), 1, dtype=np.uint8)))
    rig.subscribers = 1
    rig.tick()
    assert rig.published == []
    rig.receive(lease(rig, np.full((2, 2, 3), 2, dtype=np.uint8)))
    rig.tick()
    image, = rig.published
    assert bytes(image.data) == bytes([2] * 12) and image.header.stamp.sec == 1


def test_input_faster_than_output_copies_at_most_queue_depth_ahead_of_publication(rig):
    node = create(rig.runtime, arguments('--rate-hz', '5'))
    copies = 0
    for period in range(4):
        for index in range(6):  # 30 Hz input for each 5 Hz output period
            held = lease(rig, np.full((2, 2, 3), 6 * period + index, dtype=np.uint8))
            returned = weakref.ref(held)
            rig.receive(held)
            del held
            assert returned() is None
            copies = rig.events.count('D2H')
            assert 0 <= copies - len(rig.published) <= 1
        rig.tick()
    assert copies == 4
    assert [image.data[0] for image in rig.published] == [0, 6, 12, 18]
    node.destroy_node()
    assert counters(rig) == dict(copied=4, skipped_unsubscribed=0, skipped_pending=20, published=4,
                                 dropped_unsubscribed=0, shutdown_discarded=0)


def test_queued_frame_is_dropped_when_the_last_subscriber_leaves(rig):
    node = create(rig.runtime, arguments())
    rig.receive(lease(rig, np.full((2, 2, 3), 1, dtype=np.uint8)))
    rig.subscribers = 0
    rig.tick()
    assert rig.published == []
    rig.subscribers = 1
    rig.tick()
    assert rig.published == []
    rig.receive(lease(rig, np.full((2, 2, 3), 2, dtype=np.uint8)))
    rig.tick()
    image, = rig.published
    assert bytes(image.data) == bytes([2] * 12)
    node.destroy_node()
    assert counters(rig) == dict(copied=2, skipped_unsubscribed=0, skipped_pending=0, published=1,
                                 dropped_unsubscribed=1, shutdown_discarded=0)


@pytest.mark.parametrize('subscribers', [0, 1])
@pytest.mark.parametrize('shape,dtype', [
    ((3, 2, 2), (1, 8)), ((2, 2), (1, 8)), ((2, 2, 3), (0, 8)), ((2, 2, 3), (1, 16)),
])
def test_bad_descriptor_fails_peer_without_map_even_with_no_dds_subscriber(
        rig, shape, dtype, subscribers):
    create(rig.runtime, arguments())
    rig.subscribers = subscribers
    with pytest.raises(ValueError, match='must match configured shape'):
        rig.receive(lease(rig, np.zeros(shape, dtype=np.uint8), dtype=dtype))
    rig.tick()
    assert rig.events == [] and rig.published == []


@pytest.mark.parametrize('extra', [
    ('--width', '0'), ('--width', '2147483648'), ('--height', '4096'),
    ('--rate-hz', 'nan'), ('--rate-hz', '1e30'), ('--rate-hz', '1e-30'),
    ('--queue-depth', '0'), ('--queue-depth', '4294967296'),
])
def test_configuration_rejected_before_subscribing(rig, extra):
    with pytest.raises((ValueError, SystemExit)):
        create(rig.runtime, arguments(*extra))
    assert not hasattr(rig, 'receive')


def test_remapped_topic_collision_releases_partially_built_node(rig):
    rig.remap['/image'] = '/tensor'
    with pytest.raises(ValueError, match='distinct'):
        create(rig.runtime, arguments())
    assert rig.destroyed and not hasattr(rig, 'receive')
