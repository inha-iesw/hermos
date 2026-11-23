"""Comparison must reject cases whose timing protocol or production identity changed."""
import json
from types import SimpleNamespace

import pytest

from experiments.g5.cpu_latency import fanout


@pytest.mark.parametrize('change', ('readers', 'layout', 'rate', 'warmup', 'samples', 'clock',
                                    'waitable', 'peer-case'))
def test_compare_rejects_changed_conditions(tmp_path, monkeypatch, change):
    stages = [tmp_path / name for name in ('before', 'after')]
    for stage in stages:
        case_dir = stage / 'case-1'
        case_dir.mkdir(parents=True)
        config = fanout.case_configuration(1, 3, stage / 'prefix')
        if stage == stages[1]:
            if change == 'readers':
                config['readers'] = 8
            elif change == 'layout':
                config['case']['layout'] = 'dynamic'
            elif change in ('warmup', 'samples', 'rate'):
                key = 'period_ns' if change == 'rate' else change
                config['protocol'][key] += 1
        fanout.save(case_dir / 'case.json', config)

    def measurements(case_dir, config):
        clock, waitable = 'time:[1]', 'sha'
        if case_dir.parent == stages[1]:
            if change == 'clock':
                clock = 'time:[2]'
            elif change == 'waitable':
                waitable = 'other-sha'
            elif change == 'peer-case':
                (case_dir / 'publisher.json').write_text(json.dumps({
                    'case': {}, 'time_namespace': clock, 'notification': {'waitable_sha256': waitable}}))
                (case_dir / 'subscriber-1.json').write_text('{}')
                return actual_measurements(case_dir, config)
        return {}, (clock, waitable)

    actual_measurements = fanout._measurements
    monkeypatch.setattr(fanout, '_measurements', measurements)
    monkeypatch.setattr(fanout, '_session_identity', lambda stage, prefix: (str(prefix), 'kernel'))
    with pytest.raises(ValueError, match='protocol mismatch|differ|different case'):
        fanout.compare(SimpleNamespace(pair=[stages], readers=[1], output=tmp_path / 'result'))
    assert not (tmp_path / 'result').exists()


@pytest.mark.parametrize('changed', ('module', 'prefix', 'lib', 'srcversion'))
def test_session_binds_loaded_module_and_cpu_prefix(tmp_path, changed):
    bundle, prefix = tmp_path / 'bundle', tmp_path / 'prefix'
    hashes = {}
    for name in ('kmod/hermos_rclpy.ko', 'lib/libhermos.so', 'lib/libhermos_heaphook.so'):
        path = bundle / name if name.startswith('kmod') else prefix / 'hermoslib' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        hashes[name] = fanout.digest(path)
    identity = dict(kernel='release', vermagic='release SMP', srcversion='A', devmode='0660')
    fanout.save(bundle / 'artifacts.json', dict(identity, name='hermos_rclpy', artifacts={
        name: {'sha256': value} for name, value in hashes.items()}))
    session = dict(identity, command=['--prefix', str(prefix)], artifact_directory=str(bundle),
                   verified_artifacts=hashes, runner_exit_code=0, owned_module_unloaded=True)
    fanout.save(tmp_path / 'device-session.json', session)
    assert fanout._session_identity(tmp_path, prefix)[0][0] == str(prefix)
    if changed == 'module':
        (bundle / 'kmod/hermos_rclpy.ko').write_bytes(b'other module')
    elif changed == 'lib':
        (prefix / 'hermoslib/lib/libhermos.so').write_bytes(b'other library')
    else:
        if changed == 'srcversion':
            session['srcversion'] = 'B'
        else:
            session['command'][-1] = str(tmp_path / 'other')
        fanout.save(tmp_path / 'device-session.json', session)
    with pytest.raises(ValueError, match='differs'):
        fanout._session_identity(tmp_path, prefix)
