"""CPU-only rclpy teardown reproducer. Each debugger starts its own fresh test child."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from experiments.g5.harness import peer_environment
from .close import audit_intervals, serialized_destroy


def _wait(condition):
    end = time.monotonic() + 20
    while not condition():
        if time.monotonic() >= end:
            raise TimeoutError('peer discovery or close barrier')
        time.sleep(.002)


def _peer(args):
    import rclpy
    from rclpy.context import Context
    from rclpy.node import Node
    from rclpy.signals import SignalHandlerOptions

    rank = args.rank
    if args.pin:
        os.sched_setaffinity(0, [sorted(os.sched_getaffinity(0))[rank]])
    for iteration in range(args.rounds):
        root = args.output / str(iteration)
        prefix = f'g5_close_{args.group}_{iteration}_'
        context = Context()
        rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
        node = Node(prefix + str(rank), context=context)
        _wait(lambda: sum(name.startswith(prefix) for name in node.get_node_names()) == args.peers)
        (root / f'{rank}.ready').touch()
        _wait(lambda: len(list(root.glob('*.ready'))) == args.peers)
        _wait(lambda: (root / 'release').exists())
        target = int((root / 'release').read_text())
        time.sleep(max(0, (target - time.monotonic_ns()) / 1e9))
        trace = root / f'{rank}.json'
        if args.serial:
            serialized_destroy(node.destroy_node, root / 'release', trace)
        else:
            start = time.monotonic_ns()
            node.destroy_node()
            trace.write_text(json.dumps([start, start, time.monotonic_ns()]))
        context.shutdown()
        (root / f'{rank}.done').touch()
        _wait(lambda: len(list(root.glob('*.done'))) == args.peers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--rounds', type=int, default=10)
    parser.add_argument('--peers', type=int, choices=range(2, 10), default=9)
    parser.add_argument('--serial', action='store_true')
    parser.add_argument('--pin', action='store_true')
    parser.add_argument('--gdb', action='store_true')
    parser.add_argument('--rank', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--group', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.getenv('LD_PRELOAD') or args.rounds < 1:
        parser.error('positive round count and non-preloaded peers required')
    if args.rank is not None:
        return _peer(args)
    args.output.mkdir()
    for iteration in range(args.rounds):
        (args.output / str(iteration)).mkdir()
    env = os.environ | peer_environment('rmw_fastrtps_cpp', hermos=False, heaphook=None)
    env['PYTHONFAULTHANDLER'] = '1'
    command = [sys.executable, '-B', '-m', __spec__.name, *sys.argv[1:], '--group', str(os.getpid())]
    if args.gdb:
        command = ['gdb', '-nx', '--batch', '--return-child-result',
                   '-ex', 'set disable-randomization off', '-ex', 'set print thread-events off',
                   '-ex', 'run', '-ex', 'thread apply all bt 24', '--args', *command]
    processes = []
    report = dict(command=command, domain=env['ROS_DOMAIN_ID'], completed=0, overlapping=0)
    with ExitStack() as stack:
        try:
            for rank in range(args.peers):
                log = stack.enter_context((args.output / f'{rank}.log').open('x'))
                processes.append(subprocess.Popen(
                    [*command, '--rank', str(rank)], env=env, stdout=log, stderr=subprocess.STDOUT))
            for iteration in range(args.rounds):
                root = args.output / str(iteration)
                _wait(lambda: len(list(root.glob('*.ready'))) == args.peers)
                target = time.monotonic_ns() + 100_000_000
                (root / 'target').write_text(str(target))
                (root / 'target').rename(root / 'release')
                _wait(lambda: len(list(root.glob('*.done'))) == args.peers)
                times = sorted(json.loads((root / f'{i}.json').read_text())[1:]
                               for i in range(args.peers))
                if args.serial:
                    audit_intervals(times, args.peers, target)
                report['overlapping'] += any(t[1] > u[0] for t, u in zip(times, times[1:]))
                report['completed'] += 1
        finally:
            report['exits'] = [p.wait(timeout=45) for p in processes]
            (args.output / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
            print(report)
    if any(report['exits']):
        raise RuntimeError('failed ROS peer')


if __name__ == '__main__':
    main()
