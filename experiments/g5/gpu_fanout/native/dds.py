"""Explicit local Fast DDS control for large pageable payloads."""

from pathlib import Path

from experiments.g5.cpu_latency.provenance import ROOT, digest


PROFILE = Path(__file__).with_name('fastdds_shm.xml').resolve()
SEGMENT_BYTES = 320 << 20
LARGE_PROFILE = PROFILE.parent / 'fastpath/fastdds_large.xml'


def profile(case):
    """Use a larger profile only for the separate 128–512 MiB size sweep."""
    return (LARGE_PROFILE, 1536 << 20) if case.get('size', 0) > 64 << 20 else (PROFILE, SEGMENT_BYTES)


def control_environment(case):
    """Preserve ROS_LOCALHOST_ONLY and all QoS. Only Vanilla peers receive this profile."""
    if case.get('dds_shm') and case['transport'] == 'vanilla':
        return {'FASTRTPS_DEFAULT_PROFILES_FILE': str(profile(case)[0])}
    return {}


def mapped_segment(lines):
    """Measure one actual Fast DDS process mapping outside the timed interval."""
    sizes = []
    for line in lines:
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and fields[1] == 'rw-s' and fields[5].startswith('/dev/shm/fastrtps_'):
            start, end = fields[0].split('-')
            sizes.append(int(end, 16) - int(start, 16))
    return max(sizes, default=0)


def verify_control(case, record):
    """Fail if a requested segment was never mapped, even if DDS fell back successfully."""
    reusable = (case.get('reuse_staging', False) and case['transport'] == 'vanilla'
                and record.get('role') == 'publisher')
    if record.get('reused_staging', False) is not reusable:
        raise ValueError('unexpected Vanilla staging mode')
    size = record.get('dds_segment_bytes')
    if control_environment(case):
        if type(size) is not int or size < profile(case)[1]:
            raise ValueError(f'Fast DDS segment missing or undersized: {size}')
    elif size is not None:
        raise ValueError('unexpected SHM control on a default peer')


def capture_profile(value, settings):
    """Include the exact XML bytes in both source archive and final identity."""
    if settings.get('dds_shm'):
        path, _ = profile(settings)
        value['source_sha256'][str(path.relative_to(ROOT))] = digest(path)
    return value
