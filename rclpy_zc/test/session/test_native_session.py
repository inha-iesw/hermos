"""V-23 with the real Hermos session: two users of one process, without Python in it."""

import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

import pytest

from system_runtime import command
from system_runtime import payload_checksum
from system_runtime import preflight
from system_runtime import Probe
from system_runtime import system_tld_requested
from system_runtime import wait_connected


def test_session_library_needs_neither_python_nor_cuda():
    output = subprocess.check_output(
        ['readelf', '-d', os.environ['RCLPY_HERMOS_SESSION_LIBRARY']], text=True)
    needed = [line for line in output.splitlines() if 'NEEDED' in line]
    assert any('libhermos.so' in line for line in needed)
    assert not [line for line in needed if any(
        name in line for name in ('python', 'cuda', 'torch', 'rmw'))]


@pytest.fixture(scope='module')
def system_config():
    if not system_tld_requested():
        pytest.skip('set RCLPY_HERMOS_RUN_SYSTEM_TLD=1 for real backend tests')
    return preflight()


class Users:
    """Drive the two users and check what each step does to the process-wide session."""

    def __init__(self, probe):
        self.probe = probe

    def run(self, text, *, active, handler=None, event='DONE'):
        """Only a signalled session has a handler without being active."""
        state = command(self.probe, text, event)
        expected = (active, active if handler is None else handler)
        assert (state['active'], state['handler']) == tuple(str(int(v)) for v in expected), (
            text, state)
        return state

    def refused(self, text, reason, *, active, handler=None):
        start = len(self.probe.transcript)
        self.run(text, active=active, handler=handler, event='REFUSED')
        reasons = [line for line in self.probe.transcript[start:] if line.startswith('reason: ')]
        assert len(reasons) == 1 and reason in reasons[0], reasons

    def interrupt(self):
        """Stop the session by a signal, which leaves its handler installed."""
        self.probe.process.send_signal(signal.SIGINT)
        deadline = time.monotonic() + 5
        while (state := command(self.probe, 'state', 'DONE'))['active'] == '1':
            assert time.monotonic() < deadline
        assert state['handler'] == '1'


@pytest.fixture
def topic():
    return f'/rclpy_hermos_session_{uuid.uuid4().hex}'


@pytest.fixture
def environment(system_config):
    return system_config.child_environment(20 + uuid.uuid4().int % 180)


@pytest.fixture
def users(environment, topic):
    probe = Probe([os.environ['RCLPY_HERMOS_SESSION_PROCESS'], topic], environment)
    try:
        ready = probe.wait_event('READY')
        # Preloading the heaphook opened the device. It must not have started a session.
        assert (ready['active'], ready['handler']) == ('0', '0')
        yield Users(probe)
    finally:
        probe.shutdown()
        assert probe.process.returncode == 0, '\n'.join(probe.transcript[-30:])


@pytest.fixture
def subscriber(system_config, environment, topic):
    probe = Probe([str(system_config.subscriber), topic, '1'], environment)
    try:
        probe.wait_event('READY')
        yield probe
    finally:
        probe.shutdown()
        assert probe.process.returncode == 0, '\n'.join(probe.transcript[-30:])


def deliver(users, subscriber, user, sequence):
    """Require one message from this user to arrive intact in the other process."""
    wait_connected(subscriber)
    users.run(f'publish-{user} 64 {sequence}', active=True)
    received = subscriber.wait_event('RX')
    assert int(received['sequence']) == sequence
    assert received['valid'] == 'true'
    assert int(received['checksum']) == payload_checksum(sequence, 64)


@pytest.mark.parametrize('first, last', [('a', 'b'), ('b', 'a')])
def test_remaining_user_keeps_publishing(users, subscriber, first, last):
    for round_ in range(2):  # The second round reopens a fully closed session.
        users.run(f'open-{first}', active=True)
        users.run(f'open-{last}', active=True)
        deliver(users, subscriber, first, 10 * round_ + 1)
        deliver(users, subscriber, last, 10 * round_ + 2)
        users.run(f'close-{first}', active=True)
        deliver(users, subscriber, last, 10 * round_ + 3)
        users.run(f'close-{last}', active=False)


def test_loan_outlives_both_users(users):
    users.run('open-a', active=True)
    users.run('open-b', active=True)
    users.run('loan-a', active=True)
    users.run('close-a', active=True)
    users.run('close-b', active=True)
    users.run('drop-loan', active=False)


def test_failed_user_can_retry_without_disturbing_the_other(users, subscriber):
    for user, other in (('a', 'b'), ('b', 'a')):
        users.refused(f'fail-{user}', 'node name', active=False)
        users.run(f'open-{other}', active=True)
        users.refused(f'fail-{user}', 'node name', active=True)
        deliver(users, subscriber, other, 21)
        users.run(f'open-{user}', active=True)
        deliver(users, subscriber, user, 22)
        users.run(f'close-{user}', active=True)
        users.run(f'close-{other}', active=False)


def test_incompatible_requests_are_refused(users, subscriber):
    users.run('open-a', active=True)
    users.refused('second-a', 'already active', active=True)
    users.refused('other-domain', 'ROS domain', active=True)
    deliver(users, subscriber, 'a', 31)
    users.run('close-a', active=False)


def test_external_session_is_left_alone(users):
    users.run('external-init', active=True)
    users.refused('open-a', 'outside', active=True)
    users.refused('open-b', 'outside', active=True)
    users.run('external-shutdown', active=False)
    users.run('open-b', active=True)
    users.run('close-b', active=False)


def test_signalled_session_admits_no_new_user(users):
    users.run('open-a', active=True)
    users.interrupt()
    users.refused('open-b', 'stopped', active=False, handler=True)
    users.run('close-a', active=False)
    users.run('open-b', active=True)
    users.run('close-b', active=False)


def test_signalled_external_session_is_left_alone(users):
    users.run('external-init', active=True)
    users.interrupt()
    users.refused('open-a', 'outside', active=False, handler=True)
    users.refused('open-b', 'outside', active=False, handler=True)
    users.run('external-shutdown', active=False)
    users.run('open-a', active=True)
    users.run('close-a', active=False)


def test_repeated_lifetimes_leave_nothing_behind(users):
    maps = Path(f'/proc/{users.probe.process.pid}/maps')
    users.run('cycle 2', active=False)
    before = users.run('state', active=False)
    users.run('cycle 100', active=False)
    after = users.run('state', active=False)
    assert (after['threads'], after['fds']) == (before['threads'], before['fds'])
    loaded = {Path(line.split()[-1]).name for line in maps.read_text().splitlines() if '/' in line}
    assert 'librclpy_hermos_session.so' in loaded
    assert not [name for name in loaded if any(
        part in name for part in ('libpython', 'libcuda', 'libtorch'))]
