"""Host checks for the competitor peer's input and owned-resource boundaries."""

from types import SimpleNamespace

import pytest

from experiments.g5.pynitros_comparison.transport import (
    owned_resources, require_same_resources, sequence_from_frame_id, validate_config)


def test_valid_configuration_matches_the_uint8_comparison():
    validate_config(dict(size=1024, samples=16, warmup=8, period_ns=33333333,
                         blocks=8, depth=4, transport='pynitros', dtype='uint8'))


@pytest.mark.parametrize('field,value', [
    ('size', True), ('blocks', 0), ('depth', 8), ('transport', 'hermos')])
def test_incompatible_configuration_fails_before_cuda_initialization(field, value):
    config = dict(size=1024, samples=16, warmup=8, period_ns=33333333,
                  blocks=8, depth=4, transport='pynitros', dtype='uint8')
    config[field] = value
    with pytest.raises(ValueError):
        validate_config(config)


@pytest.mark.parametrize('value', ['', '12', 'g5:-1', 'g5:invalid'])
def test_bad_descriptor_sequence_is_not_accepted(value):
    with pytest.raises(ValueError):
        sequence_from_frame_id(value)


def test_descriptor_sequence_uses_the_same_integer_as_the_payload():
    assert sequence_from_frame_id('g5:257') == 257


def test_replaced_owned_name_is_rejected_before_cleanup(tmp_path):
    shm = tmp_path / '1234'
    semaphore = tmp_path / 'sem.1234'
    shm.write_bytes(b'\0' * 20)
    semaphore.write_bytes(b'\0' * 32)
    builder = SimpleNamespace(_cuda_memblock_to_cpu_mem={4: SimpleNamespace(
        cpu_shared_mem=SimpleNamespace(name='/1234'), lock=SimpleNamespace(name='/1234'))})
    original = owned_resources(builder, root=tmp_path)
    require_same_resources(original)
    replacement = tmp_path / 'replacement'
    replacement.write_bytes(b'foreign')
    replacement.replace(shm)
    with pytest.raises(RuntimeError, match='identity changed'):
        require_same_resources(original)
    assert shm.read_bytes() == b'foreign'


def test_resource_names_cannot_escape_the_private_shm_root(tmp_path):
    builder = SimpleNamespace(_cuda_memblock_to_cpu_mem={4: SimpleNamespace(
        cpu_shared_mem=SimpleNamespace(name='/../foreign'),
        lock=SimpleNamespace(name='/safe'))})
    with pytest.raises(ValueError, match='resource name'):
        owned_resources(builder, root=tmp_path)
