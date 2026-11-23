"""MQ identity and real exit-daemon isolation in an owned private IPC namespace."""

import hashlib
import json
import os
from pathlib import Path
import sys
import time

import pytest


pytestmark = pytest.mark.skipif(os.environ.get('HERMOS_MQ_RUN_DEVICE') != '1',
    reason='requires a fresh source-bound device bundle and namespace bootstrap')


class Peer:
    def __init__(self, epoch, index):
        self.epoch, self.index = epoch, index
        self.output = epoch.epoch_dir / f'peer-{index}.stdout'
        self.offset = 0

    def read(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            lines = self.output.read_text().splitlines() if self.output.exists() else []
            if self.offset < len(lines):
                line = lines[self.offset]
                self.offset += 1
                return line
            time.sleep(0.01)
        raise AssertionError(f'peer {self.index} response timeout: {self.output}')

    def ready(self):
        records = []
        while (line := self.read()) != 'END':
            # Startup diagnostics, if any, precede the machine-readable records.
            if line.startswith('READY '):
                _, peer, identifier, token, name = line.split()
                records.append(dict(peer=int(peer), id=int(identifier), token=token, name=name))
        assert records
        return records

    def ask(self, command):
        self.epoch.send(self.index, command)
        return self.read()


@pytest.fixture
def start(tmp_path):
    from hermos_runtime.environment.manifest import resolve_installation
    from hermos_runtime.supervision.isolated import IsolatedEpoch

    bundle = Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE'])
    artifact = json.loads((bundle / 'artifacts.json').read_text())['artifacts']
    sources = json.loads((bundle / 'source-before.json').read_text())
    root = Path(__file__).resolve().parents[3]
    for name, digest in sources.items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, name
    binary = Path(os.environ['HERMOS_MQ_PEER']).resolve()
    data = binary.read_bytes()
    expected = artifact['bin/mq_peer']
    assert hashlib.sha256(data).hexdigest() == expected['sha256']
    assert len(data) == expected['bytes']
    installation = resolve_installation()
    for name, path in (('lib/libhermos.so', installation.library),
                       ('lib/libhermos_heaphook.so', installation.heaphook)):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact[name]['sha256']
    stage = Path(os.environ.get('G3_PEER_LOG_ROOT', tmp_path)) / tmp_path.name
    stage.mkdir(parents=True, exist_ok=False)
    epochs = []

    def launch(specifications, bridge=None):
        argv = [sys.executable, str(Path(__file__).with_name('mq_controller.py')),
                str(binary), json.dumps(specifications)]
        if bridge is not None:
            argv.append(json.dumps(bridge))
        commands = [dict(argv=argv,
                         env={'HERMOS_BRIDGE_MODE': 'off', 'HERMOS_NO_DISCOVERY_AGENT': '1'})]
        epoch = IsolatedEpoch(commands, stage / f'mq-{len(epochs)}', stop_timeout=5)
        epochs.append(epoch)
        epoch.start()
        worker = json.loads((epoch.stage / 'worker.json').read_text())['isolation']
        assert worker['before']['ipc'] != worker['after']['ipc']
        assert worker['before']['mnt'] != worker['after']['mnt']
        return epoch, Peer(epoch, 0)

    try:
        yield launch
    finally:
        for epoch in reversed(epochs):
            result = epoch.stop()
            assert result['verified_teardown'] and result['echild']
            assert not result['peer_failed'], result
            assert all(item['returncode'] == 0 for item in result['descendants']), result


def test_same_topic_domains_survive_other_domain_exit(start):
    epoch, peer = start([(0, ['/mq_domain_test']), (1, ['/mq_domain_test'])])
    first, second = peer.ready()
    assert first['id'] == second['id']
    assert first['token'] != second['token']
    assert first['name'] != second['name']
    assert [peer.ask(f'{i} check') for i in (0, 1)] == ['OK', 'OK']
    assert peer.ask('1 exit') == 'EXIT 0'
    # The real daemon unlinks B's queue after process exit; it must leave A's name live.
    deadline = time.monotonic() + 8
    while peer.ask('0 exists ' + second['name']) != 'NO':
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert peer.ask('0 exists ' + first['name']) == 'YES'
    assert peer.ask('0 check') == 'OK'
    assert peer.ask('0 exit') == 'EXIT 0'
    epoch.send(0, 'exit')
    assert epoch.wait(timeout=15)['returncodes'] == [0]


def test_driver_fd_and_legacy_mq_share_one_publisher(start):
    epoch, peer = start([(0, ['/notify_mixed', '/notify_mixed'])])
    legacy, direct = peer.ready()
    assert legacy['token'] == direct['token'] and legacy['id'] != direct['id']
    assert peer.ask('0 check-mixed') == 'OK'
    assert peer.ask('0 exit') == 'EXIT 0'
    epoch.send(0, 'exit')
    assert epoch.wait(timeout=15)['returncodes'] == [0]


def test_topic_spelling_and_maximum_length_do_not_alias_or_overflow_mq_name(start):
    epoch, peer = start([(0, ['/mq_alias/a', '/mq_alias_a', '/' + 'x' * 254])])
    records = peer.ready()
    assert len(records) == 3
    assert len({record['token'] for record in records}) == 3
    assert len({record['name'] for record in records}) == 3
    assert all(record['name'].startswith('/') and len(record['name']) <= 255
               and '/' not in record['name'][1:] for record in records)
    assert peer.ask('0 check') == 'OK'
    assert peer.ask('0 exit') == 'EXIT 0'
    epoch.send(0, 'exit')
    assert epoch.wait(timeout=15)['returncodes'] == [0]


def test_renamed_bridge_shares_token_and_preserves_other_endpoint_on_exit(start):
    epoch, peer = start([(1, ['/mq_source']), (2, ['/mq_renamed'])],
                       bridge=['/mq_source', '/mq_renamed', 1, 2])
    first, second = peer.ready()
    assert first['token'] == second['token']
    assert first['id'] != second['id']
    assert [peer.ask(f'{i} check') for i in (0, 1)] == ['OK', 'OK']
    assert peer.ask('1 exit') == 'EXIT 0'
    deadline = time.monotonic() + 8
    while peer.ask('0 exists ' + second['name']) != 'NO':
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert peer.ask('0 check') == 'OK'
    assert peer.ask('0 exit') == 'EXIT 0'
    epoch.send(0, 'exit')
    assert epoch.wait(timeout=15)['returncodes'] == [0]
