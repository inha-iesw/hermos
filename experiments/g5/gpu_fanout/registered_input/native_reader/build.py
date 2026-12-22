"""Use the same CPU extension, headers and pybind11 flags as the WP3 test peers."""
from pathlib import Path
import shlex
import subprocess
import sys


def build(stage):
    root = Path.cwd()
    here = Path(__file__).resolve().parent
    flags = root / 'build/hermos/ecosystem-wp3-after-02/rclpy_hermos/CMakeFiles/_native.dir/flags.make'
    prefix = root / 'install/hermos/ecosystem-wp3-after-02/rclpy_hermos/local/lib/python3.10/dist-packages'
    cpu, = (prefix / 'rclpy_hermos').glob('_native*.so')
    package = stage / 'install/rclpy_hermos_gpu/local/lib/python3.10/dist-packages/rclpy_hermos_gpu'
    output = package / 'descriptor_reader.so'
    if output.exists():
        raise FileExistsError(output)
    options = []
    for line in flags.read_text().splitlines():
        if line.startswith(('CXX_DEFINES = ', 'CXX_INCLUDES = ')):
            options.extend(shlex.split(line.split(' = ', 1)[1]))
    subprocess.run(['/usr/bin/c++', '-std=c++17', '-O3', '-fPIC', '-fvisibility=hidden',
                    '-shared', '-Wall', '-Wextra', '-Irclpy_zc/src/types', *options,
                    str(here / 'read.cpp'), str(cpu), '-o', str(output)], check=True)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
