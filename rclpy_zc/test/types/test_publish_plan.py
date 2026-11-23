"""Native metadata batches preserve validation, ownership and all field values."""

import pytest

from rclpy_hermos import _native, ResourceBusy


@pytest.fixture
def handle():
    endpoint = _native._TestTypedPublisher(65536)
    yield endpoint
    endpoint.close()
    trace = endpoint.inspect()
    assert not trace['live']
    assert trace['worker_only']
    assert trace['creates'] == trace['destroys'] == 1


def fields():
    return {'flag': True, 'signed': -(2**31), 'unsigned': 2**64 - 1, 'real': 1.25,
            'u8': [0, 255], 'i64': [-(2**63), 2**63 - 1], 'values': [17, -3],
            'text': '/tmp/한/é', 'core': {'values': [31]}}


def test_batch_publishes_complete_native_values_in_one_submission(handle):
    data = fields()
    handle._publish_fields(data)
    trace = handle.inspect()
    assert trace['published_fields'] == data
    assert trace['batch_submissions'] == 1
    assert trace['borrows'] == trace['publishes'] == 1
    assert trace['cancels'] == 0
    assert not trace['live']


def test_batch_accepts_empty_dynamic_fields(handle):
    data = fields()
    data.update(values=[], text='', core={'values': []})
    handle._publish_fields(data)
    assert handle.inspect()['published_fields'] == data


class IndexOnly:
    def __index__(self):
        return 7


class MisleadingInt(int):
    def __int__(self):
        raise AssertionError('integer conversion must not call user Python code')


@pytest.mark.parametrize('field,value,error', [
    ('signed', True, TypeError), ('signed', IndexOnly(), TypeError),
    ('signed', 2**63, ValueError), ('signed', 2**31, ValueError),
    ('unsigned', -1, ValueError), ('unsigned', 2**64, ValueError),
    ('flag', 1, TypeError), ('real', True, TypeError), ('real', 3.5e38, ValueError),
    ('u8', [0, 256], ValueError), ('u8', [0, True], TypeError),
    ('u8', [0], ValueError), ('u8', [0, 1, 2], ValueError),
    ('i64', [0, 2**63], ValueError), ('values', list(range(9)), ValueError),
    ('text', b'bytes', TypeError), ('core', {'missing': []}, ValueError),
])
def test_batch_rejects_invalid_fields_without_partial_publish_and_recovers(
        handle, field, value, error):
    data = fields()
    data[field] = value
    with pytest.raises(error):
        handle._publish_fields(data)
    assert handle.inspect()['publishes'] == 0
    assert not handle.inspect()['live']
    handle._publish_fields(fields())
    assert handle.inspect()['publishes'] == 1


def test_batch_integer_subclasses_preserve_native_value(handle):
    data = fields()
    data['signed'] = MisleadingInt(8)
    data['u8'] = [MisleadingInt(4), MisleadingInt(255)]
    handle._publish_fields(data)
    assert handle.inspect()['published_fields']['signed'] == 8
    assert handle.inspect()['published_fields']['u8'] == [4, 255]


@pytest.mark.parametrize('change', ['missing', 'extra'])
def test_batch_requires_exact_installed_message_members(handle, change):
    data = fields()
    if change == 'missing':
        del data['signed']
    else:
        data['extra'] = 1
    with pytest.raises(ValueError, match='schema'):
        handle._publish_fields(data)
    assert handle.inspect()['borrows'] == 0


def test_batch_rejects_active_loan_then_succeeds_after_cancel(handle):
    root = handle.borrow_message()
    try:
        with pytest.raises(ResourceBusy):
            handle._publish_fields(fields())
    finally:
        root.cancel(handle.id)
    handle._publish_fields(fields())
    assert handle.inspect()['publishes'] == 1


def test_batch_publish_failure_is_terminal_without_second_cancel(handle):
    handle.fail_publish = True
    with pytest.raises(RuntimeError, match='injected typed publish failure'):
        handle._publish_fields(fields())
    assert not handle.inspect()['live']
    assert handle.inspect()['cancels'] == 0
    handle.fail_publish = False
    handle._publish_fields(fields())
    assert handle.inspect()['publishes'] == 2


def test_batch_rejects_closed_endpoint(handle):
    handle.close()
    with pytest.raises(RuntimeError, match='closed'):
        handle._publish_fields(fields())
    assert handle.inspect()['borrows'] == 0
