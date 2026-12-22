"""Apply an opt-in per-peer CPU assignment before the ROS and CUDA threads start."""
import os
import runpy
import sys


def validate(cpus, subscribers):
    """Require one distinct CPU from the inherited mask for each process."""
    if len(cpus) != subscribers + 1 or len(set(cpus)) != len(cpus):
        raise ValueError('assign one distinct CPU to the publisher and each subscriber')
    if not set(cpus) <= os.sched_getaffinity(0):
        raise ValueError('requested CPU outside the inherited affinity mask')


def main():
    """Start the same peer in this process, preserving registration and the preload."""
    cpu = int(sys.argv[1])
    target = sys.argv[2]
    if target not in ('gpupeer', 'rclpy_hermos_gpu.launch'):
        raise ValueError('unsupported peer module')
    validate([cpu], 0)
    os.sched_setaffinity(0, {cpu})
    sys.argv = sys.argv[2:]
    runpy.run_module(target, run_name='__main__', alter_sys=True)


if __name__ == '__main__':
    main()
