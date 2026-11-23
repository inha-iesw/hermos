"""Exercise the pinned event fix without importing or initializing CUDA."""

import ast
from types import SimpleNamespace

import pytest

from experiments.g5.pynitros_comparison.prepare_upstream import BUILD, REVISIONS, patch_subscriber


def listener(text, runtime):
    tree = ast.parse(text)
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef)
                  and node.name == 'listener_callback')
    namespace = {'runtime': runtime}
    code = compile(ast.Module(body=[method], type_ignores=[]), '<pinned listener>', 'exec')
    exec(code, namespace)
    return namespace['listener_callback']


@pytest.fixture
def upstream():
    revision = REVISIONS['isaac_ros_nitros'][0]
    path = (BUILD / 'upstream' / f'isaac_ros_nitros-{revision}' /
            'isaac_ros_pynitros/isaac_ros_pynitros/isaac_ros_pynitros_subscriber.py')
    if not path.exists():
        pytest.skip('prepare pinned upstream to run its compatibility regressions')
    return path.read_text()


def receiver():
    released = []

    class View:
        def __init__(self, message, pointer=None):
            self.message = message

        @staticmethod
        def get_pid_fd(message):
            return 1, message.block

        def get_buffer(self):
            return self.message.block

        def get_handle(self):
            return self.message.block

        def get_mapped_size(self):
            return 65536

        def postprocess(self):
            released.append(self.message.block)

    owner = SimpleNamespace(event=None, _comparison_events={}, message_type='image',
                            BRIDGE_TYPE_TO_PYNITROS_VIEW={'image': View},
                            _cuda_memblock_fd_to_ptr={}, _cuda_memblock_handle=[],
                            _cuda_memblock_mapping=[], ASSERT_CUDA_SUCCESS=lambda err: None,
                            input_callback=lambda view: None)
    return owner, released


def test_current_block_event_is_waited_and_cached_across_slot_reuse(upstream):
    opened, waited = [], []

    def open_event(handle):
        opened.append(handle.reserved)
        return 0, bytes(handle.reserved)

    runtime = SimpleNamespace(cudaIpcEventHandle_t=SimpleNamespace,
                              cudaIpcOpenEventHandle=open_event,
                              cudaEventSynchronize=lambda event: (waited.append(event) or 0,))
    owner, released = receiver()
    callback = listener(patch_subscriber(upstream), runtime)
    for block in (1, 2, 1):
        callback(owner, SimpleNamespace(cuda_event_handle=bytes([block]), block=block))
    assert opened == [b'\x01', b'\x02']
    assert waited == [b'\x01', b'\x02', b'\x01']
    assert released == [1, 2, 1]


def test_callback_oracle_failure_still_releases_read_reference(upstream):
    runtime = SimpleNamespace(cudaIpcEventHandle_t=SimpleNamespace,
                              cudaIpcOpenEventHandle=lambda handle: (0, 1),
                              cudaEventSynchronize=lambda event: (0,))
    owner, released = receiver()

    def fail(view):
        raise RuntimeError('checksum failed')

    owner.input_callback = fail
    with pytest.raises(RuntimeError, match='checksum failed'):
        listener(patch_subscriber(upstream), runtime)(
            owner, SimpleNamespace(cuda_event_handle=b'\x01', block=1))
    assert released == [1]
