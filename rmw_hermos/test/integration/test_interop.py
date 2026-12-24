"""V-21/22. Exercise both directions with an independently selected C++ process."""

import os
from select import select
import signal
import subprocess
from time import monotonic

from action_msgs.msg import GoalStatus
from domain_coordinator import domain_id
import pytest
from rcl_interfaces.srv import GetParameters, SetParameters
import rclpy
from rclpy.action import ActionClient
from rclpy.context import Context
from rclpy.parameter import Parameter
from rclpy.qos import QoSPolicyKind
from rclpy.qos_event import SubscriptionEventCallbacks
from rclpy.serialization import deserialize_message, serialize_message
from rclpy.utilities import get_rmw_implementation_identifier
from sensor_msgs.msg import Image
from std_msgs.msg import String, UInt64
from std_srvs.srv import SetBool
from tf2_msgs.action import LookupTransform


def spin(node, done, timeout=6):
    deadline = monotonic() + timeout
    while not done():
        if monotonic() >= deadline:
            pytest.fail(f'timeout waiting for {done!r}')
        rclpy.spin_once(node, timeout_sec=0.05)


@pytest.fixture(params=['rmw_fastrtps_cpp', 'rmw_hermos'])
def node(ros_env, request):
    namespace = f'/wp8_{os.getpid()}'
    args = [os.environ['RMW_HERMOS_PEER'], '--ros-args',
            '-r', '__node:=echo', '-r', f'__ns:={namespace}', '-r', 'fixed/in:=numbers/in']
    env = dict(ros_env, RMW_IMPLEMENTATION=request.param)
    assert get_rmw_implementation_identifier() == os.environ['RMW_IMPLEMENTATION']
    rclpy.init(args=[])
    client = rclpy.create_node('client', namespace=namespace)
    with subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as peer:
        try:
            assert select([peer.stdout], [], [], 8)[0], 'C++ executor did not start'
            ready = peer.stdout.readline().strip()
            assert ready == request.param, ready
            spin(client, lambda: peer.poll() is not None or
                 ('echo', namespace) in client.get_node_names_and_namespaces())
            assert peer.poll() is None
            yield client
        finally:
            if peer.poll() is None:
                peer.send_signal(signal.SIGINT)
            try:
                output, _ = peer.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                peer.kill()
                output, _ = peer.communicate()
                pytest.fail(f'C++ executor did not stop: {output}')
            finally:
                client.destroy_node()
                rclpy.shutdown()
            assert peer.returncode == 0, output


def test_round_trip_preserves_type_order_and_bytes(node):
    def wire_value(message):
        # The Humble Fast DDS control pair includes RTPS alignment bytes on
        # raw receive. Check both the complete serialized value and padding.
        return message + bytes(-len(message) % 4) if isinstance(message, bytes) else message

    images = [
        Image(height=240, width=320, encoding='mono8', step=320,
              data=bytes(range(256)) * 300),
        Image(height=2, width=3, encoding='rgb8', step=9, data=bytes(range(18))),
    ]
    images[0].header.frame_id = 'front_camera'
    images[0].header.stamp.sec = 123
    strings = [String(data='안녕'), String(data='x' * 5000), String(data='end')]
    for topic, msg_type, messages, raw in [
        ('fixed', UInt64, [UInt64(data=2**62 + i) for i in range(3)], False),
        ('text', String, strings, False),
        ('image', Image, images, False),
        ('raw', String, list(map(serialize_message, strings)), True),
    ]:
        incoming = 'numbers/in' if topic == 'fixed' else f'{topic}/in'
        pub = node.create_publisher(msg_type, incoming, 10)
        replies = []
        sub = node.create_subscription(msg_type, f'{topic}/out', replies.append, 10, raw=raw)
        spin(node, lambda: pub.get_subscription_count() == 1 and
             node.count_publishers(f'{topic}/out') == 1)
        # Discovery of the return path may lag discovery of the forward path.
        # Establish it before counting samples, without retrying measured messages.
        warmup = serialize_message(msg_type()) if raw else msg_type()
        deadline = monotonic() + 5
        while not replies and monotonic() < deadline:
            pub.publish(warmup)
            rclpy.spin_once(node, timeout_sec=0.1)
        assert replies and replies[0] == wire_value(warmup)
        for message in messages:
            pub.publish(message)
        spin(node, lambda: len([r for r in replies if r != wire_value(warmup)]) >= len(messages))
        received = [r for r in replies if r != wire_value(warmup)]
        assert received == list(map(wire_value, messages))
        if raw:
            assert [deserialize_message(r, String) for r in received] == strings
        assert node.destroy_subscription(sub)
        assert node.destroy_publisher(pub)


def request(node, service, name, **fields):
    client = node.create_client(service, name)
    try:
        assert client.wait_for_service(timeout_sec=5), name
        future = client.call_async(service.Request(**fields))
        spin(node, future.done)
        return future.result()
    finally:
        node.destroy_client(client)


def test_graph_remapping_service_and_parameter(node):
    ns = node.get_namespace()
    spin(node, lambda: node.count_subscribers('numbers/in') == 1)
    assert node.count_subscribers('fixed/in') == 0
    assert ('echo', ns, '/') in node.get_node_names_and_namespaces_with_enclaves()
    assert dict(node.get_topic_names_and_types())[ns + '/image/out'] == ['sensor_msgs/msg/Image']
    services = dict(node.get_service_names_and_types_by_node('echo', ns))
    assert services[ns + '/toggle'] == ['std_srvs/srv/SetBool']
    assert dict(node.get_service_names_and_types())[ns + '/toggle'] == services[ns + '/toggle']
    client = node.create_client(SetBool, 'toggle')
    try:
        assert client.wait_for_service(timeout_sec=5)
        clients = dict(node.get_client_names_and_types_by_node('client', ns))
        assert clients[ns + '/toggle'] == services[ns + '/toggle']
    finally:
        node.destroy_client(client)
    assert dict(node.get_subscriber_names_and_types_by_node('echo', ns))[
        ns + '/numbers/in'] == ['std_msgs/msg/UInt64']
    assert dict(node.get_publisher_names_and_types_by_node('echo', ns))[
        ns + '/image/out'] == ['sensor_msgs/msg/Image']
    assert node.get_subscriptions_info_by_topic('numbers/in')[0].node_name == 'echo'
    assert node.get_publishers_info_by_topic('image/out')[0].node_namespace == ns
    assert request(node, SetBool, 'toggle', data=True).message == 'enabled'
    assert request(node, SetBool, 'toggle', data=False).message == 'disabled'
    parameter = Parameter('test_number', value=42).to_parameter_msg()
    result = request(node, SetParameters, 'echo/set_parameters', parameters=[parameter])
    assert result.results[0].successful
    result = request(node, GetParameters, 'echo/get_parameters', names=['test_number'])
    assert result.values[0].integer_value == 42


def test_other_domain_does_not_observe_peer(node):
    ns = node.get_namespace()
    with domain_id() as other_domain:
        other = Context()
        other.init(args=[], domain_id=other_domain)
        isolated = rclpy.create_node('isolated', namespace=ns, context=other)
        try:
            assert other.get_domain_id() != node.context.get_domain_id()
            pub = isolated.create_publisher(UInt64, 'numbers/in', 10)
            spin(node, lambda: node.count_subscribers('numbers/in') == 1)
            assert request(node, SetBool, 'toggle', data=True).success
            assert ('echo', ns) not in isolated.get_node_names_and_namespaces()
            assert ('isolated', ns) not in node.get_node_names_and_namespaces()
            assert pub.get_subscription_count() == 0
            assert isolated.count_subscribers('numbers/in') == 0
        finally:
            isolated.destroy_node()
            other.shutdown()


def test_incompatible_qos_event(node):
    incompatible = []
    callbacks = SubscriptionEventCallbacks(incompatible_qos=incompatible.append)
    node.create_subscription(String, 'best_effort', lambda _: None, 1, event_callbacks=callbacks)
    spin(node, lambda: bool(incompatible))
    assert incompatible[0].last_policy_kind == QoSPolicyKind.RELIABILITY


def test_action_result_feedback_and_cancel(node):
    client = ActionClient(node, LookupTransform, 'lookup')
    try:
        assert client.wait_for_server(timeout_sec=5)
        goal = LookupTransform.Goal(source_frame='camera', target_frame='map')
        sent = client.send_goal_async(goal)
        spin(node, sent.done)
        assert sent.result().accepted
        outcome = sent.result().get_result_async()
        spin(node, outcome.done)
        assert outcome.result().status == GoalStatus.STATUS_SUCCEEDED
        assert outcome.result().result.transform.child_frame_id == 'camera'

        feedback = []
        goal.advanced = True
        sent = client.send_goal_async(goal, feedback_callback=feedback.append)
        spin(node, lambda: sent.done() and bool(feedback))
        handle = sent.result()
        assert handle.accepted
        assert feedback[0].goal_id == handle.goal_id
        canceled = handle.cancel_goal_async()
        spin(node, canceled.done)
        assert canceled.result().goals_canceling[0].goal_id == handle.goal_id
        outcome = handle.get_result_async()
        spin(node, outcome.done)
        assert outcome.result().status == GoalStatus.STATUS_CANCELED
    finally:
        client.destroy()
