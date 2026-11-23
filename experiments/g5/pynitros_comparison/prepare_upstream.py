"""Prepare a pinned, explicitly patched PyNITROS comparator without system installs."""

import difflib
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request


ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / 'build/hermos/g5/pynitros-comparison-01'
INSTALL = ROOT / 'install/hermos/g5/pynitros-comparison-01'
REVISIONS = {
    'isaac_ros_nitros': ('ddeee2f3a1be0342588f57bcbed115d71b6f1db4',
                         ('isaac_ros_pynitros',)),
    'isaac_ros_common': ('a0705d84c865f71d7a9e0a29e17c569d4245efed',
                         ('isaac_ros_tensor_list_interfaces',
                          'isaac_ros_nitros_bridge_interfaces')),
}
ARCHIVES = {
    'isaac_ros_nitros': '1d265a65c810bab7a6bfb15ea1de228c2d9452bfc6c9affd6dfe37c9fe5623b0',
    'isaac_ros_common': '41262eee0ff928834e169012365f895fda8ef63a049b43d65ca80154bde73093',
}


def replace_once(text, old, new):
    """Reject upstream drift instead of applying an approximate source patch."""
    if text.count(old) != 1:
        raise ValueError('pinned upstream patch context differs')
    return text.replace(old, new, 1)


def explicit_close(text):
    text = replace_once(text, '    def __del__(self):\n',
                        '    def close(self):\n'
                        '        if getattr(self, "_comparison_closed", False):\n'
                        '            return\n'
                        '        self._comparison_closed = True\n')
    return text + '\n    def __del__(self):\n        self.close()\n'


def patch_builder(text):
    """Keep owned resource cleanup, excluding the process-wide CUDA reset."""
    return explicit_close(replace_once(text, '        runtime.cudaDeviceReset()\n', ''))


def patch_subscriber(text):
    """Wait on the current block's event and retain ref release on callback failure."""
    text = replace_once(text, '        self.event = None\n',
                        '        self.event = None\n        self._comparison_events = {}\n')
    start = text.index('        if nitros_bridge_msg.cuda_event_handle and not self.event:')
    end = text.index('        # Synchronize to upstream Event', start)
    text = text[:start] + '''        key = bytes(nitros_bridge_msg.cuda_event_handle)
        self.event = self._comparison_events.get(key)
        if key and self.event is None:
            self.event_handle = runtime.cudaIpcEventHandle_t()
            self.event_handle.reserved = nitros_bridge_msg.cuda_event_handle
            err, self.event = runtime.cudaIpcOpenEventHandle(self.event_handle)
            self.ASSERT_CUDA_SUCCESS(err)
            self._comparison_events[key] = self.event

''' + text[end:]
    text = replace_once(text,
                        '        # Invoke user-defined callback\n'
                        '        self.input_callback(pynitros_view)\n\n'
                        '        # Decrease Refcount\n'
                        '        pynitros_view.postprocess()\n',
                        '        # Retain read-ref cleanup if the benchmark oracle fails.\n'
                        '        try:\n'
                        '            self.input_callback(pynitros_view)\n'
                        '        finally:\n'
                        '            pynitros_view.postprocess()\n')
    text = replace_once(text,
                        '        if self.event:\n'
                        '            err, = runtime.cudaEventDestroy(self.event)\n',
                        '        for event in self._comparison_events.values():\n'
                        '            err, = runtime.cudaEventDestroy(event)\n')
    return explicit_close(text)


def prepare():
    base = BUILD / 'upstream'
    base.mkdir(parents=True, exist_ok=True)
    manifest = {'variant': 'PyNITROS-4.6-event-cache-fix-no-device-reset',
                'posix_ipc_version': '1.3.0', 'downloads': {}, 'modified_files': {}}
    patches = []
    roots = {}
    for repo, (revision, packages) in REVISIONS.items():
        url = f'https://codeload.github.com/NVIDIA-ISAAC-ROS/{repo}/tar.gz/{revision}'
        archive = base / f'{repo}-{revision}.tar.gz'
        if not archive.exists():
            with urllib.request.urlopen(url, timeout=60) as response:
                archive.write_bytes(response.read())
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != ARCHIVES[repo]:
            raise ValueError(f'upstream archive hash mismatch: {repo}')
        with tarfile.open(archive) as stream:
            members = []
            for member in stream.getmembers():
                parts = Path(member.name).parts
                if len(parts) < 2 or parts[1] not in packages:
                    continue
                if member.name.startswith('/') or '..' in parts or not (
                        member.isfile() or member.isdir()):
                    raise ValueError('unsafe selected archive member')
                members.append(member)
            stream.extractall(base, members=members)
        roots[repo] = base / f'{repo}-{revision}'
        manifest['downloads'][repo] = dict(revision=revision, url=url, sha256=digest)

    def write_variant(source, destination, transform):
        original = source.read_text()
        modified = transform(original)
        destination.write_text(modified)
        key = str(source.relative_to(base))
        manifest['modified_files'][key] = {
            'original_sha256': hashlib.sha256(original.encode()).hexdigest(),
            'modified_sha256': hashlib.sha256(modified.encode()).hexdigest(),
            'installed_or_build_path': str(destination.relative_to(ROOT)),
        }
        patches.extend(difflib.unified_diff(original.splitlines(True), modified.splitlines(True),
                                            fromfile='original/' + key, tofile='variant/' + key))

    original = roots['isaac_ros_nitros'] / 'isaac_ros_pynitros/isaac_ros_pynitros'
    installed = INSTALL / 'python/isaac_ros_pynitros'
    shutil.copytree(original, installed, dirs_exist_ok=True)
    for relative, transform in (
            ('pynitros_type_builders/pynitros_type_builder_base.py', patch_builder),
            ('isaac_ros_pynitros_subscriber.py', patch_subscriber)):
        write_variant(original / relative, installed / relative, transform)

    for package in REVISIONS['isaac_ros_common'][1]:
        source = roots['isaac_ros_common'] / package
        destination = base / 'messages' / package
        shutil.copytree(source, destination, dirs_exist_ok=True)
        for filename, transform in (
                ('package.xml', lambda text: replace_once(
                    text, '  <build_depend>isaac_ros_common</build_depend>\n', '')),
                ('CMakeLists.txt', strip_version_info)):
            write_variant(source / filename, destination / filename, transform)
    (base / 'compatibility.patch').write_text(''.join(patches))
    (INSTALL / 'python/comparison-upstream.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def strip_version_info(text):
    original = (
        '# Embed versioning information into installed files\n'
        'ament_index_get_resource(ISAAC_ROS_COMMON_CMAKE_PATH '
        'isaac_ros_common_cmake_path isaac_ros_common)\n'
        'include("${ISAAC_ROS_COMMON_CMAKE_PATH}/isaac_ros_common-version-info.cmake")\n'
        'generate_version_info(${PROJECT_NAME})\n')
    return replace_once(text, original,
                        '# Version provenance is preserved by the comparison manifest.\n')


if __name__ == '__main__':
    print(json.dumps(prepare(), indent=2))
