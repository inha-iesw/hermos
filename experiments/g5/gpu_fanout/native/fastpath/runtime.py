"""Keep the caller publication experiment and paired GPU work opt-in and auditable."""

import ctypes
import os
from pathlib import Path
import sys

from .build import kernel, roots


def publisher_environment(case):
    """W and D share a private CPU package. GPU runtime and heap hook stay unchanged."""
    if case.get('arm') not in ('W', 'D'):
        return {}
    cpu = roots(case['fast_id'])[1] / 'rclpy_hermos'
    site = f'local/lib/python{sys.version_info.major}.{sys.version_info.minor}/dist-packages'

    def prepend(key, path):
        return os.pathsep.join(filter(None, (str(path), os.getenv(key))))

    return dict(PYTHONPATH=prepend('PYTHONPATH', cpu / site),
                LD_LIBRARY_PATH=prepend('LD_LIBRARY_PATH', cpu / 'lib'),
                AMENT_PREFIX_PATH=prepend('AMENT_PREFIX_PATH', cpu),
                HERMOS_G5_DIRECT_TX=str(int(case['arm'] == 'D')))


def checked_objects(record, case):
    """Account for the one exact optional GPU library before existing prefix checks."""
    reader = record.get('role') == 'subscriber'
    count = len(record.get('samples', ()))
    if record.get('blocking_wait', False) is not (reader and bool(case.get('blocking'))):
        raise ValueError('unexpected GPU completion wait')
    expected = None
    if not reader and case.get('arm') in ('W', 'D'):
        expected = [0, count] if case['arm'] == 'D' else [count, 0]
    if record.get('publisher_counts') != expected:
        raise ValueError('publisher command counts do not match the selected arm')
    paths = record['loaded_objects']
    libraries = [path for path in paths if Path(path).name == 'libg5_sum.so']
    packed = reader and case.get('packed_sum')
    fill = not reader and case.get('packed_fill')
    if (libraries != ([str(kernel(case['fast_id']))] if packed or fill else []) or
            record.get('fill_calls') != (count if fill else None) or
            record.get('packed_calls') != (count if packed else None)):
        raise ValueError('wrong GPU consumer binary or call count')
    return dict(record, loaded_objects=[path for path in paths if path not in libraries])


def _payload(tensor, device, dtype):
    size = tensor.numel()
    pointer = tensor.data_ptr()
    if (tensor.device != device or tensor.dtype != dtype or not tensor.is_contiguous()
            or not 0 < size <= 512 << 20 or size % 16 or pointer % 16):
        raise ValueError('expected an aligned contiguous uint8 payload on the configured device')
    return pointer, size


class PackedSum:
    """A single-stream, one-in-flight full byte reduction for the two subscriber callbacks.

    The callback synchronizes and consumes the scalar before its next call. Retain
    input, output and scratch through completion, including the final stream drain.
    """

    def __init__(self, torch, stream, tag):
        self.device = stream.device
        self.stream = stream.cuda_stream
        self.dtype = torch.uint8
        self.calls = 0
        with torch.cuda.stream(stream):
            self.scratch = torch.empty(1024, dtype=torch.int64, device=self.device)
            self.result = torch.empty((), dtype=torch.int64, device=self.device)
        self.partial = self.scratch.data_ptr()
        self.output = self.result.data_ptr()
        self.launch = ctypes.CDLL(str(kernel(tag))).g5_sum
        ptr = ctypes.c_void_p
        self.launch.argtypes = [ptr, ctypes.c_uint, ptr, ptr, ptr]
        self.launch.restype = ctypes.c_int

    def __call__(self, tensor):
        ptr, size = _payload(tensor, self.device, self.dtype)
        error = self.launch(ptr, size, self.partial, self.output, self.stream)
        if error:
            raise RuntimeError(f'GPU byte reduction launch failed ({error})')
        self.calls += 1
        return self.result


class PackedFill:
    """Write the benchmark header and all payload bytes in one CUDA stream launch."""

    def __init__(self, torch, stream, tag):
        self.device = stream.device
        self.stream = stream.cuda_stream
        self.dtype = torch.uint8
        self.calls = 0
        self.launch = ctypes.CDLL(str(kernel(tag))).g5_fill
        self.launch.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint64, ctypes.c_void_p]
        self.launch.restype = ctypes.c_int

    def __call__(self, tensor, sequence):
        ptr, size = _payload(tensor, self.device, self.dtype)
        error = self.launch(ptr, size, sequence, self.stream)
        if error:
            raise RuntimeError(f'GPU payload fill failed ({error})')
        self.calls += 1
