"""Above 64 MiB keep the cache bounded and the DDS allocation explicit."""

from xml.etree import ElementTree

import pytest

from experiments.g5.gpu_fanout.native.dds import control_environment, verify_control
from experiments.g5.gpu_fanout.native.matrix import matrix
from experiments.g5.gpu_fanout.run import protocol


@pytest.mark.parametrize('mib,blocks', [(128, 4), (256, 2), (512, 1)])
def test_larger_payloads_remain_in_cache_and_use_sized_shm(mib, blocks):
    settings = protocol(size=mib << 20, rates=(1,), subscribers=(1,), repeats=1)
    a, h = matrix(settings | dict(arms=['A', 'D'], fast_id='02', packed_sum=True,
                                  packed_fill=True, dds_shm=True))
    assert a['packed_fill'] and h['packed_fill']
    assert a['blocks'] == h['blocks'] == blocks
    assert h['blocks'] * h['size'] == 512 << 20
    profile = control_environment(a)['FASTRTPS_DEFAULT_PROFILES_FILE']
    segment = int(ElementTree.parse(profile).findtext('.//{*}segment_size'))
    assert segment >= 3 * h['size']
    verify_control(a, dict(dds_segment_bytes=segment))
    with pytest.raises(ValueError):
        verify_control(a, dict(dds_segment_bytes=320 << 20))
    assert not control_environment(h)
