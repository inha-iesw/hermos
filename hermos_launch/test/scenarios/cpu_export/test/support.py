"""Owned subprocess and command protocol for the CPU export scenario."""

import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid


def wait_for(read, predicate=bool, timeout=20):
    deadline = time.monotonic() + timeout
    value = None
    while time.monotonic() < deadline:
        value = read()
        if predicate(value):
            return value
        time.sleep(0.02)
    raise AssertionError(f'E4 deadline expired; last value: {value!r}')


def read(path):
    return json.loads(path.read_text()) if path.exists() else None


def begin_command(directory, action, **fields):
    """Submit one command without waiting, allowing an in-flight shutdown test."""
    identifier = uuid.uuid4().hex
    temporary = directory / 'writer-command.tmp'
    temporary.write_text(json.dumps(dict(id=identifier, action=action, **fields)))
    temporary.replace(directory / 'writer-command.json')
    return identifier


def command(directory, action, **fields):
    identifier = begin_command(directory, action, **fields)
    reply = wait_for(lambda: read(directory / 'writer-reply.json'),
                     lambda value: value is not None and value['id'] == identifier, timeout=30)
    return reply['result']


class Processes:
    """Every process belongs to this test and has its own retained output log."""

    def __init__(self, root, environment, directory):
        self.root, self.environment, self.directory = root, environment, directory
        self.children = []

    def start(self, name, argv):
        path = self.directory / (name + '.log')
        stream = path.open('w')
        try:
            child = subprocess.Popen(argv, env=self.environment, cwd=self.root,
                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        finally:
            stream.close()
        self.children.append((child, path))
        return child, path

    def stop(self, child, timeout=20):
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGINT)
        return child.wait(timeout=timeout)

    def close(self):
        for child, path in reversed(self.children):
            if child.poll() is None and path.stem == 'epoch-driver':
                # The caller creates the stop file first; let the installed driver
                # finish its complete private-namespace teardown before signalling it.
                try:
                    child.wait(timeout=40)
                except subprocess.TimeoutExpired:
                    pass
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGINT)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=10)


def export_events(directory):
    ready = read(directory / 'epoch-ready.json')
    if ready is None:
        return []
    log = Path(ready['epoch_dir']) / 'peer-1.stdout'
    if not log.exists():
        return []
    return [json.loads(line.split('HERMOS_EXPORT ', 1)[1])
            for line in log.read_text().splitlines() if 'HERMOS_EXPORT ' in line]


def start_epoch(processes, topic, *, type_name='sensor_msgs/msg/Image', rate=200, off=False):
    argv = ['ros2', 'run', 'hermos_cpu_export_examples', 'epoch_control',
        str(processes.directory), '--input-topic', '/native' + topic,
        '--output-topic', '/export' + topic, '--type', type_name, '--max-rate', str(rate)]
    if off:
        argv.append('--export-off')
    child, log = processes.start('epoch-driver', argv)
    wait_for(lambda: read(processes.directory / 'epoch-ready.json'))
    wait_for(lambda: read(processes.directory / 'writer-ready.json'))
    if not off:
        wait_for(lambda: export_events(processes.directory),
                 lambda events: any(event['event'] == 'ready' for event in events))
    return child, log


def finish_epoch(processes, child):
    (processes.directory / 'stop').touch()
    assert child.wait(timeout=30) == 0
    result = read(processes.directory / 'epoch-result.json')
    assert result['verified_teardown'] and result['teardown_complete'] and result['echild']
    assert not result['peer_failed'] and not any(result['returncodes'])
    return result
