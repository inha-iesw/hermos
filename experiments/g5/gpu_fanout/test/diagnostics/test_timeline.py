"""Validate cross-process and same-receipt joins using a tiny Nsight SQLite export."""

from contextlib import closing
import sqlite3

import pytest

from experiments.g5.gpu_fanout.diagnostics.timeline import timeline


@pytest.fixture
def trace(tmp_path):
    db = tmp_path / 'trace.sqlite'
    records = [
        dict(pid=11, role='publisher', samples=[[0, 10000, 10012, 10014], [1, 20000, 20012, 20014]]),
        dict(pid=21, role='subscriber', samples=[[1, 20015, 20096]]),
        dict(pid=22, role='subscriber', samples=[[1, 20018, 20079]])]
    for peer in records:
        peer['config'] = dict(transport='hermos', size=1024, warmup=1, samples=1)
    with closing(sqlite3.connect(db)) as c:
        c.executescript("""
            CREATE TABLE NVTX_EVENTS(start, end, globalTid, text, textId);
            CREATE TABLE StringIds(id, value);
            INSERT INTO StringIds VALUES (1,'cudaLaunchKernel_v7000'), (2,'fill_bytes'),
                (3,'reduce_bytes'),(4,'finish');
            CREATE TABLE CUPTI_ACTIVITY_KIND_RUNTIME(start, end, globalTid, correlationId, nameId, returnValue);
            CREATE TABLE CUPTI_ACTIVITY_KIND_KERNEL(start, end, globalPid, correlationId, shortName,
                                                   deviceId, contextId, streamId);
            CREATE TABLE CUPTI_ACTIVITY_KIND_MEMCPY(globalPid, bytes, copyKind);
        """)
        for pid, offset, end, label, kernels in (
                (11, -1000, -986, 'g5.publish.0', [(2, -998, -996, -994, -980)]),
                (11, 0, 14, 'g5.publish.1', [(2, 2, 4, 6, 20)]),
                (21, 15, 96, 'g5.read.0', [(3, 24, 29, 36, 82), (4, 30, 31, 83, 90)]),
                (22, 18, 79, 'g5.read.0', [(3, 25, 32, 31, 68), (4, 33, 34, 69, 77)])):
            tid = (pid << 24) + 19
            c.execute('INSERT INTO NVTX_EVENTS VALUES (?, ?, ?, ?, NULL)', (offset, end, tid, label))
            if pid != 11:
                c.execute("INSERT INTO NVTX_EVENTS VALUES (?, NULL, ?, 'g5.sum', NULL)", (offset + 5, tid))
                c.executemany('INSERT INTO CUPTI_ACTIVITY_KIND_MEMCPY VALUES (?,8,2)', [(pid << 24,)] * 2)
            for name, start, stop, a, b in kernels:
                key = name + (10 if offset < 0 else 0)
                c.execute('INSERT INTO CUPTI_ACTIVITY_KIND_RUNTIME VALUES (?,?,?,?,1,0)',
                          (start, stop, tid, key))
                c.execute('INSERT INTO CUPTI_ACTIVITY_KIND_KERNEL VALUES (?,?,?,?,?,0,1,13)',
                          (a, b, pid << 24, key, name))
        c.commit()
    return db, records


def test_order_is_local_to_reader_and_correlations_are_local_to_process(trace):
    db, records = trace
    rows = timeline(db, records)
    assert len(rows) == 2
    first, last = rows
    assert first['sequence'] == 1 and first['reader'] == 2 and last['reader'] == 1
    assert first['host_read_ns'] == 61 and first['host_total_ns'] == 96
    assert first['fill_ns'] == 14 and first['reduce_ns'] == 37
    assert first['launch_to_start_ns'] == -1  # execution can precede the launch return
    assert first['started_before_first_end'] == 2 and first['host_spread_ns'] == 17
    assert last['reduce_ns'] == 46


@pytest.mark.parametrize('sql', [
    'DELETE FROM CUPTI_ACTIVITY_KIND_KERNEL WHERE shortName=4',
    'UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET globalPid=999 WHERE shortName=3',
    'UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET streamId=23 WHERE shortName=4',
    'UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET end=108 WHERE shortName=4',
    # One missing fill and one double match can leave the total count unchanged.
    'UPDATE CUPTI_ACTIVITY_KIND_RUNTIME SET correlationId=2 WHERE correlationId=12',
    'UPDATE CUPTI_ACTIVITY_KIND_RUNTIME SET start=11 WHERE nameId=1 AND correlationId=3',
    'INSERT INTO NVTX_EVENTS SELECT * FROM NVTX_EVENTS WHERE end IS NOT NULL',
    "DELETE FROM NVTX_EVENTS WHERE text='g5.sum'",
    'DELETE FROM CUPTI_ACTIVITY_KIND_MEMCPY',
])
def test_incomplete_or_inconsistent_trace_fails_closed(trace, sql):
    db, records = trace
    with closing(sqlite3.connect(db)) as c:
        c.execute(sql)
        c.commit()
    with pytest.raises(ValueError):
        timeline(db, records)


def test_swapped_publisher_rows_cannot_take_another_ids_kernels(trace):
    db, records = trace
    records[0]['samples'].reverse()
    with pytest.raises(ValueError, match='order'):
        timeline(db, records)


def test_payload_ids_may_reorder_but_receipt_rows_may_not(trace):
    db, records = trace
    expected = timeline(db, records)
    # Reader 1 now also receives ID 0, 100 ns after ID 1.
    with closing(sqlite3.connect(db)) as c:
        c.executescript("""
            INSERT INTO NVTX_EVENTS SELECT start+100, end+100, globalTid, replace(text, 'read.0', 'read.1'), NULL
                FROM NVTX_EVENTS WHERE globalTid >> 24 = 21;
            INSERT INTO CUPTI_ACTIVITY_KIND_RUNTIME
                SELECT start+100, end+100, globalTid, correlationId+10, nameId, returnValue
                FROM CUPTI_ACTIVITY_KIND_RUNTIME WHERE globalTid >> 24 = 21;
            INSERT INTO CUPTI_ACTIVITY_KIND_KERNEL
                SELECT start+100, end+100, globalPid, correlationId+10, shortName, deviceId, contextId, streamId
                FROM CUPTI_ACTIVITY_KIND_KERNEL WHERE globalPid >> 24 = 21;
            INSERT INTO CUPTI_ACTIVITY_KIND_MEMCPY
                SELECT * FROM CUPTI_ACTIVITY_KIND_MEMCPY WHERE globalPid >> 24 = 21;
        """)
    records[1]['samples'].append([0, 20115, 20196])
    assert timeline(db, records) == expected
    records[1]['samples'].reverse()
    with pytest.raises(ValueError, match='order'):
        timeline(db, records)
