"""Installed supervisor driver for the finite CPU export acceptance scenario."""

import argparse
import os
from pathlib import Path
import time

from hermos_runtime.environment import peer_environment, resolve_installation
from hermos_runtime.supervision.isolated import IsolatedEpoch

from .protocol import write


def main():
    """Start directly registered peers and preserve the complete teardown result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--input-topic', required=True)
    parser.add_argument('--output-topic', required=True)
    parser.add_argument('--type', default='sensor_msgs/msg/Image')
    parser.add_argument('--max-rate', default='200')
    parser.add_argument('--queue-depth', default='4')
    parser.add_argument('--export-off', action='store_true')
    args = parser.parse_args()
    base = os.environ.copy()
    base.pop('LD_PRELOAD', None)
    installation = resolve_installation(providers=['rclpy_hermos_adapters', 'hermos_cpu_export_examples'])
    payload = peer_environment(installation, base)
    commands = [dict(id='writer', role='cpu', package='hermos_runtime',
        argv=['hermos_cpu_peer', 'hermos_cpu_export_examples.pipeline.producer:create',
              str(args.directory), args.input_topic, args.type], env=payload)]
    if not args.export_off:
        commands.append(dict(id='exporter', role='cpu', package='hermos_cpu_export_examples',
            argv=['hermos_dds_export_peer', '--input-topic', args.input_topic,
                  '--output-topic', args.output_topic, '--type', args.type,
                  '--queue-depth', args.queue_depth, '--max-rate', args.max_rate,
                  '--reliability', 'reliable', '--durability', 'volatile'], env=payload))
    epoch = IsolatedEpoch(commands, args.directory / 'epoch', startup_timeout=20, stop_timeout=5)
    try:
        epoch.start()
        write(args.directory / 'epoch-ready.json', dict(pid=os.getpid(), peers=epoch.peers,
            epoch_dir=str(epoch.epoch_dir), module=str(Path(__file__).resolve())))
        deadline = time.monotonic() + 90
        while not (args.directory / 'stop').exists():
            if epoch.poll() is not None:
                raise RuntimeError('a registered E4 peer exited before requested shutdown')
            if time.monotonic() >= deadline:
                raise TimeoutError('E4 acceptance scenario exceeded its deadline')
            time.sleep(0.02)
    finally:
        result = epoch.stop()
        if result is not None:
            write(args.directory / 'epoch-result.json', result)
    if not result['verified_teardown'] or result['peer_failed'] or any(result['returncodes']):
        raise RuntimeError('E4 peer group did not shut down normally')
    return 0
