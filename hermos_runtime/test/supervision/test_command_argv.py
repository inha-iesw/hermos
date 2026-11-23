"""Resolve a registered peer directly without bypassing its selected overlay."""

import os

import pytest

from hermos_runtime.supervision.group import command_argv


def package(prefix):
    marker = prefix / 'share/ament_index/resource_index/packages/camera_pkg'
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return prefix


def executable(prefix, directory, mode=0o755):
    path = prefix / directory / 'camera_pkg/camera_peer'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/sh\nexit 0\n')
    path.chmod(mode)
    return path


@pytest.mark.parametrize('directory', ['lib', 'libexec'])
def test_package_command_resolves_a_direct_executable(tmp_path, monkeypatch, directory):
    prefix = package(tmp_path)
    peer = executable(prefix, directory)
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(prefix))
    command = dict(package='camera_pkg', argv=['camera_peer', '--argument', 'value'])
    assert command_argv(command) == [str(peer), '--argument', 'value']
    assert command['argv'] == ['camera_peer', '--argument', 'value']


@pytest.mark.parametrize('libexec_mode', [0o755, 0o644])
def test_same_basename_in_both_install_locations_is_ambiguous(
        tmp_path, monkeypatch, libexec_mode):
    prefix = package(tmp_path)
    executable(prefix, 'lib')
    executable(prefix, 'libexec', libexec_mode)
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(prefix))
    with pytest.raises(ValueError, match='ambiguous'):
        command_argv(dict(package='camera_pkg', argv=['camera_peer']))


@pytest.mark.parametrize('directory', [None, 'lib', 'libexec'])
def test_missing_or_nonexecutable_peer_is_rejected(tmp_path, monkeypatch, directory):
    prefix = package(tmp_path)
    if directory:
        executable(prefix, directory, mode=0o644)
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(prefix))
    with pytest.raises(ValueError, match='missing or not executable'):
        command_argv(dict(package='camera_pkg', argv=['camera_peer']))


def test_first_package_overlay_wins_across_install_locations(tmp_path, monkeypatch):
    overlay = package(tmp_path / 'overlay')
    underlay = package(tmp_path / 'underlay')
    peer = executable(overlay, 'libexec')
    executable(underlay, 'lib')
    monkeypatch.setenv('AMENT_PREFIX_PATH', os.pathsep.join(map(str, [overlay, underlay])))
    assert command_argv(dict(package='camera_pkg', argv=['camera_peer'])) == [str(peer)]


def test_missing_overlay_executable_does_not_fall_back_to_underlay(tmp_path, monkeypatch):
    overlay = package(tmp_path / 'overlay')
    underlay = package(tmp_path / 'underlay')
    executable(underlay, 'libexec')
    monkeypatch.setenv('AMENT_PREFIX_PATH', os.pathsep.join(map(str, [overlay, underlay])))
    with pytest.raises(ValueError, match='missing or not executable'):
        command_argv(dict(package='camera_pkg', argv=['camera_peer']))


def test_peer_environment_selects_overlay_without_changing_parent(tmp_path, monkeypatch):
    parent = package(tmp_path / 'parent')
    selected = package(tmp_path / 'peer')
    executable(parent, 'lib')
    peer = executable(selected, 'libexec')
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(parent))
    command = dict(package='camera_pkg', argv=['camera_peer'],
                   env={'AMENT_PREFIX_PATH': str(selected)})
    assert command_argv(command) == [str(peer)]
    assert os.environ['AMENT_PREFIX_PATH'] == str(parent)


def test_raw_argv_remains_a_direct_command(monkeypatch):
    monkeypatch.delenv('AMENT_PREFIX_PATH', raising=False)
    command = dict(argv=['/installed/native_peer', '--argument'])
    result = command_argv(command)
    assert result == command['argv']
    assert result is not command['argv']


def test_missing_package_is_rejected_before_searching_executable(tmp_path, monkeypatch):
    executable(tmp_path, 'libexec')
    monkeypatch.setenv('AMENT_PREFIX_PATH', str(tmp_path))
    with pytest.raises(ValueError, match='package not found'):
        command_argv(dict(package='camera_pkg', argv=['camera_peer']))
