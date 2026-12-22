"""Validate exclusive finish, failure propagation and the overlap detector."""
import json
from multiprocessing import get_context
import time
import pytest
from experiments.g5.gpu_fanout.registered_input.node_close import guarded, verify


class Base:
    def destroy_node(self):
        time.sleep(.01)


def close_one(config, i, gate):
    node = guarded(Base, config, i)()
    gate.wait(timeout=10)
    node.destroy_node()


def test_concurrent_shutdown(tmp_path):
    config = tmp_path / 'config.json'
    config.write_text('{}')
    ctx = get_context('spawn')
    gate = ctx.Barrier(3)
    children = [ctx.Process(target=close_one, args=(config, i, gate)) for i in range(3)]
    for child in children:
        child.start()
    for child in children:
        child.join(15)
        assert child.exitcode == 0
    events = verify(tmp_path, [dict(records=[[0, 1]])] * 3)
    assert len(events) == 3
    assert config.read_text() == '{}'


def test_failure_does_not_record_success(tmp_path):
    class Failed:
        def destroy_node(self):
            raise ValueError('failed')
    config = tmp_path / 'config.json'
    config.write_text('{}')
    with pytest.raises(ValueError, match='failed'):
        guarded(Failed, config, 0)().destroy_node()
    assert not (tmp_path / 'close-0.json').exists()
    guarded(Base, config, 1)().destroy_node()
    assert (tmp_path / 'close-1.json').exists()


@pytest.mark.parametrize('start,end,match', [(4, 9, 'overlapping'), (1, 2, 'before')])
def test_reject_invalid_intervals(tmp_path, start, end, match):
    for i, (a, b) in enumerate([(3, 6), (start, end)]):
        (tmp_path / f'close-{i}.json').write_text(json.dumps(dict(index=i, requested=a, begin=a, end=b)))
    with pytest.raises(ValueError, match=match):
        verify(tmp_path, [dict(records=[[0, 2]])] * 2)
