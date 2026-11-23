"""Benchmark adapters around the pinned, narrowly patched PyNITROS package."""

import ctypes
import hashlib
import os
from pathlib import Path
import stat
import sys


def validate_config(config):
    """Reject an incompatible case before creating CUDA or shared resources."""
    for key, minimum in (('size', 1024), ('samples', 1), ('warmup', 0),
                         ('period_ns', 1), ('blocks', 1)):
        if type(config[key]) is not int or config[key] < minimum:
            raise ValueError(f'invalid {key}')
    if (config['transport'] != 'pynitros' or config['dtype'] != 'uint8' or
            type(config['depth']) is not int or config['depth'] != 4):
        raise ValueError('expected PyNITROS uint8 with depth 4')
    if config['warmup'] + config['samples'] >= 2**63:
        raise ValueError('sequence must fit nonnegative int64')


def sequence_from_frame_id(value):
    """Read the descriptor sequence independently of the GPU payload header."""
    if not value.startswith('g5:') or not value[3:].isdigit():
        raise ValueError('invalid benchmark frame id')
    return int(value[3:])


def file_identity(path):
    """Capture identity rather than relying on a reusable SHM name for cleanup."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError(f'not an owned regular shared-memory object: {path}')
    return dict(path=str(path), device=info.st_dev, inode=info.st_ino,
                uid=info.st_uid, mode=stat.S_IMODE(info.st_mode), bytes=info.st_size)


def owned_resources(builder, *, root=Path('/dev/shm')):
    """Enumerate only the SHM and semaphore objects created by this builder."""
    result = []
    for memory in builder._cuda_memblock_to_cpu_mem.values():
        for name, prefix in ((memory.cpu_shared_mem.name, ''), (memory.lock.name, 'sem.')):
            name = name.lstrip('/')
            if not name or '/' in name or name in ('.', '..'):
                raise ValueError('invalid shared resource name')
            result.append(file_identity(root / (prefix + name)))
    return result


def require_same_resources(resources):
    """Refuse cleanup if a named object was replaced after its creation."""
    for expected in resources:
        if file_identity(Path(expected['path'])) != expected:
            raise RuntimeError(f"owned resource identity changed: {expected['path']}")


def private_shm_inventory():
    """Observe the whole private mount without removing unrelated peer objects."""
    result = []
    for path in sorted(Path('/dev/shm').iterdir()):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue  # Another owned peer may be closing its resources.
        result.append(dict(path=str(path), device=info.st_dev, inode=info.st_ino,
                           uid=info.st_uid, mode=stat.S_IMODE(info.st_mode), bytes=info.st_size))
    return dict(mount_namespace=os.readlink('/proc/self/ns/mnt'),
                ipc_namespace=os.readlink('/proc/self/ns/ipc'),
                shm_device=Path('/dev/shm').stat().st_dev, objects=result)


def competitor_modules():
    """Hash loaded competitor Python modules and their generated native libraries."""
    prefixes = ('isaac_ros_pynitros', 'isaac_ros_nitros_bridge_interfaces',
                'isaac_ros_tensor_list_interfaces', 'posix_ipc')
    paths = set()
    for name, module in list(sys.modules.items()):
        filename = getattr(module, '__file__', None)
        if filename and any(name == prefix or name.startswith(prefix + '.') for prefix in prefixes):
            paths.add(Path(filename).resolve())
    for line in Path('/proc/self/maps').read_text().splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) == 6 and '.so' in parts[5] and any(key in parts[5] for key in prefixes):
            paths.add(Path(parts[5]).resolve())
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


def allow_supervisor_descendants():
    """Permit owned sibling readers' pidfd_getfd under Yama without changing sysctls."""
    parent = os.getppid()
    if parent <= 1:
        raise RuntimeError('PyNITROS publisher requires its owning supervisor')
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(ctypes.c_int(0x59616d61), ctypes.c_ulong(parent), 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'PR_SET_PTRACER for the supervisor failed')
    return parent


class PublisherTransport:
    """Own a fixed PyNITROS pool; input fill and its D2D copy share one stream."""

    def __init__(self, node, config, qos):
        import torch
        from isaac_ros_nitros_bridge_interfaces.msg import NitrosBridgeImage
        from isaac_ros_pynitros.isaac_ros_pynitros_publisher import PyNitrosPublisher
        from isaac_ros_pynitros.pynitros_type_builders.pynitros_image_builder import (
            PyNitrosImageBuilder)

        if not callable(getattr(PyNitrosImageBuilder, 'close', None)):
            raise RuntimeError('expected the pinned no-device-reset PyNITROS adaptation')
        self.ptracer = allow_supervisor_descendants()
        self.config = config
        self.builder = PyNitrosImageBuilder(num_buffer=config['blocks'], timeout=1)
        self.builder.create_memblock_pool(config['size'])
        self.builder._first_frame = False
        self.stream = torch.cuda.ExternalStream(int(self.builder._stream), device=0)
        self.input_tensor = torch.empty(config['size'], dtype=torch.uint8, device='cuda:0')
        self.publisher = PyNitrosPublisher(
            node, NitrosBridgeImage, config['topic'], config['topic'] + '_raw', qos_profile=qos)
        self.resources = owned_resources(self.builder)
        self.closed = False

    def manifest(self):
        """Describe explicit ownership; configured bytes are not measured physical VRAM."""
        return dict(owned_resources=self.resources, ptracer_supervisor_pid=self.ptracer,
                    pool_blocks=self.config['blocks'], pool_payload_bytes=(
                        self.config['blocks'] * self.config['size']),
                    vmm_mapped_bytes=sum(item[2] for item in self.builder._cuda_memblock_info),
                    input_tensor_bytes=self.config['size'])

    def publish(self, sequence):
        """Include upstream D2D copy and descriptor building in the publish interval."""
        import cuda.bindings.driver as driver
        from std_msgs.msg import Header

        header = Header()
        header.frame_id = f'g5:{sequence}'
        size = self.config['size']
        built = self.builder.build(driver.CUdeviceptr(self.input_tensor.data_ptr()),
                                   1, size, size, 'mono8', header, 0, False, event=None)
        self.publisher.publish(built)

    def stop_receiving(self):
        """Publishers have no input subscription to disable."""

    def close(self):
        """Close exact owned names after publication and reader callbacks have stopped."""
        if self.closed:
            return
        self.stream.synchronize()
        require_same_resources(self.resources)
        for memory in self.builder._cuda_memblock_to_cpu_mem.values():
            memory.lock.acquire()
            try:
                refs, _ = memory.get_value()
            finally:
                memory.lock.release()
            if refs != 0:
                raise RuntimeError(f'cannot close PyNITROS pool with {refs} active reads')
        self.builder.close()
        remaining = [item['path'] for item in self.resources if Path(item['path']).exists()]
        if remaining:
            raise RuntimeError(f'owned PyNITROS resources remain: {remaining}')
        self.closed = True


class SubscriberTransport:
    """Keep upstream mapping/event caching and release each view after its callback."""

    def __init__(self, node, config, qos, callback):
        from isaac_ros_nitros_bridge_interfaces.msg import NitrosBridgeImage
        from isaac_ros_pynitros.isaac_ros_pynitros_subscriber import PyNitrosSubscriber

        if not callable(getattr(PyNitrosSubscriber, 'close', None)):
            raise RuntimeError('expected the pinned event-cache PyNITROS adaptation')
        self.node = node
        self.subscriber = PyNitrosSubscriber(
            node, NitrosBridgeImage, config['topic'],
            enable_ros_subscribe=False, qos_profile=qos)
        self.subscriber.create_subscription(callback)
        self.resources = []
        self.receiving = True
        self.closed = False

    def manifest(self):
        return dict(owned_resources=[], cached_mappings=len(self.subscriber._cuda_memblock_mapping),
                    cached_events=len(self.subscriber._comparison_events))

    def stop_receiving(self):
        """Stop new callback admission before SAVED, preceding publisher pool cleanup."""
        if self.receiving:
            self.node.destroy_subscription(self.subscriber.subscription)
            self.receiving = False

    def close(self):
        if not self.closed:
            self.stop_receiving()
            self.subscriber.close()
            self.closed = True
