"""Own native test children so one may exit without ending the supervised epoch."""

import json
import os
from pathlib import Path
import subprocess
import sys

from hermos_runtime.environment.manifest import resolve_installation
from hermos_runtime.environment.peer import peer_environment
from hermos_runtime.supervision.registration import Registration


def response(child):
    while line := child.stdout.readline():
        line = line.rstrip('\n')
        if line.startswith('READY ') or line in {'END', 'OK', 'YES', 'NO'}:
            return line
    raise RuntimeError(f'native peer exited before replying: {child.poll()}')


def main():
    children, records = [], []
    installation = resolve_installation()
    environment = peer_environment(installation)
    # The controller owns the registration. Its initialized children share the epoch namespace.
    for key in ('G3_RECOVERY_MANIFEST', 'G3_RECOVERY_ACK', 'G3_RECOVERY_START_TIMEOUT'):
        environment.pop(key, None)
    try:
        if len(sys.argv) > 3:
            import ctypes
            library = Path(os.environ['RCLPY_HERMOS_DEVICE_BUNDLE']) / 'lib/libhermos_ioctl_wrapper.so'
            add_rule = ctypes.CDLL(str(library)).add_hermos_domain_bridge_rule
            add_rule.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32]
            add_rule.restype = ctypes.c_int
            source, target, from_domain, to_domain = json.loads(sys.argv[3])
            os.environ['HERMOS_DEVICE_PATH'] = str(installation.device)
            if add_rule(source.encode(), target.encode(), from_domain, to_domain) != 0:
                raise RuntimeError('domain bridge registration failed')
        for index, (domain, topics) in enumerate(json.loads(sys.argv[2])):
            child = subprocess.Popen([sys.argv[1], *topics], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, text=True, bufsize=1,
                env={**environment, 'ROS_DOMAIN_ID': str(domain)})
            children.append(child)
            while (line := response(child)) != 'END':
                records.append(f'READY {index} {line.removeprefix("READY ")}')
        Registration.from_environment(required=True).wait([])
        print('\n'.join([*records, 'END']), flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command == 'exit':
                break
            index, command = command.split(' ', 1)
            child = children[int(index)]
            child.stdin.write(command + '\n')
            child.stdin.flush()
            if command == 'exit':
                result = child.wait(timeout=5)
                if result != 0:
                    raise RuntimeError(f'native peer exit: {result}')
                print('EXIT 0', flush=True)
            else:
                print(response(child), flush=True)
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=5)
            child.stdout.close()
            if not child.stdin.closed:
                child.stdin.close()
        if any(child.returncode != 0 for child in children):
            raise RuntimeError('native peer failed')


if __name__ == '__main__':
    main()
