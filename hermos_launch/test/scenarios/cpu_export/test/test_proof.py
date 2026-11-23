"""Host oracles for complete DDS payloads and verified installation artifacts."""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermos_cpu_export_examples.pipeline.dds import image_record
import installation


def test_image_record_preserves_nanoseconds_padding_endianness_and_frame_id():
    image = SimpleNamespace(
        header=SimpleNamespace(stamp=SimpleNamespace(sec=9, nanosec=123456789), frame_id='cámara'),
        height=2, width=3, encoding='mono16', is_bigendian=1, step=8,
        data=bytes([0, 1, 0, 2, 0, 3, 91, 92, 0, 4, 0, 5, 0, 6, 93, 94]))
    assert image_record(image) == dict(
        header=dict(stamp=dict(sec=9, nanosec=123456789), frame_id='cámara'),
        height=2, width=3, encoding='mono16', is_bigendian=1, step=8,
        data=[0, 1, 0, 2, 0, 3, 91, 92, 0, 4, 0, 5, 0, 6, 93, 94])


def test_image_record_copies_bytes_instead_of_retaining_a_mutable_message():
    image = SimpleNamespace(
        header=SimpleNamespace(stamp=SimpleNamespace(sec=1, nanosec=2), frame_id='frame'),
        height=1, width=2, encoding='mono8', is_bigendian=0, step=2,
        data=bytearray([7, 19]))
    recorded = image_record(image)
    image.data[:] = b'\x00\x00'
    image.header.stamp.sec = 100
    assert recorded['data'] == [7, 19]
    assert recorded['header']['stamp'] == {'sec': 1, 'nanosec': 2}


@pytest.fixture(params=[False, True], ids=['installed', 'relocated'])
def session_installation(tmp_path, monkeypatch, request):
    prefix = tmp_path / 'installed'
    bundle = tmp_path / 'bundle'
    (prefix / 'lib').mkdir(parents=True)
    (bundle / 'lib').mkdir(parents=True)
    entries = {}
    for name, content in [('libhermos.so', b'native library'),
                          ('libhermos_heaphook.so', b'heap hook')]:
        (prefix / 'lib' / name).write_bytes(content)
        (bundle / 'lib' / name).write_bytes(content)
        entries['lib/' + name] = dict(sha256=hashlib.sha256(content).hexdigest())
    (bundle / 'artifacts.json').write_text(json.dumps(dict(artifacts=entries)))
    module = bundle / 'kmod/hermos_rclpy.ko'
    module.parent.mkdir()
    module.write_bytes(b'module')
    monkeypatch.setenv('RCLPY_HERMOS_KMOD', str(module))
    monkeypatch.setenv('AMENT_PREFIX_PATH', '/unused-parent-overlay')
    monkeypatch.setattr(installation, 'get_package_prefix', lambda package: str(prefix))

    def resolve(*, providers, environment):
        assert providers == ['rclpy_hermos_adapters', 'hermos_cpu_export_examples']
        selected = Path(environment['AMENT_PREFIX_PATH'].split(os.pathsep)[0])
        assert selected != Path('/unused-parent-overlay')
        return SimpleNamespace(library=selected / 'lib/libhermos.so',
                               heaphook=selected / 'lib/libhermos_heaphook.so')

    monkeypatch.setattr(installation, 'resolve_installation', resolve)
    return SimpleNamespace(prefix=prefix, bundle=bundle, relocate=request.param)


def test_installation_accepts_matching_bundle(session_installation):
    with installation.installation(session_installation.relocate) as (root, environment):
        selected = Path(environment['AMENT_PREFIX_PATH'].split(os.pathsep)[0])
        assert selected.is_relative_to(root) if session_installation.relocate else (
            selected == session_installation.prefix)


@pytest.mark.parametrize('name', ['libhermos.so', 'libhermos_heaphook.so'])
def test_installation_rejects_missing_bundle_role_before_yield(session_installation, name):
    manifest = session_installation.bundle / 'artifacts.json'
    content = json.loads(manifest.read_text())
    del content['artifacts']['lib/' + name]
    manifest.write_text(json.dumps(content))
    with pytest.raises(AssertionError, match='bundle lacks'):
        with installation.installation(session_installation.relocate):
            pytest.fail('incomplete bundle was accepted before launching peers')


@pytest.mark.parametrize('name', ['libhermos.so', 'libhermos_heaphook.so'])
def test_installation_rejects_changed_bundle_bytes_before_yield(session_installation, name):
    (session_installation.bundle / 'lib' / name).write_bytes(b'changed after verification')
    with pytest.raises(AssertionError, match='bundle artifact changed'):
        with installation.installation(session_installation.relocate):
            pytest.fail('changed bundle was accepted before launching peers')


@pytest.mark.parametrize('name', ['libhermos.so', 'libhermos_heaphook.so'])
def test_installation_rejects_different_installed_bytes_before_yield(session_installation, name):
    (session_installation.prefix / 'lib' / name).write_bytes(b'another installation')
    with pytest.raises(AssertionError):
        with installation.installation(session_installation.relocate):
            pytest.fail('mismatched installation was accepted before launching peers')
