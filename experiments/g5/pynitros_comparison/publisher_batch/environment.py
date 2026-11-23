"""Low-rate host observations, identical across arms and outside payload peers."""

import json
from pathlib import Path
import subprocess
import threading
import time


def snapshot():
    values = {}
    for pattern in ('cpu[0-9]*/cpufreq/scaling_cur_freq',
                    'cpu[0-9]*/cpuidle/state*/time', 'cpu[0-9]*/cpuidle/state*/usage'):
        for path in Path('/sys/devices/system/cpu').glob(pattern):
            values[str(path)] = path.read_text().strip()
    gpu = Path('/sys/class/devfreq/gpu-gpc-0')
    for name in ('cur_freq', 'min_freq', 'max_freq', 'governor'):
        path = gpu / name
        if path.exists():
            values[str(path)] = path.read_text().strip()
    processes = []
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            raw = path.read_text()
            comm, suffix = raw[raw.index('(') + 1:].rsplit(')', 1)
            fields = suffix.split()
            processes.append(dict(pid=int(path.parent.name), comm=comm,
                                  cpu_ticks=int(fields[11]) + int(fields[12]),
                                  start_ticks=int(fields[19])))
        except (OSError, ValueError, IndexError):
            continue  # A process may exit between listing and reading /proc.
    return dict(monotonic_ns=time.monotonic_ns(), sysfs=values, processes=processes,
                proc_stat=Path('/proc/stat').read_text())


def gpu_snapshot():
    commands = {'gpu': 'gpu=utilization.gpu,clocks.current.graphics,power.draw',
                'processes': 'compute-apps=pid,process_name,used_gpu_memory'}
    result = {}
    for key, query in commands.items():
        value = subprocess.run(['nvidia-smi', '--query-' + query, '--format=csv,noheader'],
                               capture_output=True, text=True, timeout=5)
        result[key] = dict(returncode=value.returncode, stdout=value.stdout, stderr=value.stderr)
    return dict(monotonic_ns=time.monotonic_ns(), **result)


class Monitor:
    """Persist one-second snapshots; GPU CLI runs only before/after the case."""

    def __init__(self, path):
        self.path = path
        self.stop = threading.Event()
        self.samples = []
        self.failure = None

    def _run(self):
        try:
            while not self.stop.is_set():
                self.samples.append(snapshot())
                self.stop.wait(1.0)
        except BaseException as error:
            self.failure = repr(error)

    def __enter__(self):
        self.before = gpu_snapshot()
        self.thread = threading.Thread(target=self._run, name='batch-environment')
        self.thread.start()
        return self

    def __exit__(self, *error):
        self.stop.set()
        self.thread.join()
        self.path.write_text(json.dumps(dict(period_seconds=1, samples=self.samples,
                                             gpu_before=self.before, gpu_after=gpu_snapshot(),
                                             failure=self.failure), indent=2) + '\n')
        if self.failure and error[0] is None:
            raise RuntimeError('environment monitor failed: ' + self.failure)
