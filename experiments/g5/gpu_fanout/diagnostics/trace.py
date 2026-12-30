"""Trace just the registered G5 peer tree inside the G4 diagnostic namespace."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys

from experiments.g5.cpu_latency.provenance import ROOT, digest


WORKER = ROOT / 'rclpy_hermos_gpu/test/integration/copy_trace/namespace_worker.py'
NSYS = '/usr/local/cuda-13.2/bin/nsys'


def trace_command(path):
    """CUDA and NVTX only. Leave the shared machine's scheduling and clocks alone."""
    return [NSYS, 'profile', '--trace=cuda,nvtx', '--cuda-trace-all-apis=true',
            '--sample=none', '--cpuctxsw=none', '--wait=all', '--export=sqlite',
            '--output=' + str(path / 'trace'), sys.executable, '-B', '-m',
            'experiments.g5.gpu_fanout.diagnostics.trace', str(path)]


def trace_identity(identity):
    """Record the exact launcher and version alongside the archived experiment sources."""
    identity['source_sha256'][str(WORKER.relative_to(ROOT))] = digest(WORKER)
    identity['nsys_version'] = subprocess.check_output([NSYS, '--version'], text=True).strip()


def verify_trace(path, records):
    """Verify worker drain and registered peer ownership independently of IsolatedEpoch."""
    from .timeline import timeline

    worker = json.loads((path / 'diagnostic.json').read_text())
    group, = json.loads((path / 'group/recovery.json').read_text())['epochs']
    isolation = worker['isolation']
    if (worker.get('diagnostic_only') is not True or worker.get('command_exit_code') != 0 or
            worker.get('echild') is not True or any(c['returncode'] != 0 for c in worker['descendants']) or
            isolation['before']['ipc'] == isolation['after']['ipc'] or
            isolation['before']['mnt'] == isolation['after']['mnt'] or
            not isolation['no_new_privs'] or isolation['uid'] <= 0 or
            group.get('registered') is not True or group.get('confirmed_dead') is not True or
            group.get('cleanup') != 'complete' or group.get('returncodes') != [0] * len(records) or
            [p['pid'] for p in group['peers']] != [p['pid'] for p in records] or
            not (path / 'trace.sqlite').is_file()):
        raise ValueError('invalid diagnostic teardown, peer identity or trace')
    # A successful profiler exit can still produce an empty or partial trace.
    timeline(path / 'trace.sqlite', records)


def profile(commands, path):
    """Run the profiler after the existing bootstrap has dropped privileges."""
    from hermos_runtime.supervision.isolated import trusted_bootstrap

    command = trace_command(path)
    (path / 'nsys-command.json').write_text(json.dumps(command, indent=2) + '\n')
    (path / 'peers.json').write_text(json.dumps(commands, indent=2) + '\n')
    environment = dict(os.environ, G5_TRACE_HOST_MNT=os.readlink('/proc/self/ns/mnt'),
                       G5_TRACE_HOST_IPC=os.readlink('/proc/self/ns/ipc'))
    request = dict(command=command, cwd=str(ROOT), environment=environment)
    with (path / 'nsys.log').open('x') as log:
        subprocess.run(['sudo', '-n', '/usr/bin/python3', '-I', '-B', trusted_bootstrap(),
                        str(WORKER), str(path)], env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'},
                       cwd='/', input=json.dumps(request), text=True, stdout=log,
                       stderr=subprocess.STDOUT, check=True)


def _drive(path):
    """Keep each GPU process a direct Group child, as required for registration."""
    from hermos_runtime.supervision.control import write_pipe
    from hermos_runtime.supervision.group import Group
    from ..epoch import drive_fanout
    from .clocks import sample_clocks

    if os.getuid() == 0 or os.getresuid() != (os.getuid(),) * 3:
        raise RuntimeError('trace requires the unprivileged diagnostic worker')
    if any(os.readlink('/proc/self/ns/' + name) == os.environ['G5_TRACE_HOST_' + name.upper()]
           for name in ('mnt', 'ipc')):
        raise RuntimeError('expected private mount and IPC namespaces')
    case = json.loads((path / 'config.json').read_text())
    commands = json.loads((path / 'peers.json').read_text())
    if not case.get('nsys_trace') or case.get('headline_eligible') is not False:
        raise ValueError('trace must be excluded from latency comparisons')

    class TraceGroup(Group):
        def poll(self):
            return next((p.returncode for p in self.processes if p.poll() is not None), None)

        def send(self, peer, line):
            write_pipe(self.processes[peer].stdin.fileno(), (line + '\n').encode(), self.stop_timeout)

    # Preserve each peer's normal loader contract. The Nsight launcher may
    # preload its own agent into this coordinator. CUDA/NVTX use their hooks.
    os.environ.pop('LD_PRELOAD', None)
    group = TraceGroup(commands, path / 'group', startup_timeout=150, stop_timeout=20)
    group.start()
    try:
        with sample_clocks(path) if case.get('trace_clocks') else nullcontext():
            drive_fanout(group, len(commands), path, case['warmup'] + case['samples'],
                         case['period_ns'], 150, case.get('serial_close', False))
    finally:
        group.stop('trace complete')


if __name__ == '__main__':
    _drive(Path(sys.argv[1]))
