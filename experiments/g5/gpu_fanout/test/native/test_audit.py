"""A usable comparison must describe every configured arm and distinct peer."""

from copy import deepcopy

import pytest

from experiments.g5.gpu_fanout.native.audit import check_peers, check_session, expected_cases
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.run import protocol


def test_resources_opt_in_is_identical_for_six_arms():
    settings = protocol(subscribers=(1,), rates=(5,), repeats=1, resource_diagnostics=True)
    settings['build_id'] = '02'
    cases = matrix(settings)
    assert len(cases) == 6
    assert all(case['resource_diagnostics'] is True for case in cases)
    expected_cases(settings, cases)
    changed = deepcopy(cases)
    changed[-1]['native_rx'] = not changed[-1]['native_rx']
    for invalid in (cases[:-1], changed, cases[::-1]):
        with pytest.raises(ValueError):
            expected_cases(settings, invalid)


def test_distinct_roles_and_processes_not_just_receipt_counts():
    publisher = dict(role='publisher', pid=100, resource_diagnostics=False)
    subscriber = dict(role='subscriber', pid=101, resource_diagnostics=False)
    case = dict(subscribers=2, resource_diagnostics=False)
    last = dict(subscriber, pid=102)
    check_peers(case, [publisher, subscriber, last])
    for change in (dict(pid=100), dict(pid=101), dict(role='publisher'),
                   dict(resource_diagnostics=True), dict(pid=None)):
        with pytest.raises(ValueError):
            check_peers(case, [publisher, subscriber, last | change])


def test_preserve_loss_exit_and_require_cleanup():
    state = dict(test_exit_code=0, runner_exit_code=0, rmmod_exit_code=0,
                 preexisting_sockets_preserved=True, metadata_preserved=True,
                 preexisting_module_preserved=True, owned_module_unloaded=True,
                 cuda_shm_before={'files': 0, 'bytes': 0}, cuda_shm_after={'files': 0, 'bytes': 0})
    check_session(state, True)
    check_session(state | dict(test_exit_code=2, runner_exit_code=2), False)
    with pytest.raises(ValueError):
        check_session(state, False)
    for key in state:
        with pytest.raises(ValueError):
            check_session(state | {key: None}, True)
