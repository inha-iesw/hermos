"""The installed CMake API owns allowlists, build inputs and executable placement."""

from pathlib import Path
import os
import shutil
import subprocess

import pytest


@pytest.fixture
def installed_sources(tmp_path):
    runtime = Path(__file__).resolve().parents[2]
    share = tmp_path / 'share/hermos_runtime'
    shutil.copytree(runtime / 'cmake', share / 'cmake')
    shutil.copytree(runtime / 'src/dds_export', share / 'dds_export')
    return share


def run(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=150)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize(('name', 'types', 'reason'), [
    ('export', [], 'at least one explicit CPU message type'),
    ('bad-name', ['std_msgs/msg/String'], 'simple executable name'),
    ('export', ['std_msgs/msg/string'], 'Invalid DDS export message type'),
    ('export', ['std_msgs/msg/S"x'], 'Invalid DDS export message type'),
    ('export', ['Std_msgs/msg/X'], 'Invalid DDS export message type'),
    ('export', ['std_msgs/srv/X'], 'Invalid DDS export message type'),
    ('export', ['rclpy_hermos_gpu_msgs/msg/GpuTensor'], 'GPU descriptor'),
    ('export', ['ros2_cuda_ipc_msgs/msg/BufferCore'], 'GPU descriptor'),
    ('export', ['std_msgs/msg/String', 'ros2_cuda_ipc_msgs/msg/BufferCore'], 'GPU descriptor'),
])
def test_invalid_allowlist_is_rejected_before_generation(installed_sources, tmp_path, name, types, reason):
    probe = tmp_path / 'reject.cmake'
    values = ' '.join('[[%s]]' % value for value in types)
    probe.write_text(
        f'include("{installed_sources}/cmake/hermos_add_dds_exporter.cmake")\n'
        f'hermos_add_dds_exporter([[{name}]] TYPES {values})\n')
    result = subprocess.run(['cmake', '-P', str(probe)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode != 0
    assert reason in ' '.join((result.stdout + result.stderr).split())
    assert not (tmp_path / 'dds_export').exists()


def test_build_installs_only_bootstrap_in_ros_executable_tree(installed_sources, tmp_path):
    source, build, prefix = [tmp_path / name for name in ('source', 'build', 'install')]
    source.mkdir()
    (source / 'CMakeLists.txt').write_text(f'''cmake_minimum_required(VERSION 3.20)
project(dds_export_fixture)
find_package(ament_cmake REQUIRED)
find_package(hermos_runtime REQUIRED)
include_directories("${{CMAKE_CURRENT_SOURCE_DIR}}")
include("{installed_sources}/cmake/hermos_install_cpu_executable.cmake")
include("{installed_sources}/cmake/hermos_add_dds_exporter.cmake")
hermos_add_dds_exporter(export TYPES std_msgs/msg/String std_msgs/msg/String)
ament_package()
''')
    (source / 'gateway.hpp').write_text('#error Caller header must not replace exporter implementation\n')
    (source / 'package.xml').write_text('''<package format="3">
<name>dds_export_fixture</name><version>0.0.0</version><description>Export fixture</description>
<maintainer email="test@example.com">test</maintainer><license>Apache-2.0</license>
<buildtool_depend>ament_cmake</buildtool_depend><depend>hermos_runtime</depend>
<depend>std_msgs</depend><export><build_type>ament_cmake</build_type></export></package>
''')
    run(['cmake', '-S', str(source), '-B', str(build), '-DBUILD_TESTING=OFF',
         '-DCMAKE_INSTALL_PREFIX=' + str(prefix)])
    main = (build / 'dds_export/export/main.cpp').read_text()
    assert main.count('"std_msgs/msg/String"') == 1
    assert 'sensor_msgs/msg/Image' not in main
    run(['cmake', '--build', str(build), '-j2'])
    run(['cmake', '--install', str(build)])
    wrapper = prefix / 'lib/dds_export_fixture/export'
    peer = prefix / 'libexec/dds_export_fixture/export_peer'
    assert os.access(wrapper, os.X_OK) and os.access(peer, os.X_OK)
    assert 'run_executable' in wrapper.read_text()
    assert not (prefix / 'lib/dds_export_fixture/export_peer').exists()
    assert not (prefix / 'share/hermos_bridge_plugins').exists()
    assert '--input-topic' in run([str(peer), '--help'])
