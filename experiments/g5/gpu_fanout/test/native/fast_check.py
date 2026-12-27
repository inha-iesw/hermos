"""Verification for the isolated caller publication and full-byte GPU sum."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.g5.gpu_fanout.native.fastpath.build import roots
from experiments.g5.gpu_fanout.native.fastpath.runtime import PackedFill, PackedSum, publisher_environment
from experiments.g5.gpu_fanout.run import SIZES


def check_worker(tag):
    """Exercise the exact patched source and old worker suite in one host process."""
    build = roots(tag)[0]
    src = build / 'source/rclpy_zc'
    with TemporaryDirectory(dir=build) as tmp:
        test = Path(tmp) / 'test_direct'
        subprocess.run(['c++', '-std=c++17', '-pthread', '-O1', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-I', src / 'include',
                        src / 'src/publisher_worker.cpp', src / 'test/test_publisher_worker.cpp',
                        Path(__file__).with_name('direct_test.cpp'), '-lgtest', '-lgtest_main',
                        '-o', test], check=True)
        subprocess.run([test], timeout=60, check=True)


def check_gpu(tag, tests):
    """Compare the independent full byte sums, then exercise direct GPU IPC endpoints."""
    import torch

    if not os.getenv('G3_PEER_LOG_ROOT'):
        raise RuntimeError('device verification requires the official runner')
    stream = torch.cuda.Stream(device=0)
    total = 0
    with torch.cuda.stream(stream):
        packed = PackedSum(torch, stream, tag)
        fill = PackedFill(torch, stream, tag)
        torch.manual_seed(306)
        for size in (16, 4096, 4112, *SIZES):
            data = torch.empty(size, dtype=torch.uint8, device=stream.device)
            for seq in (0, 249, 251, 2**40 + 41):
                fill(data, seq)
                reference = torch.full_like(data, seq % 251)
                reference[:8].view(torch.int64).fill_(seq)
                if not torch.equal(data, reference):
                    raise ValueError(f'incorrect GPU fill at {size} bytes')
            for prepare in (lambda: data.fill_(255), lambda: data.random_(0, 256),
                            lambda: data.zero_(), lambda: data[-1].fill_(1)):
                prepare()
                actual = packed(data)
                expected = data.sum(dtype=torch.int64)
                stream.synchronize()
                if int(actual.item()) != int(expected.item()):
                    raise ValueError(f'incorrect GPU reduction at {size} bytes')
                total += 1
        for invalid in (data[1:17], data[:17], data[::2], data.view(torch.int32), data[:0]):
            try:
                packed(invalid)
            except ValueError:
                continue
            raise ValueError('invalid GPU reduction input accepted')
    print('Full sum matches torch.int64', total, 'checks, fills match', fill.calls,
          'checks, 5 invalid layouts rejected', flush=True)
    env = os.environ | publisher_environment(dict(arm='D', fast_id=tag)) | {'G4_RUN_DEVICE': '1'}
    subprocess.run([sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-q',
                    *[f'{tests}/test_transport.py::test_tensor_transport[python-python-{dtype}]'
                      for dtype in ('uint8', 'float32')],
                    f'{tests}/test_transport.py::test_tensor_crash_recovery_preserves_independent_epoch'],
                   env=env, check=True)
