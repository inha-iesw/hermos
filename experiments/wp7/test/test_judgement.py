"""Host checks of judgement.py.

Each verdict accepts a record shaped like the ones Thor gave and rejects the
same record with one thing wrong. No device, probe or kernel module is used.
"""

import copy

import pytest

import judgement
from judgement import GIB, INTACT, MIB, OWNER_EXIT

AVAILABLE = 100_000_000  # kB, the size of a Thor MemAvailable reading
GIB_KB = GIB // 1024


def import_record(ending):
    record = {
        'bytes': GIB, 'owner_ending': ending, 'owner_exit_code': OWNER_EXIT[ending],
        'owner_alive': dict(INTACT), 'owner_gone': dict(INTACT),
        'refill': {'event': 'filled', 'result': 0},
        'refilled': dict(INTACT), 'held_2s': dict(INTACT),
        'importer_release': {'event': 'released', 'unmap': 0, 'address_free': 0, 'release': 0},
        'mem_available_kb': {
            'start': AVAILABLE, 'owner_ready': AVAILABLE - GIB_KB, 'imported': AVAILABLE - GIB_KB,
            'owner_gone': AVAILABLE - GIB_KB, 'importer_released': AVAILABLE}}
    if ending == 'release':
        record['owner_release'] = {
            'event': 'released', 'unmap': 0, 'address_free': 0, 'release': 0, 'close_fd': 0}
    return record


def unshared_record():
    return {'bytes': GIB, 'owner_exit_code': -9, 'mem_available_kb': {
        'start': AVAILABLE, 'owner_ready': AVAILABLE - GIB_KB, 'owner_gone': AVAILABLE}}


def stages_run():
    blocks_kb = 256 * 2 * MIB // 1024
    held = AVAILABLE - GIB_KB
    available = {
        'baseline': AVAILABLE, 'address_reserve': AVAILABLE, 'create': held, 'map': held,
        'set_access': held, 'write': held, 'export_fd': held, 'unmap': held,
        'address_free': held, 'release': held, 'close_fd': AVAILABLE, 'mem_alloc': held,
        'mem_alloc_write': held, 'mem_free': AVAILABLE,
        'minimum_blocks_create': AVAILABLE - blocks_kb, 'minimum_blocks_release': AVAILABLE}
    return {
        'bytes': GIB, 'granularity_min': 2 * MIB, 'granularity_recommended': 2 * MIB,
        'minimum_blocks': 256,
        'steps': [{'step': step, 'result': 0, 'mem_available_kb': value}
                  for step, value in available.items()],
        'create_result': {'granularity': 0, 'half_granularity': 1, 'granularity_plus_page': 1}}


def step(run, name):
    return next(entry for entry in run['steps'] if entry['step'] == name)


def exit_record(mode, trial=0, private_bytes=512 * MIB):
    """One INV-02 trial. Trial 0's victim forks the daemon that later trials reuse."""
    window = 200_000
    reported = 65_000  # waitid() after the kill
    times = {
        # Sampling starts at the kill and ends a window after the report.
        'waitpid': dict(trigger_after_kill_us=5, armed_after_trigger_us=150,
                        first_sample_after_trigger_us=200, last_armed_after_trigger_us=9_000,
                        last_sample_after_trigger_us=reported + window + 30,
                        overwritten_samples=3, last_write_from_us=8_000, last_write_to_us=8_900),
        # Sampling starts at the module notification and lasts one window.
        'kmod': dict(trigger_after_kill_us=404, armed_after_trigger_us=100,
                     first_sample_after_trigger_us=140, last_armed_after_trigger_us=6_000,
                     last_sample_after_trigger_us=100 + window + 20,
                     overwritten_samples=2, last_write_from_us=5_000, last_write_to_us=5_900),
        # The victim lives through the window and is killed after it.
        'control': dict(trigger_after_kill_us=-(window + 500), armed_after_trigger_us=100,
                        first_sample_after_trigger_us=140,
                        last_armed_after_trigger_us=100 + window + 60,
                        last_sample_after_trigger_us=100 + window + 20,
                        overwritten_samples=5_000, last_write_from_us=100 + window - 20,
                        last_write_to_us=100 + window + 20)}[mode]
    victim_kb = private_bytes // 1024
    return {
        'trial': trial, 'mode': mode, 'victim_start_ticks': 1_000 + 100 * trial,
        'writing_before_kill': True, 'killed_by_signal': 9,
        'forked_scan_complete': True, 'forked_processes': 1, 'inherited_gpu_descriptors': 0,
        'forked': [{'pid': 500, 'start_ticks': 1_001, 'child_of_victim': trial == 0,
                    'descriptors': 7, 'gpu_descriptors': 0, 'complete': True}],
        'window_us': window, 'kmod_after_kill_us': 400, 'reaped_after_kill_us': reported,
        'samples': 6_000, **times,
        'mem_available_kb': {
            'before': AVAILABLE, 'running': AVAILABLE - victim_kb, 'armed': AVAILABLE - victim_kb,
            'parent_exit': AVAILABLE, 'after': AVAILABLE}}


def changed(record, **fields):
    record = copy.deepcopy(record)
    for key, value in fields.items():
        target = record
        *path, last = key.split('__')
        for part in path:
            target = target[int(part) if part.isdigit() else part]
        target[int(last) if last.isdigit() else last] = value
    return record


def rejects(verdict, *arguments):
    with pytest.raises(AssertionError):
        verdict(*arguments)


@pytest.mark.parametrize('ending', ['release', 'exit', 'sigkill'])
def test_import_verdict_accepts_each_owner_ending(ending):
    judgement.judge_import(import_record(ending))


@pytest.mark.parametrize('ending, exit_code', [('sigkill', 3), ('sigkill', 0), ('release', -9),
                                               ('exit', 1)])
def test_import_verdict_rejects_an_owner_that_ended_another_way(ending, exit_code):
    rejects(judgement.judge_import, changed(import_record(ending), owner_exit_code=exit_code))


def test_import_verdict_rejects_a_failed_memory_reading():
    rejects(judgement.judge_import,
            changed(import_record('sigkill'), mem_available_kb__owner_gone=-1))


def test_unshared_verdict_needs_the_owner_to_die_by_sigkill():
    judgement.judge_unshared(unshared_record())
    rejects(judgement.judge_unshared, changed(unshared_record(), owner_exit_code=0))


def test_stages_verdict_accepts_the_recorded_shape():
    judgement.judge_stages(stages_run())


@pytest.mark.parametrize('name', ['map', 'set_access', 'export_fd', 'unmap', 'address_free'])
def test_stages_verdict_rejects_memory_that_moves_at_a_call_in_between(name):
    run = stages_run()
    step(run, name)['mem_available_kb'] -= GIB_KB
    rejects(judgement.judge_stages, run)


@pytest.mark.parametrize('size', ['half_granularity', 'granularity_plus_page'])
def test_stages_verdict_rejects_a_refusal_for_another_reason(size):
    run = stages_run()
    run['create_result'][size] = 2  # CUDA_ERROR_OUT_OF_MEMORY
    rejects(judgement.judge_stages, run)


def test_stages_verdict_rejects_failed_memory_readings():
    run = stages_run()
    for name in ('create', 'write', 'release'):
        step(run, name)['mem_available_kb'] = -1
    rejects(judgement.judge_stages, run)


@pytest.mark.parametrize('mode', ['control', 'waitpid', 'kmod'])
def test_trial_checks_accept_a_run_that_reuses_the_first_daemon(mode):
    records = [exit_record(mode, trial) for trial in range(3)]
    assert judgement.judge_exit_trials(records, 512 * MIB) is records


@pytest.mark.parametrize('fields', [
    dict(samples=0),
    dict(first_sample_after_trigger_us=100),  # read before the sentinel was in place
    dict(writing_before_kill=False),
    dict(killed_by_signal=0),
    dict(forked_scan_complete=False),
    dict(forked=[], forked_processes=0),
    dict(forked__0__complete=False),
    dict(forked__0__gpu_descriptors=1),
    dict(inherited_gpu_descriptors=1),
    dict(mem_available_kb__parent_exit=-1),
    dict(mem_available_kb__running=AVAILABLE),
])
def test_trial_checks_reject_a_trial_that_shows_nothing(fields):
    rejects(judgement.judge_exit_trials, [changed(exit_record('waitpid'), **fields)], 512 * MIB)


def test_trial_checks_reject_a_namesake_that_is_not_the_known_daemon():
    first, second = exit_record('waitpid', 0), exit_record('waitpid', 1)
    rejects(judgement.judge_exit_trials, [first, changed(second, forked__0__pid=777)], 512 * MIB)
    # A namesake younger than the victim was not forked before it.
    rejects(judgement.judge_exit_trials,
            [first, changed(second, forked__0__start_ticks=9_999)], 512 * MIB)


def test_parent_exit_verdict_accepts_an_observation_across_the_report():
    judgement.judge_parent_exit([exit_record('waitpid')], 512 * MIB)
    judgement.judge_parent_exit([exit_record('waitpid', private_bytes=4 * GIB)], 4 * GIB)


@pytest.mark.parametrize('fields', [
    # A write was seen after waitid() reported the exit.
    dict(last_armed_after_trigger_us=70_000, last_write_to_us=69_900),
    # The samples stop before the window after the report ends.
    dict(last_sample_after_trigger_us=65_000 + 100_000),
    # The sampling never saw the victim write, so its silence says nothing.
    dict(overwritten_samples=0, last_write_from_us=-1, last_write_to_us=-1),
    # The victim's memory is not back when the exit is reported.
    dict(mem_available_kb__parent_exit=AVAILABLE - 512 * MIB // 1024),
])
def test_parent_exit_verdict_rejects(fields):
    rejects(judgement.judge_parent_exit, [changed(exit_record('waitpid'), **fields)], 512 * MIB)


def test_module_notification_verdict_needs_a_write_and_a_full_window():
    records = [exit_record('kmod', trial) for trial in range(3)]
    judgement.judge_module_notification(records)
    silent = [changed(record, overwritten_samples=0) for record in records]
    judgement.judge_module_notification(silent[:2] + records[2:])
    rejects(judgement.judge_module_notification, silent)
    rejects(judgement.judge_module_notification,
            [changed(records[0], last_sample_after_trigger_us=50_000)])


def test_control_verdict_needs_every_trial_to_show_writes():
    records = [exit_record('control', trial) for trial in range(3)]
    judgement.judge_control(records)
    rejects(judgement.judge_control, records[:2] + [changed(records[2], overwritten_samples=0)])
