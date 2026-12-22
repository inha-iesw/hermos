"""One rclpy process per role. A ready RGB tensor enters both paths at the same boundary."""
from array import array
import json
import os
from pathlib import Path
import select
import signal
import sys
from time import monotonic_ns as ns, process_time_ns as cpu
from validate import Validator


def emit(event, **values):
    print(json.dumps(dict(event=event, **values)), flush=True)


def pss():
    return int(next(line for line in Path('/proc/self/smaps_rollup').read_text().splitlines()
                    if line.startswith('Pss:')).split()[1])


def placement():
    """Read task masks and frequency snapshots outside the measured interval."""
    tasks = {}
    for task in Path('/proc/self/task').iterdir():
        try:
            tasks[task.name] = sorted(os.sched_getaffinity(int(task.name)))
        except ProcessLookupError:
            continue
    cpu = Path('/sys/devices/system/cpu/cpu0/cpufreq')
    gpu = Path('/sys/class/devfreq/gpu-gpc-0')
    settings = (cpu / 'scaling_governor', cpu / 'scaling_cur_freq',
                gpu / 'governor', gpu / 'cur_freq')
    clocks = {str(p): p.read_text().strip() for p in settings if os.access(p, os.R_OK)}
    return dict(affinities=tasks, clocks=clocks)


def factory(runtime, args):
    """Construct one peer on the launcher context or a stock rclpy context."""
    import torch
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from sensor_msgs.msg import Image
    raw, role = args
    config = json.loads(Path(raw).read_text())
    index = int(role)
    hermos = runtime is not None
    assert (config['arm'] != 'vanilla') == hermos
    is_pub = index == 0
    width, height = config['width'], config['height']
    shape = (height, width, 3)
    size = width * height * 3
    warmup = config['warmup']
    total = warmup + config['samples']
    if hermos:
        from rclpy_hermos import Node, SubscriptionLimits
        from rclpy_hermos_gpu_msgs.msg import GpuTensor
    else:
        from rclpy.node import Node
        if os.environ.get('LD_PRELOAD'):
            raise RuntimeError('stock arm must not preload HERM0S')
    if config.get('serialized_destroy'):
        from node_close import guarded
        Node = guarded(Node, raw, index)
    node = Node(f't50_node_{os.getpid()}', **({'context': runtime.ros_context} if hermos else {}))
    topic = config['topic']
    qos = QoSProfile(depth=config['depth'], reliability=ReliabilityPolicy.BEST_EFFORT)
    torch.cuda.set_device(0)
    stream = node.device_stream = torch.cuda.Stream(device=0)
    records = []
    seen = set()
    report = dict(pid=os.getpid(), index=index, config=config, records=records,
                  torch=torch.__version__, cuda=torch.version.cuda,
                  time_ns=os.readlink('/proc/self/ns/time'), device=torch.cuda.get_device_name(0))
    state = dict(ready=False, started=False, saved=False, buffer=b'')
    sync_ready = config.get('sync_ready', False)
    if sync_ready and not is_pub:
        report['stream_ready'] = []
    read = None
    direct = config['arm'] == 'direct'
    if not is_pub and (config['arm'] == 'bound' or direct) and config.get('native_reader'):
        from experiments.g5.gpu_fanout.registered_input.native_reader import checked_reader
        read = checked_reader(report, warmup)
    if is_pub:
        if config.get('compare_producer'):
            report['frame_begin'] = []
        if not direct:
            source = torch.empty(shape, dtype=torch.uint8, device='cuda:0')
            header = source.view(-1)[:8].view(torch.int64)
        if hermos:
            endpoint = node.create_publisher(
                GpuTensor, topic, qos, transport='hermos', max_message_bytes=4096)
        else:
            endpoint = node.create_publisher(Image, topic, qos)
            msg = Image()
            msg.width = width
            msg.height = height
            msg.encoding = 'rgb8'
            msg.step = width * 3
            msg.data = array('B', [0]) * size
            host = torch.frombuffer(msg.data, dtype=torch.uint8).reshape(shape)
    else:
        verify = Validator(stream, size, config['validator'])
        if not hermos:
            dest = torch.empty(shape, dtype=torch.uint8, device='cuda:0')
    torch.cuda.synchronize()

    def mark(sequence):
        if sequence == warmup - 1:
            report['warm_pss_kib'] = pss()
            report['cpu_start'] = cpu()
        elif sequence == total - 1:
            report['cpu_end'] = cpu()
            report['end_pss_kib'] = pss()

    def publish_in_place(seq):
        # Only valid for producers that can choose their output storage. Time the
        # borrow and writable export from frame_begin, before the ready boundary.
        with endpoint.borrow_tensor(shape, torch.uint8, 'cuda:0', stream) as loan:
            output = loan.as_tensor()
            output.fill_(seq % 251)
            output.view(-1)[:8].view(torch.int64).fill_(seq)
            stream.synchronize()
            start = ns()
            del output
            posting = ns()
            endpoint.publish(loan)
            return [seq, start, start, start, posting, ns()]

    def publish_ready(seq):
        source.fill_(seq % 251)
        header.fill_(seq)
        stream.synchronize()
        start = ns()
        if config['arm'] == 'bound':
            with endpoint._copy_registered(node.input_binding, stream) as loan:
                acquired = exported = posting = ns()
                endpoint.publish(loan)
                sent = ns()
        elif hermos:
            with endpoint.borrow_tensor(shape, torch.uint8, 'cuda:0', stream) as loan:
                acquired = ns()
                tensor = loan.as_tensor()
                exported = ns()
                tensor.copy_(source)
                del tensor
                posting = ns()
                endpoint.publish(loan)
                sent = ns()
        else:
            acquired = exported = start
            host.copy_(source)
            posting = ns()
            endpoint.publish(msg)
            sent = ns()
        return [seq, start, acquired, exported, posting, sent]

    def publish():
        seq = len(records)
        if 'frame_begin' in report:
            report['frame_begin'].append(ns())
        with torch.cuda.stream(stream):
            record = publish_in_place(seq) if direct else publish_ready(seq)
        records.append(record)
        mark(seq)
        if seq == total - 1:
            emit('SENT', count=total)

    def receive(message):
        entered = ns()
        with torch.cuda.stream(stream):
            if read is not None:
                tensor = message._as_tensor_with_reader(stream, read)
            elif hermos:
                tensor = message.as_tensor(stream=stream)
            else:
                image_layout = message.width, message.height, message.encoding, message.step
                if image_layout != (width, height, 'rgb8', width * 3):
                    raise ValueError('image shape or encoding mismatch')
                host = torch.frombuffer(message.data, dtype=torch.uint8).reshape(shape)
                dest.copy_(host, non_blocking=True)
                tensor = dest
            submitted = ns()
            if sync_ready:
                stream.synchronize()
                ready = ns()
            if tuple(tensor.shape) != shape or tensor.dtype != torch.uint8:
                raise ValueError('wrong tensor')
            seq = verify(tensor)
            done = ns()
            del tensor
        if seq >= total or seq in seen:
            raise ValueError(f'duplicate or out-of-range frame {seq}')
        seen.add(seq)
        if sync_ready:
            report['stream_ready'].append([seq, ready])
        records.append([seq, entered, submitted, done])
        mark(seq)

    if not is_pub:
        if hermos:
            reads = config['reads']
            endpoint = node.create_subscription(
                GpuTensor, topic, receive, qos, transport='hermos',
                limits=SubscriptionLimits(reads, reads * 4096, 4096))
        else:
            endpoint = node.create_subscription(Image, topic, receive, qos)

    def tick():
        if not state['ready']:
            if is_pub and config['arm'] == 'bound':
                with torch.cuda.stream(stream):
                    for bad in (source.transpose(0, 1), source[:1, :, :2], source[0],
                                torch.empty((4, 4, 3), dtype=torch.float32, device='cuda:0')):
                        try:
                            endpoint._bind_rgb(bad, stream)
                        except ValueError as exc:
                            if 'RGB8' not in str(exc):
                                raise
                        else:
                            raise AssertionError('invalid source accepted')
                    if runtime.stats['active_owners'] or runtime.stats['pending_owners']:
                        raise AssertionError('rejected source retained a loan')
                    report['rejected_layouts'] = 4
                    before = ns()
                    node.input_binding = endpoint._bind_rgb(source, stream)
                    report['bind_ns'] = ns() - before
                    try:
                        endpoint._copy_registered(node.input_binding, torch.cuda.default_stream())
                    except ValueError as error:
                        if 'binding' not in str(error):
                            raise
                    else:
                        raise AssertionError('different stream accepted')
                    report['rejected_stream'] = True
            report['pre_pss_kib'] = pss()
            report['placement_before'] = placement()
            state['ready'] = True
            emit('READY', pid=os.getpid())
        if select.select([sys.stdin], [], [], 0)[0]:
            chunk = os.read(sys.stdin.fileno(), 4096)
            if not chunk:
                raise RuntimeError('unexpected control channel EOF')
            state['buffer'] += chunk
        while b'\n' in state['buffer']:
            line, state['buffer'] = state['buffer'].split(b'\n', 1)
            if line == b'connections' and not is_pub:
                emit('CONNECTED', count=endpoint.publisher_count if hermos else node.count_publishers(topic))
            elif line == b'start' and is_pub and not state['started']:
                state['started'] = True
            elif line == b'count' and not is_pub:
                emit('COUNT', count=len(records))
            elif line == b'finish' and not state['saved']:
                if hermos:
                    if is_pub and config['arm'] == 'bound':
                        stream.synchronize()
                        node.input_binding = None
                    runtime.poll()
                    report['runtime_after'] = runtime.stats
                report['placement_after'] = placement()
                mappings = Path('/proc/self/maps').read_text().splitlines()
                report['mapped'] = sorted({s.split()[-1] for s in mappings
                                           if '.so' in s and ('hermos' in s or 'fastrtps' in s)})
                with (Path(raw).parent / f'peer-{index}.json').open('x') as out:
                    json.dump(report, out)
                state['saved'] = node.saved = True
                emit('SAVED', count=len(records))
            else:
                raise RuntimeError(f'bad command {line!r}')
        if is_pub and state['started'] and len(records) < total:
            publish()

    node.saved = False
    node.create_timer(config['period_ns'] / 1e9 if is_pub else 0.005, tick)
    return node


if __name__ == '__main__':
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.signals import SignalHandlerOptions
    from hermos_runtime.supervision.registration import Registration
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = factory(None, sys.argv[1:])
    executor = SingleThreadedExecutor(context=node.context)
    executor.add_node(node)
    stopping = False

    def stop(*args):
        global stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        Registration.from_environment(required=True).wait([])
        while not stopping:
            executor.spin_once(timeout_sec=0.05)
        assert node.saved
    finally:
        executor.shutdown(timeout_sec=3)
        executor.remove_node(node)
        node.destroy_node()
        rclpy.shutdown()
