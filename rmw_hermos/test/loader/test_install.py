"""V-20. Exercise the Humble selector in a fresh process for each selection."""

import csv
import os
from pathlib import Path
import subprocess
import sys

from ament_index_python.packages import get_package_prefix
from ament_index_python.resources import get_resource
import pytest


PYTHON_PROBE = """
from pathlib import Path
from rclpy.utilities import get_rmw_implementation_identifier
import rclpy

rclpy.init()
try:
    print(get_rmw_implementation_identifier())
    print(Path('/proc/self/maps').read_text())
finally:
    rclpy.shutdown()
"""


def symbols(library):
    result = subprocess.check_output(['nm', '-D', '--defined-only', library], text=True)
    return {line.split()[-1] for line in result.splitlines()
            if line.split()[-1].startswith('rmw_')}


def test_install_matches_selector():
    prefix = Path(get_package_prefix('rmw_hermos'))
    for resource in ('rmw_typesupport', 'rmw_typesupport_c', 'rmw_typesupport_cpp'):
        types, root = get_resource(resource, 'rmw_hermos')
        assert Path(root) == prefix
        assert types == get_resource(resource, 'rmw_fastrtps_cpp')[0]

    expected = symbols(Path(get_package_prefix('rmw_implementation')) /
                       'lib/librmw_implementation.so')
    library = prefix / 'lib/librmw_hermos.so'
    assert len(expected) == 88
    assert symbols(library) == expected
    with (prefix / 'share/rmw_hermos/doc/humble-rmw-api.csv').open() as mapping:
        rows = list(csv.DictReader(mapping))
    assert len(rows) == len(expected)
    assert {row['symbol'] for row in rows} == expected
    source = Path(__file__).resolve().parents[2]
    for row in rows:
        assert row['symbol'] + '(' in (source / 'src' / row['source']).read_text()
        assert (source / 'test' / row['test']).is_file()
        assert row['support'] in ('supported', 'profile', 'unsupported')
    # Public RMW functions must not bind back to the process-wide selector.
    undefined = subprocess.check_output(['nm', '-D', '--undefined-only', library], text=True)
    assert not expected.intersection(line.split()[-1] for line in undefined.splitlines())
    deps = subprocess.check_output(['readelf', '-d', library], text=True)
    for forbidden in ('librmw_implementation.so', 'librmw_fastrtps_cpp.so', 'libpython',
                      'librclcpp.so', 'libcuda', 'libhermos'):
        assert forbidden not in deps

    def public_relocations(path):
        output = subprocess.check_output(['readelf', '-rW', path], text=True)
        return expected.intersection(output.split())

    assert not public_relocations(library)
    shared = Path(get_package_prefix('rmw_fastrtps_shared_cpp'))
    assert not public_relocations(shared / 'lib/librmw_fastrtps_shared_cpp.so')
    plugin = Path(get_package_prefix('rmw_fastrtps_cpp'))
    # The only such calls in 6.2.10 are in its init/fini implementations.
    # rmw_hermos owns those operations and never binds the two entry points.
    assert public_relocations(plugin / 'lib/librmw_fastrtps_cpp.so') <= {
        'rmw_init_options_copy', 'rmw_init_options_fini'}


@pytest.mark.parametrize('package', ['rmw_fastrtps_cpp', 'rmw_fastrtps_shared_cpp'])
def test_incompatible_backend_is_rejected(ros_env, tmp_path, package):
    # Simulate a mixed overlay without modifying the system installation.
    manifest = tmp_path / 'share' / package / 'package.xml'
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f'<package><name>{package}</name><version>6.2.99</version></package>')
    library = tmp_path / 'lib' / f'lib{package}.so'
    library.parent.mkdir()
    library.symlink_to(Path(get_package_prefix(package)) / 'lib' / library.name)
    ros_env['LD_LIBRARY_PATH'] = str(library.parent) + os.pathsep + ros_env['LD_LIBRARY_PATH']
    result = subprocess.run([sys.executable, '-c', PYTHON_PROBE], env=ros_env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=15)
    assert result.returncode != 0, result.stdout
    assert 'requires matching Fast DDS RMW packages 6.2.10' in result.stdout, result.stdout


@pytest.mark.parametrize('language', ['python', 'cpp'])
def test_selection_in_fresh_processes(ros_env, language):
    command = ([sys.executable, '-c', PYTHON_PROBE] if language == 'python'
               else [os.environ['RMW_HERMOS_PROBE']])

    def probe(env):
        return subprocess.run(command, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, timeout=15)

    # Exclude this installation even when colcon has sourced it for CTest.
    clean = ros_env.copy()
    for key, marker in [
        ('LD_LIBRARY_PATH', 'librmw_hermos.so'),
        ('AMENT_PREFIX_PATH', 'share/ament_index/resource_index/packages/rmw_hermos'),
    ]:
        clean[key] = os.pathsep.join(
            path for path in clean.get(key, '').split(os.pathsep)
            if path and not (Path(path) / marker).exists())
    absent = probe(clean)
    assert absent.returncode != 0, absent.stdout
    assert 'librmw_hermos.so' in absent.stdout, absent.stdout

    selected = probe(ros_env)
    assert selected.returncode == 0, selected.stdout
    assert 'rmw_hermos' in selected.stdout.splitlines()
    library = Path(get_package_prefix('rmw_hermos')) / 'lib/librmw_hermos.so'
    assert str(library.resolve()) in selected.stdout
    assert 'librmw_fastrtps_cpp.so' in selected.stdout
    for dependency in ('libcuda.', 'libcudart.', 'libhermos', 'libheaphook'):
        assert dependency not in selected.stdout

    restored = probe(dict(ros_env, RMW_IMPLEMENTATION='rmw_fastrtps_cpp'))
    assert restored.returncode == 0, restored.stdout
    assert 'rmw_fastrtps_cpp' in restored.stdout.splitlines()
    assert 'librmw_hermos.so' not in restored.stdout
