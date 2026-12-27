"""Keep the optional Fast DDS payload control reproducible and separate from defaults."""

from xml.etree import ElementTree as xml

import pytest

from experiments.g5.gpu_fanout.analysis import pair_key
from experiments.g5.gpu_fanout.native.dds import (
    PROFILE, SEGMENT_BYTES, control_environment, mapped_segment, verify_control)
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.run import protocol


def test_profile_uses_stock_dds_topics_and_never_replaces_the_default_control():
    settings = protocol(size=4 << 20, subscribers=(1,), rates=(5,), repeats=1)
    ordinary = matrix(settings)
    tuned = matrix(settings | {'dds_shm': True})
    for a, b in zip(ordinary, tuned):
        assert pair_key(a) != pair_key(b)
        assert not control_environment(a)
        assert a['depth'] == b['depth'] == 4
        assert a['size'] == b['size']
        if b['transport'] == 'vanilla':
            assert control_environment(b) == {'FASTRTPS_DEFAULT_PROFILES_FILE': str(PROFILE)}
        else:
            assert not control_environment(b)
    tree = xml.parse(PROFILE)
    assert int(tree.findtext('.//{*}segment_size')) == SEGMENT_BYTES
    assert SEGMENT_BYTES > 4 * (64 << 20)
    assert tree.find('.//{*}participant').attrib['is_default_profile'] == 'true'
    assert tree.find('.//{*}data_writer') is tree.find('.//{*}data_reader') is None


def test_segment_proof_requires_a_large_middleware_mapping_not_a_large_gpu_allocation():
    maps = ['10000000-30000000 rw-s 00000000 00:01 1 /dev/nvidiactl',
            '20000000-20080000 rw-s 00000000 00:02 2 /dev/shm/fastrtps_a13',
            '80000000-94000000 rw-s 00000000 00:02 3 /dev/shm/fastrtps_b24']
    assert mapped_segment(maps) == SEGMENT_BYTES
    case = dict(transport='vanilla', dds_shm=True)
    verify_control(case, {'dds_segment_bytes': mapped_segment(maps)})
    for invalid in ({}, {'dds_segment_bytes': mapped_segment(maps[:-1])}):
        with pytest.raises(ValueError):
            verify_control(case, invalid)
    with pytest.raises(ValueError):
        verify_control(dict(case, dds_shm=False), {'dds_segment_bytes': SEGMENT_BYTES})


def test_staging_reuse_has_separate_pairs_and_requires_publisher_evidence():
    settings = protocol(subscribers=(1,), rates=(5,), repeats=1) | {'dds_shm': True}
    regular = matrix(settings)
    reused = matrix(settings | {'reuse_staging': True})
    for a, b in zip(regular, reused):
        assert pair_key(a) != pair_key(b)
        assert control_environment(a) == control_environment(b)
    case = next(item for item in reused if item['arm'] == 'A')
    peer = dict(role='publisher', dds_segment_bytes=SEGMENT_BYTES)
    with pytest.raises(ValueError):
        verify_control(case, peer)
    verify_control(case, peer | dict(reused_staging=True))
    with pytest.raises(ValueError):
        verify_control(case, peer | dict(role='subscriber', reused_staging=True))
