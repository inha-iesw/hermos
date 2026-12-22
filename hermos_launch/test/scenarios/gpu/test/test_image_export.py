"""Exercise GPU image export through installed launch and unmodified ROS 2 tools."""

from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid

from ament_index_python.packages import get_package_share_directory
import pytest
import yaml

from installation import relocated_installation, verify_session_installation


DEVICE = pytest.mark.skipif(os.environ.get('G4_RUN_DEVICE') != '1',
                            reason='requires a verified GPU device session')
TOPIC = '/debug/camera/image'
ECHO = ['ros2', 'topic', 'echo', TOPIC, 'sensor_msgs/msg/Image', '--full-length',
        '--qos-reliability', 'best_effort']


@contextmanager
def child(directory, environment, name, args, *, grace=10):
    with (directory / (name + '.stdout')).open('w') as stdout, \
            (directory / (name + '.stderr')).open('w') as stderr:
        proc = subprocess.Popen(args, env=environment, cwd=directory, stdin=subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr)
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise


def until(ready, proc, directory, timeout=45):
    deadline = time.monotonic() + timeout
    while not ready():
        assert proc.poll() is None, f'process exited before readiness; inspect {directory}'
        assert time.monotonic() < deadline, f'timed out waiting for readiness; inspect {directory}'
        time.sleep(0.05)


@contextmanager
def session(encoding, relocated=False, *launch_args):
    directory = Path(os.environ['G3_PEER_LOG_ROOT']) / ('gpu-export-' + uuid.uuid4().hex)
    directory.mkdir()
    install = relocated_installation() if relocated else nullcontext((None, os.environ.copy()))
    with install as (root, env):
        env.pop('LD_PRELOAD', None)
        # Resolve the profile in the selected install, including a source-free copy.
        prefixes = [Path(p) for p in env['AMENT_PREFIX_PATH'].split(os.pathsep)]
        profile = next(p / 'share/rclpy_hermos_gpu/config/dds/fastdds_udp.xml' for p in prefixes
                       if (p / 'share/rclpy_hermos_gpu/config/dds/fastdds_udp.xml').is_file())
        env.update(RMW_IMPLEMENTATION='rmw_fastrtps_cpp', FASTRTPS_DEFAULT_PROFILES_FILE=str(profile),
                   PYTHONUNBUFFERED='1', ROS_DOMAIN_ID=str(140 + os.getpid() % 50))
        if root:
            assert profile.is_relative_to(root)
        verify_session_installation(env, os.environ['RCLPY_HERMOS_KMOD'])
        args = ['ros2', 'launch', 'hermos_gpu_examples', 'image_export.launch.py',
                'output_directory:=' + str(directory), 'encoding:=' + encoding]
        args.extend(launch_args)
        with child(directory, env, 'launch', args, grace=305) as launch:
            until(lambda: list(directory.glob('hermos-group-*/supervisor/epoch-0/ready.json')),
                  launch, directory, timeout=90)
            yield directory, env, launch


def listeners(directory, env, count):
    info = subprocess.run(['ros2', 'topic', 'info', TOPIC, '--no-daemon'],
                          env=env, cwd=directory, capture_output=True, text=True, timeout=8)
    return 'Publisher count: 1\n' in info.stdout and f'Subscription count: {count}\n' in info.stdout


def exporter_log(directory):
    epoch, = directory.glob('hermos-group-*/supervisor/epoch-0/group/epoch-0')
    return (epoch / 'peer-1.stderr').read_text() + (epoch / 'peer-1.stdout').read_text()


def export_counters(directory):
    line = re.search(r'GPU image export ((?:\w+=\d+ ?)+)', exporter_log(directory))
    assert line, exporter_log(directory)
    return {key: int(value) for key, value in
            (field.split('=') for field in line.group(1).split())}


def echoed(directory, name):
    return [frame for frame in yaml.safe_load_all((directory / (name + '.stdout')).read_text())
            if frame is not None]


def check_group(directory, failed):
    stage, = directory.glob('hermos-group-*/supervisor')
    result = json.loads((stage / 'epoch-0/worker-result.json').read_text())
    final = json.loads((stage / 'cli.json').read_text())
    assert final['verified_teardown'] and final['restarts'] == 0
    assert result['echild'] and result['teardown_complete'] and result['peer_failed'] is failed
    assert result['returncodes'][0] == 0
    assert (result['returncodes'][1] != 0) is failed


def test_image_export_launch_installed():
    share = Path(get_package_share_directory('hermos_gpu_examples'))
    assert (share / 'launch/image_export.launch.py').is_file()
    from hermos_gpu_examples.pipeline.image import writer
    assert callable(writer)


@DEVICE
@pytest.mark.parametrize('encoding,relocated', [('rgb8', False), ('mono8', True)])
def test_installed_gpu_image_cli_and_bag_roundtrip(encoding, relocated):
    with session(encoding, relocated) as (directory, env, launch):
        bag = directory / 'bag'
        with child(directory, env, 'record', ['ros2', 'bag', 'record', TOPIC, '--storage', 'sqlite3',
                   '--output', str(bag), '--node-name', 'gpu_image_recorder']) as recorder, \
                child(directory, env, 'echo', ECHO) as echo, \
                child(directory, env, 'hz', ['ros2', 'topic', 'hz', TOPIC, '--wall-time']):
            until(lambda: listeners(directory, env, 3), launch, directory)
            earliest = time.time_ns()
            (directory / 'send').touch()
            until(lambda: (directory / 'echo.stdout').read_text().count('\n---\n') >= 16, echo, directory)
            latest = time.time_ns()
            until(lambda: 'average rate:' in (directory / 'hz.stdout').read_text(), launch, directory)
        assert recorder.returncode == 0
        frames = echoed(directory, 'echo')
        assert len(frames) == 16
        channels = 3 if encoding == 'rgb8' else 1
        previous = earliest - 1
        for index, frame in enumerate(frames):
            sec = frame['header']['stamp']['sec']
            nsec = frame['header']['stamp']['nanosec']
            stamp = sec * 10**9 + nsec
            assert previous < stamp <= latest and 0 <= nsec < 10**9
            previous = stamp
            assert frame == dict(header=dict(stamp=dict(sec=sec, nanosec=nsec), frame_id='camera_optical'),
                                 height=2, width=3, encoding=encoding, is_bigendian=0, step=3 * channels,
                                 data=list(range(11 * index, 11 * index + 6 * channels)))
        (directory / 'stop').touch()
        assert launch.wait(timeout=60) == 0
        check_group(directory, False)
        metadata = yaml.safe_load((bag / 'metadata.yaml').read_text())['rosbag2_bagfile_information']
        assert metadata['message_count'] == len(frames)
        with child(directory, env, 'replay', ECHO) as replay:
            player = subprocess.run(['ros2', 'bag', 'play', str(bag), '--disable-keyboard-controls',
                                     '--delay', '2'], env=env, cwd=directory, timeout=30, capture_output=True)
            assert player.returncode == 0, player.stderr
            until(lambda: (directory / 'replay.stdout').read_text().count('\n---\n') >= len(frames),
                  replay, directory)
        assert echoed(directory, 'replay') == frames


@DEVICE
def test_normal_exporter_exit_keeps_writer_and_reader_in_same_epoch():
    with session('rgb8', False, 'observe_exit:=true') as (directory, _, launch):
        stage, = directory.glob('hermos-group-*/supervisor/epoch-0')
        evidence = stage / 'group/recovery.json'
        received = directory / 'received.json'

        def peers():
            return json.loads(evidence.read_text())['epochs'][0]['peers']

        def arrivals():
            return json.loads(received.read_text()) if received.exists() else []

        original = [peer['pid'] for peer in peers()]
        (directory / 'send').touch()
        until(lambda: len(arrivals()) >= 3, launch, directory)
        (directory / 'stop-exporter').touch()
        until(lambda: peers()[1].get('returncode') == 0, launch, directory)
        observed = time.monotonic_ns()
        writer, exporter, reader = peers()
        assert exporter['on_exit'] == 'keep' and 'signals' not in exporter
        assert 'returncode' not in writer and 'returncode' not in reader
        until(lambda: len(arrivals()) == 16, launch, directory)
        times = arrivals()
        assert times[-2] > observed
        assert export_counters(directory)['skipped_unsubscribed'] >= 1
        (directory / 'intervals.json').write_text(json.dumps({
            'exit_seen_ns': observed, 'intervals_ns': [b - a for a, b in zip(times, times[1:])]}))
        (directory / 'stop').touch()
        assert launch.wait(timeout=60) == 0
        check_group(directory, False)
        assert [peer['pid'] for peer in peers()] == original
        assert [peer['returncode'] for peer in peers()] == [0, 0, 0]


@DEVICE
def test_incompatible_tensor_fails_exporter_and_tears_down_group():
    with session('rgb8', False, 'writer_encoding:=mono8') as (directory, _, launch):
        (directory / 'send').touch()
        assert launch.wait(timeout=60) != 0
        check_group(directory, True)
        assert 'must match configured shape' in exporter_log(directory)


@DEVICE
def test_export_without_a_dds_reader_skips_every_frame_and_leaves_the_writer_pool_free():
    with session('rgb8') as (directory, _, launch):
        (directory / 'send').touch()
        # Sixteen frames pass through the writer's eight blocks with no reader matched.
        until(lambda: (directory / 'sent').exists(), launch, directory)
        (directory / 'stop').touch()
        assert launch.wait(timeout=60) == 0
        check_group(directory, False)
        assert export_counters(directory) == dict(
            copied=0, skipped_unsubscribed=16, skipped_pending=0, published=0,
            dropped_unsubscribed=0, shutdown_discarded=0)


@DEVICE
def test_stopped_dds_reader_allows_writer_progress_and_bounded_copies():
    with session('rgb8', False, 'queue_depth:=1', 'rate_hz:=2') as (directory, env, launch):
        with child(directory, env, 'slow', ECHO) as reader:
            until(lambda: listeners(directory, env, 1), launch, directory)
            reader.send_signal(signal.SIGSTOP)
            try:
                pid, status = os.waitpid(reader.pid, os.WUNTRACED)
                assert pid == reader.pid and os.WIFSTOPPED(status)
                (directory / 'send').touch()
                until(lambda: (directory / 'half-sent').exists(), launch, directory)
            finally:
                reader.send_signal(signal.SIGCONT)
            until(lambda: (directory / 'sent').exists(), launch, directory)
            # A frame queued at the last input leaves within one 2 Hz output period.
            time.sleep(1.5)
            (directory / 'stop').touch()
            assert launch.wait(timeout=60) == 0
        check_group(directory, False)
        counters = export_counters(directory)
        # The writer sends at 6.7 Hz; inputs arriving while a frame waits are not copied.
        assert counters['copied'] + counters['skipped_pending'] == 16
        assert counters['published'] == counters['copied'] < 16
        assert counters['skipped_unsubscribed'] == counters['dropped_unsubscribed'] == 0
        assert counters['shutdown_discarded'] == 0
        frames = echoed(directory, 'slow')
        starts = [frame['data'][0] for frame in frames]
        assert starts == sorted(set(starts)) and 0 < len(frames) <= counters['published']
        for frame, start in zip(frames, starts):
            assert start % 11 == 0 and frame['encoding'] == 'rgb8'
            assert frame['data'] == list(range(start, start + 18))


@DEVICE
def test_export_waits_for_a_published_gpu_frame_to_be_ready():
    with session('rgb8') as (directory, env, launch):
        with child(directory, env, 'gated', ECHO) as reader:
            until(lambda: listeners(directory, env, 1), launch, directory)
            (directory / 'gate-first').touch()
            (directory / 'send').touch()
            try:
                until(lambda: (directory / 'published-pending').exists(), launch, directory)
                # The first frame's stamp below proves that the observer had
                # entered its callback during this pending producer interval.
                time.sleep(0.6)
                assert not (directory / 'gated.stdout').read_text().strip()
            finally:
                release_ns = time.time_ns()
                (directory / 'release').touch()
            until(lambda: '\n---\n' in (directory / 'gated.stdout').read_text(), reader, directory)
        frame, = echoed(directory, 'gated')
        stamp = frame['header']['stamp']
        assert 0 < stamp['sec'] * 10**9 + stamp['nanosec'] < release_ns
        assert frame['encoding'] == 'rgb8' and frame['data'] == list(range(18))
        (directory / 'stop').touch()
        assert launch.wait(timeout=60) == 0
        check_group(directory, False)
