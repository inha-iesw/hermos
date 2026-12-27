"""Worker-local, pre-filled CUDA input. No ROS, HERM0S binding or IPC is used."""

import json
import os
import threading
import time


def sample(torch, stream, reader, case, barrier, epoch):
    """Match the fanout reduction and event wait on one explicit stream per reader."""
    size = case['size']
    marker = reader + 1
    count = case['samples'] + case['warmup']
    event = torch.cuda.Event(enable_timing=False, blocking=case['blocking'])
    rows, pending = [], []
    with torch.cuda.stream(stream):
        tensor = torch.full((size,), marker, dtype=torch.uint8, device='cuda:0')
        header = tensor[:8].view(torch.int64)
        header.fill_(marker)
        source = tensor if case['work'] == 'full' else tensor[:8]
        expected = (source.numel() - 8) * marker + marker
        stream.synchronize()

    # The barrier also bounds continuous work to one operation per reader per ID.
    barrier.wait()
    if reader == 0:
        epoch.value = time.monotonic_ns() + 5_000_000
    rate = case['rate_hz']
    cpu_start = None
    for index in range(count):
        barrier.wait()
        if rate:
            target = epoch.value + index * 1_000_000_000 // rate
            delay = target - time.monotonic_ns()
            if delay > 0:
                time.sleep(delay / 1e9)
        if index == case['warmup']:
            cpu_start = time.thread_time_ns()
        start = time.monotonic_ns()
        with torch.cuda.stream(stream):
            checksum = source.sum(dtype=torch.int64)
            event.record(stream)
        submitted = time.monotonic_ns()
        event.synchronize()
        done = time.monotonic_ns()
        if case['validation'] == 'inline':
            with torch.cuda.stream(stream):
                if int(header.item()) != marker or int(checksum.item()) != expected:
                    raise RuntimeError(f'wrong local checksum for reader {reader}, ID {index}')
        else:
            pending.append(checksum)
        rows.append([index, start, submitted, done, time.monotonic_ns()])
    cpu_ns = time.thread_time_ns() - cpu_start
    # Do not let deferred scalar transfers contend with the slowest reader.
    barrier.wait()
    if pending:
        with torch.cuda.stream(stream):
            if int(header.item()) != marker or torch.stack(pending).tolist() != [expected] * count:
                raise RuntimeError(f'wrong deferred checksum for reader {reader}')
    return dict(samples=rows, measured_thread_cpu_ns=cpu_ns, expected_checksum=expected)


def observe(reader, group, barrier, epoch, output):
    """Write raw observations only outside the timed window. Abort peers on failure."""
    try:
        import torch

        torch.cuda.set_device(0)
        stream = torch.cuda.Stream(device=0)
        metadata = dict(reader=reader, pid=os.getpid(), tid=threading.get_native_id(),
                        time_namespace=os.readlink('/proc/self/ns/time'),
                        device=torch.cuda.get_device_name(0), torch_version=torch.__version__,
                        cuda_version=torch.version.cuda, stream=stream.cuda_stream)
        for item in group:
            record = sample(torch, stream, reader, item, barrier, epoch)
            path = output / item['name'] / f'reader-{reader}.json'
            with path.open('x') as target:
                json.dump(dict(case=item, **metadata, **record), target, indent=2)
            barrier.wait()
    except BaseException:
        barrier.abort()
        raise
