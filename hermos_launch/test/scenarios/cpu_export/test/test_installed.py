"""Real installed CPU export, external stock CLI and rosbag round-trip proof."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import uuid

import pytest
import yaml

from installation import installation
from support import begin_command, Processes, command, export_events, finish_epoch, read, start_epoch, wait_for


DEVICE = pytest.mark.skipif(os.environ.get('HERMOS_E4_RUN_DEVICE') != '1',
    reason='requires a fresh verified E4 module and runtime exporter installation')
FRAMES = [
    dict(header=dict(stamp=dict(sec=17, nanosec=123456789), frame_id='camera α'),
         height=2, width=3, encoding='rgb8', is_bigendian=0, step=11,
         data=[1, 2, 3, 4, 5, 6, 7, 8, 9, 91, 92, 10, 11, 12, 13, 14, 15, 16, 17, 18, 93, 94]),
    dict(header=dict(stamp=dict(sec=23, nanosec=987654321), frame_id='camera β'),
         height=2, width=3, encoding='mono16', is_bigendian=1, step=8,
         data=[0, 1, 0, 2, 0, 3, 81, 82, 0, 4, 0, 5, 0, 6, 83, 84]),
    dict(header=dict(stamp=dict(sec=31, nanosec=1), frame_id='camera γ'),
         height=1, width=5, encoding='mono8', is_bigendian=0, step=5,
         data=[0, 255, 17, 33, 129]),
]


@contextmanager
def case(relocated=False):
    directory = Path(os.environ['G3_PEER_LOG_ROOT']) / ('cpu-export-' + uuid.uuid4().hex)
    directory.mkdir()
    with installation(relocated) as (root, environment):
        processes = Processes(root, environment, directory)
        try:
            yield processes
        finally:
            (directory / 'stop').touch(exist_ok=True)
            processes.close()


def probe(processes, topic, name='dds', type_name='sensor_msgs/msg/Image'):
    output = processes.directory / (name + '.json')
    child, log = processes.start(name, ['ros2', 'run', 'hermos_cpu_export_examples',
        'dds_control', topic, str(output), '--type', type_name])
    wait_for(lambda: read(output))
    return child, output


def assert_source_free(processes):
    ready = read(processes.directory / 'epoch-ready.json')
    writer = read(processes.directory / 'writer-ready.json')
    for filename in (ready['module'], writer['factory_module']):
        assert Path(filename).is_relative_to(processes.root) and '/workspace/' not in filename
    exporter = ready['peers'][1]
    assert Path(f'/proc/{exporter}/exe').resolve().is_relative_to(processes.root)
    for pid in ready['peers']:
        maps = Path(f'/proc/{pid}/maps').read_text()
        assert '/workspace/' not in maps
    manifest = read(Path(ready['epoch_dir']) / 'peer-1.json')
    assert manifest == dict(version=1, pid=exporter, resources=[])


def bag_images(path, topic):
    import rosbag2_py
    from rclpy.serialization import deserialize_message
    from sensor_msgs.msg import Image
    from hermos_cpu_export_examples.pipeline.dds import image_record

    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=str(path), storage_id='sqlite3'),
                rosbag2_py.ConverterOptions(input_serialization_format='cdr',
                                            output_serialization_format='cdr'))
    assert [(item.name, item.type) for item in reader.get_all_topics_and_types()] == [
        (topic, 'sensor_msgs/msg/Image')]
    result = []
    while reader.has_next():
        name, data, stamp = reader.read_next()
        assert name == topic and stamp > 0
        result.append(image_record(deserialize_message(data, Image)))
    return result


def released_snapshot(processes, topic):
    def snapshot():
        state = command(processes.directory, 'snapshot')
        return next(item for item in state['topics'] if item['topic_name'] == '/native' + topic)
    return wait_for(snapshot, lambda native:
                    all(endpoint['retained_entries'] == 0 for endpoint in native['subscribers']))


def test_export_entries_use_bootstrap_and_direct_peer_install_locations():
    from ament_index_python.packages import get_package_prefix

    package = 'hermos_cpu_export_examples'
    prefix = Path(get_package_prefix(package))
    entries = ['hermos_dds_export', 'image_writer', 'epoch_control', 'dds_control']
    assert all(os.access(prefix / 'lib' / package / name, os.X_OK) for name in entries)
    assert os.access(prefix / 'libexec' / package / 'hermos_dds_export_peer', os.X_OK)
    assert not (prefix / 'lib' / package / 'hermos_dds_export_peer').exists()


def test_remapped_input_output_collision_fails_before_native_endpoint_creation(tmp_path):
    from ament_index_python.packages import get_package_prefix

    peer = Path(get_package_prefix('hermos_cpu_export_examples')) / 'libexec/hermos_cpu_export_examples/hermos_dds_export_peer'
    environment = dict(os.environ, HERMOS_BRIDGE_MODE='off', HERMOS_NO_DISCOVERY_AGENT='1')
    environment.pop('LD_PRELOAD', None)
    result = subprocess.run([str(peer), '--input-topic', '/native', '--output-topic', '/debug',
        '--type', 'sensor_msgs/msg/Image', '--ros-args', '-r', '/native:=/debug'],
        cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=15)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'remapped input and output must differ' in result.stderr
    assert 'HERMOS_EXPORT ' not in result.stdout


@DEVICE
@pytest.mark.parametrize('relocated', [False, True], ids=['installed', 'source-free'])
def test_image_fields_cli_and_bag_roundtrip(relocated):
    with case(relocated) as processes:
        topic = '/image_' + uuid.uuid4().hex
        output = '/export' + topic
        epoch, _ = start_epoch(processes, topic)
        ready = next(event for event in export_events(processes.directory) if event['event'] == 'ready')
        assert ready['reliability'] == 'reliable' and ready['durability'] == 'volatile'
        receiver, evidence = probe(processes, output)
        wait_for(lambda: read(evidence), lambda value: bool(value['publishers']))
        if relocated:
            assert_source_free(processes)
        bag = processes.directory / 'bag'
        recorder, recorder_log = processes.start('record', ['ros2', 'bag', 'record', output,
            '--storage', 'sqlite3', '--output', str(bag), '--node-name', 'e4_recorder'])
        wait_for(lambda: read(evidence), lambda value: 'e4_recorder' in value['subscribers'])
        echo, echo_log = processes.start('echo', ['ros2', 'topic', 'echo', output,
            'sensor_msgs/msg/Image', '--once', '--full-length', '--qos-reliability', 'best_effort'])
        wait_for(lambda: read(evidence), lambda value: len(value['subscribers']) >= 3)
        assert command(processes.directory, 'send', messages=FRAMES, interval=0.1)['published'] == 3
        wait_for(lambda: read(evidence), lambda value: len(value['received']) == 3)
        assert read(evidence)['received'] == FRAMES
        assert echo.wait(timeout=10) == 0
        assert yaml.safe_load(echo_log.read_text().split('---', 1)[0]) == FRAMES[0]
        assert processes.stop(recorder) == 0, recorder_log.read_text()
        assert bag_images(bag, output) == FRAMES
        metadata = yaml.safe_load((bag / 'metadata.yaml').read_text())['rosbag2_bagfile_information']
        assert metadata['message_count'] == 3

        hz, hz_log = processes.start('hz', ['ros2', 'topic', 'hz', output, '--window', '20', '--wall-time'])
        wait_for(lambda: read(evidence), lambda value: len(value['subscribers']) >= 2)
        command(processes.directory, 'send', messages=FRAMES * 25, interval=0.05)
        processes.stop(hz)
        assert 'average rate:' in hz_log.read_text(), hz_log.read_text()
        native = released_snapshot(processes, topic)
        assert len(native['subscribers']) == 1
        assert native['subscribers'][0]['is_bridge'] is False
        assert processes.stop(receiver) == 0
        finish_epoch(processes, epoch)

        replay, replay_evidence = probe(processes, '/replay' + topic, 'replay-dds')
        player, play_log = processes.start('play', ['ros2', 'bag', 'play', str(bag),
            '--disable-keyboard-controls', '--delay', '1', '--topics', output,
            '--remap', output + ':=/replay' + topic])
        assert player.wait(timeout=20) == 0, play_log.read_text()
        wait_for(lambda: read(replay_evidence), lambda value: len(value['received']) == 3)
        assert read(replay_evidence)['received'] == FRAMES
        assert processes.stop(replay) == 0


@DEVICE
def test_generated_string_type_preserves_utf8_and_empty_value():
    with case() as processes:
        topic = '/string_' + uuid.uuid4().hex
        epoch, _ = start_epoch(processes, topic, type_name='std_msgs/msg/String')
        receiver, evidence = probe(processes, '/export' + topic, type_name='std_msgs/msg/String')
        wait_for(lambda: read(evidence), lambda value: bool(value['publishers']))
        expected = [dict(data='CPU → DDS 검증'), dict(data=''), dict(data='line one\nline two')]
        command(processes.directory, 'send', messages=expected, interval=0.1)
        wait_for(lambda: read(evidence), lambda value: len(value['received']) == len(expected))
        assert read(evidence)['received'] == expected
        assert processes.stop(receiver) == 0
        finish_epoch(processes, epoch)


@DEVICE
@pytest.mark.parametrize('off', [False, True], ids=['rate-limited-no-dds-reader', 'export-off'])
def test_native_writer_progresses_with_bounded_or_absent_export(off):
    with case() as processes:
        topic = '/pressure_' + uuid.uuid4().hex
        epoch, _ = start_epoch(processes, topic, rate=1, off=off)
        result = command(processes.directory, 'send', messages=FRAMES * 40, interval=0.005)
        assert result['published'] == 120
        native = released_snapshot(processes, topic)
        if off:
            assert native['subscribers'] == []
        finish_epoch(processes, epoch)
        if not off:
            stopped = next(event for event in export_events(processes.directory)
                           if event['event'] == 'stopped')
            assert stopped['dropped_queue'] > 0
            assert stopped['received'] == (stopped['published'] + stopped['dropped_queue'] +
                                            stopped['discarded_shutdown'])
            assert 0 <= stopped['discarded_shutdown'] <= 4


@DEVICE
@pytest.mark.parametrize(('rate', 'interval', 'repeats', 'saturated'), [
    (30, 0.032, 40, False),
    (200, 0.006, 40, False),
    (30, 0.005, 200, True),
], ids=['near-default-limit', 'below-200hz-limit', 'saturated-30hz'])
def test_export_rate_preserves_under_limit_input_and_reaches_saturated_limit(
        rate, interval, repeats, saturated):
    with case() as processes:
        topic = '/rate_' + uuid.uuid4().hex
        epoch, _ = start_epoch(processes, topic, rate=rate)
        receiver, evidence = probe(processes, '/export' + topic)
        wait_for(lambda: read(evidence), lambda value: bool(value['publishers']))
        messages = FRAMES * repeats
        assert command(processes.directory, 'send', messages=messages,
                       interval=interval)['published'] == len(messages)
        if not saturated:
            wait_for(lambda: read(evidence), lambda value: len(value['received']) == len(messages))
            assert read(evidence)['received'] == messages
        released_snapshot(processes, topic)
        finish_epoch(processes, epoch)
        stopped = next(event for event in export_events(processes.directory)
                       if event['event'] == 'stopped')
        assert stopped['received'] == len(messages)
        assert stopped['received'] == (stopped['published'] + stopped['dropped_queue'] +
                                       stopped['discarded_shutdown'])
        observed = wait_for(lambda: read(evidence),
                            lambda value: len(value['received']) == stopped['published'])
        if saturated:
            assert stopped['dropped_queue'] > 0
            # A multi-second window avoids treating DDS receipt batching as rate jitter.
            samples = observed['received_at'][5:-4]
            assert len(samples) >= 50
            measured_rate = (len(samples) - 1) / (samples[-1] - samples[0])
            assert 0.9 * rate <= measured_rate <= 1.1 * rate, measured_rate
        else:
            assert stopped['published'] == len(messages)
            assert stopped['dropped_queue'] == stopped['discarded_shutdown'] == 0
        assert processes.stop(receiver) == 0


@DEVICE
def test_native_writer_progresses_while_discovered_dds_reader_is_stopped():
    with case() as processes:
        topic = '/stalled_' + uuid.uuid4().hex
        epoch, _ = start_epoch(processes, topic)
        receiver, evidence = probe(processes, '/export' + topic)
        observed = wait_for(lambda: read(evidence), lambda value: bool(value['publishers']))
        # ros2 run and its direct probe child belong to this test-created group.
        # Verify the actual DDS process is in that group before stopping it.
        assert os.getpgid(observed['pid']) == receiver.pid
        os.killpg(receiver.pid, signal.SIGSTOP)
        try:
            stat = Path(f'/proc/{observed["pid"]}/stat')
            wait_for(lambda: stat.read_text().rsplit(')', 1)[1].split()[0],
                     lambda state: state == 'T')
            result = command(processes.directory, 'send', messages=FRAMES * 40, interval=0.006)
            assert result['published'] == 120
            native = released_snapshot(processes, topic)
            assert len(native['subscribers']) == 1
        finally:
            os.killpg(receiver.pid, signal.SIGCONT)
        assert processes.stop(receiver) == 0
        finish_epoch(processes, epoch)
        stopped = next(event for event in export_events(processes.directory)
                       if event['event'] == 'stopped')
        assert stopped['received'] == 120
        assert stopped['dropped_queue'] == 0
        assert stopped['published'] + stopped['discarded_shutdown'] == 120


@DEVICE
@pytest.mark.parametrize('remapped', [False, True], ids=['direct', 'remapped-once'])
def test_standalone_export_wrapper_delivers_image_and_closes_cleanly(remapped):
    with case() as processes:
        topic = '/standalone_' + uuid.uuid4().hex
        writer, writer_log = processes.start('standalone-writer', ['ros2', 'run',
            'hermos_cpu_export_examples', 'image_writer', str(processes.directory),
            '/native' + topic, 'sensor_msgs/msg/Image'])
        wait_for(lambda: read(processes.directory / 'writer-ready.json'))
        arguments = ['ros2', 'run', 'hermos_cpu_export_examples', 'hermos_dds_export',
            '--input-topic', ('/requested' if remapped else '/native') + topic,
            '--output-topic', '/export' + topic, '--type', 'sensor_msgs/msg/Image']
        if remapped:
            # ROS remaps each original name once. Resolving the input before
            # endpoint creation would incorrectly apply the second rule too.
            arguments += ['--ros-args', '-r', '/requested' + topic + ':=/native' + topic,
                          '-r', '/native' + topic + ':=/export' + topic]
        exporter, exporter_log = processes.start('standalone-exporter', arguments)
        output = wait_for(exporter_log.read_text,
                         lambda value: 'HERMOS_EXPORT ' in value and 'ready' in value)
        ready = next(json.loads(line.split('HERMOS_EXPORT ', 1)[1])
                     for line in output.splitlines() if 'HERMOS_EXPORT ' in line and 'ready' in line)
        assert ready['input_topic'] == '/native' + topic
        assert ready['output_topic'] == '/export' + topic
        receiver, evidence = probe(processes, '/export' + topic)
        wait_for(lambda: read(evidence), lambda value: bool(value['publishers']))
        command(processes.directory, 'send', messages=FRAMES, interval=0.1)
        wait_for(lambda: read(evidence), lambda value: len(value['received']) == 3)
        assert read(evidence)['received'] == FRAMES
        pending = None
        if not remapped:
            pending = begin_command(processes.directory, 'send', messages=FRAMES * 40, interval=0.02)
            wait_for(lambda: read(evidence), lambda value: len(value['received']) >= 6)
            assert read(processes.directory / 'writer-reply.json')['id'] != pending
        assert processes.stop(exporter) == 0, exporter_log.read_text()
        assert 'stopped' in exporter_log.read_text()
        if pending is not None:
            completed = wait_for(lambda: read(processes.directory / 'writer-reply.json'),
                lambda value: value is not None and value['id'] == pending)
            assert completed['result']['published'] == 123
            assert released_snapshot(processes, topic)['subscribers'] == []
        assert processes.stop(writer) == 0, writer_log.read_text()
        assert processes.stop(receiver) == 0
