"""Select a real installation or copy it without source/build search paths."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from ament_index_python.packages import get_package_prefix
from hermos_runtime.environment import resolve_installation


PACKAGES = ('hermos_cpu_export_examples', 'hermos_runtime',
    'rclpy_hermos', 'rclpy_hermos_msgs', 'rclpy_hermos_adapters', 'hermoslib',
    'hermos_cie_config_msgs', 'hermos_cie_thread_configurator', 'hermos_ioctl_wrapper',
    'ros2hermos', 'ros2hermos_discovery_agent', 'ros2hermos_discovery_msgs')


@contextmanager
def installation(relocate):
    """Bind tested native artifacts to the runner before launching any peer."""
    with tempfile.TemporaryDirectory(prefix='hermos-e4-install-', dir='/tmp') as temporary:
        root = Path(temporary)
        prefixes = {name: Path(get_package_prefix(name)) for name in PACKAGES}
        if relocate:
            copied = {}
            for prefix in dict.fromkeys(prefixes.values()):
                assert not list(prefix.rglob('*.egg-link')), 'E4 requires non-symlink Python installation'
                destination = root / 'staged' / str(len(copied))
                shutil.copytree(prefix, destination, symlinks=False,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
                copied[prefix] = root / 'relocated' / destination.name
            (root / 'staged').rename(root / 'relocated')
            prefixes = {name: copied[path] for name, path in prefixes.items()}
        selected = list(dict.fromkeys(prefixes.values()))
        python_paths = sorted({path.parent.parent for prefix in selected
            for path in prefix.rglob('__init__.py') if path.parent.name in PACKAGES})
        environment = dict(PATH='/opt/ros/humble/bin:/usr/local/bin:/usr/bin:/bin',
            PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
            AMENT_PREFIX_PATH=os.pathsep.join(map(str, [*selected, Path('/opt/ros/humble')])),
            PYTHONPATH=os.pathsep.join([*map(str, python_paths),
                *(part for part in os.environ.get('PYTHONPATH', '').split(os.pathsep)
                  if part.startswith('/opt/ros/'))]),
            LD_LIBRARY_PATH=os.pathsep.join([*(str(path / 'lib') for path in selected),
                *(part for part in os.environ.get('LD_LIBRARY_PATH', '').split(os.pathsep)
                  if part.startswith('/opt/ros/'))]),
            ROS_DISTRO='humble', ROS_DOMAIN_ID=str(170 + os.getpid() % 30),
            ROS_LOG_DIR=str(root / 'ros-log'), RMW_IMPLEMENTATION='rmw_fastrtps_cpp',
            HERMOS_BRIDGE_MODE='off', HERMOS_NO_DISCOVERY_AGENT='1',
            FASTRTPS_DEFAULT_PROFILES_FILE=str(prefixes['hermos_cpu_export_examples'] /
                'share/hermos_cpu_export_examples/config/fastdds_udp.xml'))
        if relocate:
            assert all('/workspace/' not in value for value in environment.values())
        actual = resolve_installation(
            providers=['rclpy_hermos_adapters', 'hermos_cpu_export_examples'], environment=environment)
        bundle = Path(os.environ['RCLPY_HERMOS_KMOD']).resolve().parents[1]
        artifacts = json.loads((bundle / 'artifacts.json').read_text())['artifacts']
        for path in (actual.library, actual.heaphook):
            relative = 'lib/' + path.name
            assert relative in artifacts, f'bundle lacks {relative}'
            expected = artifacts[relative]['sha256']
            assert hashlib.sha256((bundle / relative).read_bytes()).hexdigest() == expected, (
                f'bundle artifact changed: {relative}')
            assert hashlib.sha256(path.read_bytes()).hexdigest() == expected, (
                f'installed artifact differs from device bundle: {path}')
        yield root, environment
