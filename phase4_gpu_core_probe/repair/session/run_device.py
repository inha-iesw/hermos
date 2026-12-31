# No session JSON means preflight failed; an existing stage is never overwritten.
# Missing test_exit_code means the test command did not complete.
# Exit 70 means teardown failed; otherwise preserve the test's exit code.
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import signal
import subprocess
import sys
import time

if sys.flags.optimize:
    raise SystemExit('device runner requires Python assertions; remove -O/PYTHONOPTIMIZE')


def preexisting_module_version(name):
    """Snapshot the unrelated module, preserving absence as a valid baseline."""
    module = Path('/sys/module') / name
    return (module / 'srcversion').read_text().strip() if module.exists() else None


def live_process_group(group):
    """Read only the pinned group's members; zombies cannot retain device FDs."""
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_bytes().rsplit(b')', 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if int(fields[2]) == group and fields[0] not in (b'Z', b'X'):
            return True
    return False


def run_test(command, log, environment, timeout, interrupted, record):
    """Bound an owned command; allow graceful cleanup before escalating its group."""
    if interrupted:
        record.update(command_stop_reason='signal', interrupt_signal=interrupted[0])
        return 128 + interrupted[0]
    child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                             env=environment, start_new_session=True)
    record['test_process_reaped'] = False
    deadline = time.monotonic() + timeout
    status = None
    identity_pinned = True
    try:
        while not interrupted:
            # Keep the leader unreaped until every live member has exited. Its
            # PID pins the process-group identity while we send group signals.
            status = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
            if status is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        if interrupted:
            record['command_stop_reason'] = 'signal'
            record['interrupt_signal'] = interrupted[0]
        elif status is None:
            record['command_stop_reason'] = 'timeout'
    except ChildProcessError as error:
        identity_pinned = False
        raise RuntimeError('test command identity was lost before group cleanup') from error
    finally:
        if not identity_pinned:
            raise RuntimeError('refusing to signal an unowned process group')
        # Recheck an empty scan because /proc enumeration can race fork/exit.
        if live_process_group(child.pid) or live_process_group(child.pid):
            record['command_stop_signals'] = []
            # SIGINT lets pytest unwind its fixtures and registered groups first.
            # Each grace covers the supervisor's documented 163-second shutdown.
            for signum, grace in ((signal.SIGINT, 180), (signal.SIGTERM, 180), (signal.SIGKILL, 5)):
                try:
                    os.killpg(child.pid, signum)
                except ProcessLookupError:
                    break
                record['command_stop_signals'].append(signum)
                deadline = time.monotonic() + grace
                while live_process_group(child.pid) and time.monotonic() < deadline:
                    time.sleep(0.01)
                if not live_process_group(child.pid):
                    break
            if live_process_group(child.pid):
                raise RuntimeError('owned test process group did not exit after SIGKILL')
        code = child.wait(timeout=5)
        record['test_process_reaped'] = True
    if interrupted:
        return 128 + interrupted[0]
    return 124 if record.get('command_stop_reason') == 'timeout' else code


if len(sys.argv) < 3 or not Path(sys.argv[1]).is_absolute() or not sys.argv[2]:
    raise ValueError('expected an absolute stage path followed by a nonempty command')
test_timeout = float(os.environ.get('RCLPY_HERMOS_DEVICE_TIMEOUT_SECONDS', '3600'))
if not math.isfinite(test_timeout) or test_timeout <= 0:
    raise ValueError('RCLPY_HERMOS_DEVICE_TIMEOUT_SECONDS must be positive and finite')
root = Path(__file__).resolve().parents[3]
os.chdir(root)
stage = Path(sys.argv[1])
stage.mkdir(exist_ok=False)
command = sys.argv[2:]
temporary = stage / 'tmp'
peer_logs = stage / 'peers'
temporary.mkdir()
peer_logs.mkdir()
environment = os.environ.copy()
environment.update(TMPDIR=str(temporary), G3_PEER_LOG_ROOT=str(peer_logs))
artifact_root = Path(os.environ.get(
    'RCLPY_HERMOS_DEVICE_BUNDLE', root / 'build/hermos/device-arm64')).resolve()
manifest = json.loads((artifact_root / 'artifacts.json').read_text())
record = {'command': command, 'verified_artifacts': {}, 'artifact_directory': str(artifact_root),
          'temporary_directory': str(temporary), 'peer_log_directory': str(peer_logs),
          'test_timeout_seconds': test_timeout}
for name, entry in manifest['artifacts'].items():
    data = (artifact_root / name).read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    assert actual == entry['sha256'] and len(data) == entry['bytes'], name
    assert int.from_bytes(data[18:20], 'little') == entry['elf_machine'], name
    record['verified_artifacts'][name] = actual
sources = json.loads((artifact_root / 'source-before.json').read_text())
for name in ('hermos', 'agnocast'):
    record[name + '_srcversion'] = preexisting_module_version(name)
for name, expected in sources.items():
    if name in ('loaded_hermos_srcversion', 'loaded_agnocast_srcversion'):
        actual = record[name.removeprefix('loaded_')]
        if actual is not None:
            assert actual == expected
    else:
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, name
record['source_identity_files'] = sum(name not in (
    'loaded_hermos_srcversion', 'loaded_agnocast_srcversion') for name in sources)
module = artifact_root / 'kmod/hermos_rclpy.ko'
assert 'kmod/hermos_rclpy.ko' in record['verified_artifacts']
assert subprocess.check_output(['modinfo', '-F', 'name', str(module)], text=True).strip() == 'hermos_rclpy'
environment['RCLPY_HERMOS_KMOD'] = str(module)
record['kernel'] = os.uname().release
for key in ('vermagic', 'srcversion', 'devmode'):
    record[key] = subprocess.check_output(['modinfo', '-F', key, str(module)], text=True).strip()
    assert record[key], f'missing module {key}; rebuild the device bundle from current sources'
    assert record[key] == manifest[key]
assert record['devmode'] in ('0660', '0666')
assert record['kernel'] == manifest['kernel']
assert os.uname().machine == manifest['architecture']
assert not Path('/sys/module/hermos_rclpy').exists()
assert not Path('/dev/hermos_rclpy').exists()
record['sockets_before'] = sorted(str(p) for p in Path('/tmp').glob('cuda_memory_pool_*.sock'))
record['metadata_before'] = sorted(str(p) for p in Path('/dev/shm').glob('rclpy_zc_gpu_v1_*'))
# glob() would report an unreadable directory as empty; iterdir() raises.
cuda_shm = [p for p in Path('/dev/shm').iterdir() if p.name.startswith('cuda.shm.')]
record['cuda_shm_before'] = {'files': len(cuda_shm), 'bytes': sum(p.stat().st_size for p in cuda_shm)}
loaded = False
interrupted = []
previous_handlers = {number: signal.signal(number, lambda number, frame: interrupted.append(number))
                     for number in (signal.SIGINT, signal.SIGTERM)}
try:
    subprocess.run(['sudo', '-n', 'insmod', str(module)], check=True, start_new_session=True)
    loaded = True
    deadline = time.monotonic() + 3
    while not Path('/dev/hermos_rclpy').exists():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert Path('/sys/module/hermos_rclpy/srcversion').read_text().strip() == record['srcversion']
    device = Path('/dev/hermos_rclpy')
    metadata = device.stat()
    sysfs = Path('/sys/class/hermos_rclpy_class/hermos_rclpy')
    assert stat.S_ISCHR(metadata.st_mode)
    assert (sysfs / 'dev').read_text().strip() == (
        f'{os.major(metadata.st_rdev)}:{os.minor(metadata.st_rdev)}')
    uevent = dict(line.split('=', 1) for line in (sysfs / 'uevent').read_text().splitlines()
                  if '=' in line)
    assert uevent.get('DEVNAME') == device.name and uevent.get('DEVMODE') == record['devmode']
    assert stat.S_IMODE(metadata.st_mode) == int(record['devmode'], 8)
    if not os.access(device, os.R_OK | os.W_OK):
        # This session owns the freshly loaded module and device. Grant only
        # the test process's group access; never widen the node's mode.
        subprocess.run(['sudo', '-n', 'chgrp', str(os.getgid()), str(device)], check=True)
        record['test_device_group'] = os.getgid()
    assert os.access(device, os.R_OK | os.W_OK), 'device is not readable and writable'
    assert stat.S_IMODE(device.stat().st_mode) == int(record['devmode'], 8)
    with (stage / 'device-tests.log').open('w') as log:
        record['test_exit_code'] = run_test(command, log, environment, test_timeout, interrupted, record)
except Exception as error:
    record['session_error'] = repr(error)
finally:
    try:
        if loaded:
            refcount_path = Path('/sys/module/hermos_rclpy/refcnt')
            started = time.monotonic()
            record['refcount_after_tests'] = refcount = int(refcount_path.read_text())
            # The inherited device FD can outlive the peers in the unlink daemon,
            # which polls every second. Never force-unload or use rmmod to poll.
            deadline = started + 5
            while refcount != 0 and time.monotonic() < deadline:
                time.sleep(0.05)
                refcount = int(refcount_path.read_text())
            record['refcount_wait_seconds'] = time.monotonic() - started
            record['refcount_before_unload'] = refcount
            if refcount == 0 and record.get('test_process_reaped', True):
                try:
                    record['rmmod_exit_code'] = subprocess.run(
                        ['sudo', '-n', 'rmmod', 'hermos_rclpy']).returncode
                except OSError as error:
                    record['rmmod_error'] = repr(error)
        record['owned_module_unloaded'] = not Path('/sys/module/hermos_rclpy').exists()
        record['sockets_after'] = sorted(str(p) for p in Path('/tmp').glob('cuda_memory_pool_*.sock'))
        record['metadata_after'] = sorted(str(p) for p in Path('/dev/shm').glob('rclpy_zc_gpu_v1_*'))
        record['preexisting_sockets_preserved'] = record['sockets_after'] == record['sockets_before']
        record['metadata_preserved'] = record['metadata_after'] == record['metadata_before']
        for name in ('hermos', 'agnocast'):
            record[name + '_srcversion_after'] = preexisting_module_version(name)
        record['preexisting_module_preserved'] = all(
            record[name + '_srcversion_after'] == record[name + '_srcversion']
            for name in ('hermos', 'agnocast'))
        cuda_shm = [p for p in Path('/dev/shm').iterdir() if p.name.startswith('cuda.shm.')]
        record['cuda_shm_after'] = {'files': len(cuda_shm), 'bytes': sum(p.stat().st_size for p in cuda_shm)}
        record['cuda_shm_preserved'] = record['cuda_shm_after'] == record['cuda_shm_before']
    except Exception as error:
        record['teardown_error'] = repr(error)
    teardown_ok = (all(record.get(key) for key in (
        'owned_module_unloaded', 'preexisting_sockets_preserved',
        'metadata_preserved', 'preexisting_module_preserved', 'cuda_shm_preserved')) and
        record.get('rmmod_exit_code', 0) == 0 and
        'rmmod_error' not in record and 'teardown_error' not in record)
    record['runner_exit_code'] = record.get('test_exit_code', 1) if teardown_ok else 70
    (stage / 'device-session.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({k: v for k, v in record.items()
                      if k.endswith(('code', 'preserved', 'unloaded', 'error'))}))
    for number, handler in previous_handlers.items():
        signal.signal(number, handler)
sys.exit(record['runner_exit_code'])
