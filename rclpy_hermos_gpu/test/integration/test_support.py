"""Host checks for resolving the currently selected C++ probe installation."""

import ament_index_python.packages
import pytest

from support import cpp_transport_peer


def test_cpp_peer_uses_selected_installed_package(monkeypatch, tmp_path):
    executable = tmp_path / 'lib/phase4_gpu_core_probe/g3_transport_peer'
    executable.parent.mkdir(parents=True)
    executable.write_text('#!/bin/sh\nexit 0\n')
    executable.chmod(0o700)
    monkeypatch.setattr(ament_index_python.packages, 'get_package_prefix',
                        lambda package: str(tmp_path) if package == 'phase4_gpu_core_probe' else '')
    assert cpp_transport_peer() == executable


def test_missing_installed_cpp_peer_does_not_fall_back_to_build_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(ament_index_python.packages, 'get_package_prefix', lambda _: str(tmp_path))
    with pytest.raises(RuntimeError, match='rebuild and source'):
        cpp_transport_peer()
