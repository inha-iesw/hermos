"""WP7 device premises INV-01 to INV-03.

Each test drives the probes, writes what it observed as JSON, then applies the
verdict in judgement.py: the behaviour recorded on Thor (kernel
6.8.12-1021-tegra, driver 595.78, CUDA 13.2). A failure on another device or
driver means that premise has to be judged again there before the designs that
rely on it are used.
"""

import json
import os
from pathlib import Path
import select
import socket
import subprocess
import time

import pytest

import judgement
from judgement import GIB, MIB, kb


pytestmark = pytest.mark.skipif(
    os.environ.get('WP7_RUN_DEVICE') != '1',
    reason='requires Thor; INV-02 also needs the module loaded by the device session runner')

IMPORTER_FILL = 0x1337BEEF


def available_kb():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1])
    raise RuntimeError('MemAvailable is missing')


def settled_kb():
    """Read MemAvailable once it has stopped moving; freed pages come back late."""
    previous = available_kb()
    for _ in range(40):
        time.sleep(0.5)
        current = available_kb()
        if abs(current - previous) < kb(16 * MIB):
            return current
        previous = current
    raise RuntimeError('MemAvailable did not settle within 20 s')


class Probe:
    """A probe process that prints one JSON line per event or stdin command."""

    def __init__(self, arguments, log, pass_fds=()):
        self.process = subprocess.Popen(
            [str(argument) for argument in arguments], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=log, text=True, bufsize=1, pass_fds=pass_fds)

    def event(self, timeout=60):
        ready, _, _ = select.select([self.process.stdout], [], [], timeout)
        line = self.process.stdout.readline() if ready else ''
        assert line, f'probe gave no answer (exit code {self.process.poll()})'
        return json.loads(line)

    def ask(self, command):
        self.process.stdin.write(command + '\n')
        self.process.stdin.flush()
        return self.event()

    def stop(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=30)
        self.process.stdin.close()
        self.process.stdout.close()


@pytest.fixture
def evidence(tmp_path):
    """Keep observations with the device session; pytest prunes its own tmp_path."""
    root = os.environ.get('G3_PEER_LOG_ROOT')
    directory = Path(root) / 'wp7' if root else tmp_path
    directory.mkdir(exist_ok=True)
    return directory


@pytest.fixture
def gpu_awake(evidence):
    """Hold a CUDA context so the GPU stays active while MemAvailable is compared.

    A runtime-suspended Thor GPU reports about 500 MiB less MemAvailable than an
    active one, which would otherwise be read as part of the first allocation.
    """
    with (evidence / 'hold.stderr').open('a') as log:
        holder = Probe([os.environ['WP7_MEMORY_PROBE'], 'hold'], log)
        try:
            holder.event()
            yield
        finally:
            holder.stop()


def save(evidence, name, record):
    (evidence / f'{name}.json').write_text(json.dumps(record, indent=2) + '\n')


def start_owner(log):
    """Start an owner of 1 GiB and receive the descriptor of its allocation."""
    ours, theirs = socket.socketpair()
    with ours, theirs:
        owner = Probe([os.environ['WP7_MEMORY_PROBE'], 'owner', GIB, theirs.fileno()], log,
                      pass_fds=[theirs.fileno()])
        try:
            ready = owner.event()  # printed after the descriptor was sent
            descriptor = socket.recv_fds(ours, 1, 1)[1][0]
        except BaseException:
            owner.stop()
            raise
    return owner, ready, descriptor


@pytest.mark.parametrize('ending', ['release', 'exit', 'sigkill'])
def test_imported_memory_outlives_its_owner(ending, evidence, gpu_awake):
    """U-1: an import keeps the allocation readable, writable and resident."""
    record = {'premise': 'U-1', 'bytes': GIB, 'owner_ending': ending, 'mem_available_kb': {}}
    memory = record['mem_available_kb']
    importer = None
    with (evidence / f'inv-01-{ending}.stderr').open('w') as log:
        memory['start'] = settled_kb()
        owner, ready, descriptor = start_owner(log)
        try:
            try:
                memory['owner_ready'] = settled_kb()
                importer = Probe([os.environ['WP7_MEMORY_PROBE'], 'importer', descriptor, GIB],
                                 log, pass_fds=[descriptor])
            finally:
                # This copy would keep the 1 GiB alive. It goes once the importer
                # has inherited its own, and also when that step failed.
                os.close(descriptor)
            record['importer'] = importer.event()
            record['owner_alive'] = importer.ask(f'verify {ready["fill"]}')
            memory['imported'] = settled_kb()

            if ending == 'sigkill':
                owner.process.kill()
            else:
                owner.process.stdin.write(ending + '\n')
                owner.process.stdin.flush()
                if ending == 'release':
                    record['owner_release'] = owner.event()
            record['owner_exit_code'] = owner.process.wait(timeout=30)
            memory['owner_gone'] = settled_kb()

            record['owner_gone'] = importer.ask(f'verify {ready["fill"]}')
            record['refill'] = importer.ask(f'fill {IMPORTER_FILL}')
            record['refilled'] = importer.ask(f'verify {IMPORTER_FILL}')
            time.sleep(2)
            record['held_2s'] = importer.ask(f'verify {IMPORTER_FILL}')
            record['importer_release'] = importer.ask('release')
            memory['importer_released'] = settled_kb()
        finally:
            owner.stop()
            if importer is not None:
                importer.stop()
            save(evidence, f'inv-01-{ending}', record)

    judgement.judge_import(record)


def test_unshared_memory_returns_when_its_owner_is_killed(evidence, gpu_awake):
    """Control for U-1: with no import, the owner's exit frees the allocation."""
    record = {'premise': 'U-1 control', 'bytes': GIB, 'mem_available_kb': {}}
    memory = record['mem_available_kb']
    with (evidence / 'inv-01-unshared.stderr').open('w') as log:
        memory['start'] = settled_kb()
        owner, _, descriptor = start_owner(log)
        try:
            os.close(descriptor)
            memory['owner_ready'] = settled_kb()
            owner.process.kill()
            record['owner_exit_code'] = owner.process.wait(timeout=30)
            memory['owner_gone'] = settled_kb()
        finally:
            owner.stop()
            save(evidence, 'inv-01-unshared', record)

    judgement.judge_unshared(record)


def test_shareable_memory_is_committed_at_create_in_2_mib_units(evidence):
    """U-3: where physical memory is taken and returned, and the allocation unit."""
    runs = []
    for _ in range(3):
        output = subprocess.run(
            [os.environ['WP7_MEMORY_PROBE'], 'stages', str(GIB)], check=True,
            capture_output=True, text=True, timeout=120)
        runs.append(json.loads(output.stdout))
    save(evidence, 'inv-03', {'premise': 'U-3', 'runs': runs})

    for run in runs:
        judgement.judge_stages(run)


def exit_trials(mode, trials, evidence, name=None, private_bytes=512 * MIB):
    """Run the INV-02 observer and return its trials after checking they are valid."""
    name = name or f'inv-02-{mode}'
    libraries = Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE']) / 'lib'
    environment = dict(
        os.environ, HERMOS_DEVICE_PATH='/dev/hermos_rclpy', HERMOS_BRIDGE_MODE='off',
        HERMOS_NO_DISCOVERY_AGENT='1',
        WP7_VICTIM_PRELOAD=str(libraries / 'libhermos_heaphook.so'),
        LD_LIBRARY_PATH=f'{libraries}:{os.environ.get("LD_LIBRARY_PATH", "")}')
    with (evidence / f'{name}.stderr').open('w') as log:
        result = subprocess.run(
            [os.environ['WP7_EXIT_OBSERVER'], mode, str(trials), os.environ['WP7_EXIT_VICTIM'],
             '200', str(private_bytes)],
            env=environment, stdout=subprocess.PIPE, stderr=log, text=True, timeout=600)
    records = [json.loads(line) for line in result.stdout.splitlines()]
    save(evidence, name, {'premise': 'U-2', 'mode': mode, 'victim_private_bytes': private_bytes,
                          'exit_code': result.returncode, 'trials': records})

    assert result.returncode == 0 and len(records) == trials
    return judgement.judge_exit_trials(records, private_bytes)


def test_a_live_victim_overwrites_the_sentinel(evidence):
    """Control for U-2: the sampling detects GPU writes from another process."""
    judgement.judge_control(exit_trials('control', 3, evidence))


def test_gpu_work_and_context_are_gone_when_the_parent_sees_the_exit(evidence):
    """U-2 holds at waitid(): no write around or after it, and the private memory is back.

    Observed without a gap from the kill to 200 ms after waitid() reports the
    exit, with 512 MiB and with 4 GiB of victim memory to tear down.
    """
    for name, trials, private_bytes in (('inv-02-waitpid', 30, 512 * MIB),
                                        ('inv-02-waitpid-4gib', 10, 4 * GIB)):
        judgement.judge_parent_exit(
            exit_trials('waitpid', trials, evidence, name=name, private_bytes=private_bytes),
            private_bytes)


def test_gpu_work_outlasts_the_kernel_module_notification(evidence):
    """U-2 does not hold when the kernel module drops the victim's references.

    The module acts on the sched_process_exit tracepoint. On Thor the victim's
    kernel was still writing after it in every recorded trial, so that
    notification cannot stand for the end of the process's GPU work. A run in
    which no trial shows a write means the ordering changed and REF-04 can be
    revisited.
    """
    judgement.judge_module_notification(exit_trials('kmod', 30, evidence))
    # How long the rest of the teardown takes with more GPU memory to free.
    exit_trials('kmod', 10, evidence, name='inv-02-kmod-4gib', private_bytes=4 * GIB)
