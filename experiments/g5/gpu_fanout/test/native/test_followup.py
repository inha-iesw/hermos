"""Match independent follow-up arms without changing the original 2 x 2 protocol."""

import json

import pytest

from experiments.g5.gpu_fanout.diagnostics.close import check_close, guard_node
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.run import protocol


def test_two_arm_run_alternates_order_and_separates_serial_close():
    settings = protocol(rates=(30,), repeats=2)
    arms = ['A', 'C11']
    cases = matrix(dict(settings, arms=arms, serial_close=True))
    assert [case['arm'] for case in cases] == ['A', 'C11', 'C11', 'A']
    assert all(case['serial_close'] for case in cases)
    assert not any('serial_close' in case for case in matrix(settings))


@pytest.mark.parametrize('arms', [[], ['A', 'A'], ['C12']])
def test_empty_duplicate_and_unknown_selections_rejected(arms):
    with pytest.raises(ValueError):
        matrix(dict(protocol(), arms=arms))


def test_only_opted_in_nodes_write_a_close_trace(tmp_path):
    class Node:
        def destroy_node(self):
            return 'closed'

    config = tmp_path / 'config.json'
    config.write_text('{}')
    (tmp_path / 'last-saved.json').write_text('1')
    node = Node()
    guard_node(node, {}, config, tmp_path / 'publisher.json')
    assert node.destroy_node() == 'closed'
    assert not (tmp_path / 'publisher.close.json').exists()
    guard_node(node, dict(serial_close=True), config, tmp_path / 'publisher.json')
    assert node.destroy_node() == 'closed'
    assert check_close(tmp_path, ['publisher']) > 0
    (tmp_path / 'last-saved.json').write_text(json.dumps(2**63))
    with pytest.raises(ValueError):
        check_close(tmp_path, ['publisher'])
