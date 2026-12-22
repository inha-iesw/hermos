"""Verdicts on the records the WP7 probes produce.

Nothing here touches the device, so each rule is exercised on a host with
made-up records in test_judgement.py. The thresholds are the behaviour recorded
on Thor (kernel 6.8.12-1021-tegra, driver 595.78, CUDA 13.2).
"""

MIB = 1 << 20
GIB = 1 << 30
# MemAvailable drifts by tens of MiB on its own. A change counts as the probe's
# memory when it exceeds this share of the expected size, and as no change when
# it stays under the remaining share.
MOST = 0.75
CUDA_ERROR_INVALID_VALUE = 1
SIGKILL = 9
INTACT = {'event': 'verified', 'result': 0, 'mismatches': 0}
# How each owner ending shows in the exit status Python reports.
OWNER_EXIT = {'release': 0, 'exit': 0, 'sigkill': -SIGKILL}


def kb(size):
    return size / 1024


def measured(memory):
    """A reading that failed must not enter a difference as if it were memory."""
    assert all(type(value) is int and value > 0 for value in memory.values()), memory
    return memory


def judge_import(record):
    """U-1: an import keeps the allocation readable, writable and resident."""
    memory = measured(record['mem_available_kb'])
    size = kb(record['bytes'])
    # Controls: the import shows the owner's bytes and MemAvailable shows the allocation.
    assert record['owner_alive'] == INTACT
    assert memory['start'] - memory['owner_ready'] > MOST * size
    # Importing and mapping take no second copy.
    assert memory['owner_ready'] - memory['imported'] < (1 - MOST) * size
    # The owner ended the way this case asks for, not through an error of its own.
    assert record['owner_exit_code'] == OWNER_EXIT[record['owner_ending']]
    if record['owner_ending'] == 'release':
        assert record['owner_release'] == {
            'event': 'released', 'unmap': 0, 'address_free': 0, 'release': 0, 'close_fd': 0}
    # With the owner gone the import still reads, writes and holds the memory.
    assert record['owner_gone'] == INTACT
    assert record['refill'] == {'event': 'filled', 'result': 0}
    assert record['refilled'] == INTACT and record['held_2s'] == INTACT
    assert memory['start'] - memory['owner_gone'] > MOST * size
    # The memory comes back when the importer lets go, and not before.
    assert record['importer_release'] == {
        'event': 'released', 'unmap': 0, 'address_free': 0, 'release': 0}
    assert memory['importer_released'] - memory['owner_gone'] > MOST * size


def judge_unshared(record):
    """Control for U-1: with no import, the owner's exit frees the allocation."""
    memory = measured(record['mem_available_kb'])
    size = kb(record['bytes'])
    assert record['owner_exit_code'] == -SIGKILL
    assert memory['start'] - memory['owner_ready'] > MOST * size
    assert memory['owner_gone'] - memory['owner_ready'] > MOST * size


def judge_stages(run):
    """U-3: where physical memory is taken and returned, and the allocation unit."""
    assert all(step['result'] == 0 for step in run['steps'])
    available = measured({step['step']: step['mem_available_kb'] for step in run['steps']})
    size = kb(run['bytes'])
    large, small = MOST * size, (1 - MOST) * size
    # Reserving addresses is free; cuMemCreate takes the whole size.
    assert abs(available['baseline'] - available['address_reserve']) < small
    assert available['address_reserve'] - available['create'] > large
    # No later call on the allocation takes or returns memory, until the
    # exported descriptor closes. Each call is compared, not only the last.
    for step in ('map', 'set_access', 'write', 'export_fd', 'unmap', 'address_free', 'release'):
        assert abs(available['create'] - available[step]) < small, step
    assert available['close_fd'] - available['release'] > large
    # An ordinary allocation is likewise taken at the call, not at first write.
    assert available['close_fd'] - available['mem_alloc'] > large
    assert abs(available['mem_alloc'] - available['mem_alloc_write']) < small
    assert available['mem_free'] - available['mem_alloc_write'] > large

    granularity = run['granularity_min']
    assert granularity == run['granularity_recommended'] == 2 * MIB
    # A size that is not a multiple of the unit is refused for being that size.
    # Any other error code, such as out of memory, says nothing about the unit.
    assert run['create_result'] == {
        'granularity': 0, 'half_granularity': CUDA_ERROR_INVALID_VALUE,
        'granularity_plus_page': CUDA_ERROR_INVALID_VALUE}
    # Each minimum-size allocation costs a full unit.
    blocks = kb(run['minimum_blocks'] * granularity)
    assert available['mem_free'] - available['minimum_blocks_create'] > MOST * blocks
    assert available['minimum_blocks_release'] - available['minimum_blocks_create'] > MOST * blocks


def judge_exit_trials(records, private_bytes):
    """What every INV-02 trial needs before its samples say anything."""
    known = set()
    for index, record in enumerate(records):
        memory = measured(record['mem_available_kb'])
        # The victim's kernel was writing when it was killed, and its private
        # memory showed in MemAvailable.
        assert record['writing_before_kill'] and record['killed_by_signal'] == SIGKILL
        assert memory['before'] - memory['running'] > MOST * kb(private_bytes)
        assert 0 <= record['kmod_after_kill_us'] < record['reaped_after_kill_us']

        # No other process held a GPU descriptor that could keep the victim's
        # context open. That needs a scan that read every candidate, at least
        # the unlink daemon among them, and candidates that can be accounted
        # for: forked by this victim, or older than it and already seen in this
        # run (a daemon from before the run can only show in the first trial).
        assert record['forked_scan_complete'] and record['forked']
        assert record['forked_processes'] == len(record['forked'])
        assert record['inherited_gpu_descriptors'] == 0
        for process in record['forked']:
            identity = (process['pid'], process['start_ticks'])
            assert process['complete'] and process['gpu_descriptors'] == 0
            if not process['child_of_victim']:
                assert process['start_ticks'] < record['victim_start_ticks']
                assert index == 0 or identity in known, process
            known.add(identity)

        # Samples were read, the first of them after the sentinel was in place.
        # Whether they reach the end of the window is judged per mode below.
        assert record['samples'] >= 1
        assert (record['armed_after_trigger_us'] <= record['first_sample_after_trigger_us']
                <= record['last_sample_after_trigger_us'])
    return records


def judge_control(records):
    """Control for U-2: the sampling detects GPU writes from another process."""
    for record in records:
        assert record['overwritten_samples'] > 0
        assert (record['last_sample_after_trigger_us'] - record['armed_after_trigger_us']
                >= record['window_us'])


def judge_parent_exit(records, private_bytes):
    """U-2 holds at waitid(): no write around or after it, and the memory is back.

    The observation started at the kill. The sentinel that was in place when
    waitid() first reported the exit was never overwritten afterwards, through
    a window that at least one later sample closes. So the claim covers the
    report itself, not only a time after it.
    """
    for record in records:
        memory = record['mem_available_kb']
        observed = record['reaped_after_kill_us'] - record['trigger_after_kill_us']
        # The sampling did see the victim's writes after the kill, so it could
        # have seen later ones.
        assert record['overwritten_samples'] > 0
        assert record['last_write_to_us'] <= record['last_armed_after_trigger_us'] < observed
        assert record['last_sample_after_trigger_us'] - observed >= record['window_us']
        assert abs(memory['before'] - memory['parent_exit']) < (1 - MOST) * kb(private_bytes)


def judge_module_notification(records):
    """U-2 does not hold at the kernel module's notification: a write follows it."""
    for record in records:
        assert (record['last_sample_after_trigger_us'] - record['armed_after_trigger_us']
                >= record['window_us'])
    assert any(record['overwritten_samples'] > 0 for record in records)
