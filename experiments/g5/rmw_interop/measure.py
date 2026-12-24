"""Alternate fresh Fast DDS and rmw_hermos processes on the same host."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
from select import select
import signal
import subprocess
import sys
from xml.etree import ElementTree

from ament_index_python.packages import get_package_prefix
from domain_coordinator import domain_id

from analyze import analyze, order


def describe(peer):
    versions = {}
    artifacts = [peer, Path(__file__), Path(__file__).with_name('client.py'),
                 Path(__file__).with_name('analyze.py')]
    for name in ('rmw', 'rmw_implementation', 'rmw_fastrtps_cpp', 'rmw_fastrtps_shared_cpp',
                 'rmw_hermos', 'rclcpp', 'rclpy'):
        prefix = Path(get_package_prefix(name))
        xml = ElementTree.parse(prefix / 'share' / name / 'package.xml')
        versions[name] = xml.findtext('version')
        if name.startswith('rmw_'):
            artifacts.append(prefix / 'lib' / f'lib{name}.so')
    for name in ('fastrtps', 'fastcdr'):
        library = Path(get_package_prefix('rmw_fastrtps_cpp')) / 'lib' / f'lib{name}.so'
        if library.exists():
            artifacts.append(library)
            versions[name] = library.resolve().name
    return dict(versions=versions, host=platform.platform(), ros=os.environ['ROS_DISTRO'],
                python=platform.python_version(), started=datetime.now(timezone.utc).isoformat(),
                sha256={str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in artifacts})


def run(args, pair, slot, rmw, domain):
    directory = args.output / f'{pair:02d}-{slot}-{rmw}'
    directory.mkdir()
    env = dict(os.environ, ROS_DOMAIN_ID=str(domain), ROS_LOCALHOST_ONLY='1', SKIP_DEFAULT_XML='1',
               ROS_LOG_DIR=str(directory.resolve()), RMW_IMPLEMENTATION=rmw)
    for key in ('LD_PRELOAD', 'FASTRTPS_DEFAULT_PROFILES_FILE', 'FASTDDS_DEFAULT_PROFILES_FILE',
                'ROS_DISCOVERY_SERVER', 'RMW_FASTRTPS_USE_QOS_FROM_XML'):
        env.pop(key, None)
    namespace = f'/wp8_{os.getpid()}_{pair}_{slot}'
    command = [args.peer, '--ros-args', '-r', f'__ns:={namespace}']
    client = [sys.executable, Path(__file__).with_name('client.py'), directory,
              namespace, str(args.warmup), str(args.samples)]
    with (directory / 'process.log').open('x') as log, subprocess.Popen(
            command, env=env, stdout=subprocess.PIPE, stderr=log, text=True) as peer:
        try:
            if not select([peer.stdout], [], [], 10)[0] or peer.stdout.readline().strip() != rmw:
                raise RuntimeError(f'C++ executor failed to select {rmw} in {directory}')
            affinity = sorted(os.sched_getaffinity(peer.pid))
            subprocess.run(client, env=env, stdout=log, stderr=log, check=True, timeout=180)
            if peer.poll() is not None:
                raise RuntimeError(f'C++ executor exited early in {directory}')
        finally:
            if peer.poll() is None:
                peer.send_signal(signal.SIGINT)
            try:
                peer.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                peer.kill()
                peer.communicate()
                raise
        if peer.returncode != 0:
            raise RuntimeError(f'C++ executor returned {peer.returncode} in {directory}')
    meta = dict(rmw=rmw, pair=pair, slot=slot, domain=domain, affinity=affinity,
                peer_exit=peer.returncode)
    (directory / 'peer.json').write_text(json.dumps(meta, indent=2) + '\n')
    print(f'completed {directory}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New results directory')
    parser.add_argument('--peer', type=Path,
                        default=Path('build/hermos/wp8/rmw_hermos/test/rmw_hermos_peer'))
    parser.add_argument('--pairs', type=int, default=6)
    parser.add_argument('--warmup', type=int, default=64)
    parser.add_argument('--samples', type=int, default=1000)
    args = parser.parse_args()
    if args.pairs < 2 or args.pairs % 2 or args.warmup < 1 or args.samples < 2:
        parser.error('use an even number of pairs >= 2, warmup >= 1 and samples >= 2')
    protocol = describe(args.peer)
    protocol.update(pairs=args.pairs, warmup=args.warmup, samples=args.samples,
                    order=[order(pair) for pair in range(1, args.pairs + 1)],
                    qos='reliable keep_last 10', schedule='one outstanding request',
                    topics={'fixed': 'std_msgs/UInt64', 'image': 'sensor_msgs/Image 640x480 RGB8'},
                    metrics=['publish_ns', 'roundtrip_ns'])
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'protocol.json').write_text(json.dumps(protocol, indent=2) + '\n')
    for pair, implementations in enumerate(protocol['order'], start=1):
        with domain_id() as domain:
            for slot, rmw in enumerate(implementations, start=1):
                run(args, pair, slot, rmw, domain)
    analyze(args.output)


if __name__ == '__main__':
    main()
