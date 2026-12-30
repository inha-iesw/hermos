"""Verify the sources and installed bytes used by G5 measurements."""

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tarfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_cpu_sources(root):
    backend = root / 'hermos/src/hermoslib/cmake/generate_source_identity.py'
    outer = root / 'hermos_runtime/hermos_runtime/environment/build_manifest.py'
    return dict(backend=runpy.run_path(str(backend))['source_identity'](root / 'hermos'),
                outer=runpy.run_path(str(outer))['source_identity'](root))


def verify_cpu_install(prefix, sources, *, frozen=False):
    """Bind CPU binaries to their sources, allowing older manifests only after inventory checks."""
    backend = prefix / 'hermoslib/share/hermoslib/source-identity.json'
    manifest = json.loads((prefix / 'hermos_runtime/share/hermos_runtime/cpu-manifest.json').read_text())
    if json.loads(backend.read_text()) != sources['backend'] or manifest['sources'] != sources:
        raise ValueError('installed CPU source identity mismatch')
    roles = {'library': 'hermoslib', 'registry': 'rclpy_hermos', 'native': 'rclpy_hermos'}
    if not frozen or 'session' in manifest['artifacts']:
        roles['session'] = 'rclpy_hermos'
    for role, package in roles.items():
        entry = manifest['artifacts'][role]
        name = Path(entry['path'])
        root = prefix / package
        target = root / name
        if (entry['package'] != package or not name.parts or name.is_absolute() or
                '..' in name.parts or '\\' in entry['path'] or
                not target.resolve().is_relative_to(root.resolve())):
            raise ValueError(f'invalid {role} artifact path')
        if digest(target) != entry['sha256']:
            raise ValueError(f'installed {role} differs from the recorded artifact')


def verify_performance_hook(prefix, release):
    """The benchmark installs a separate Cargo hook after CPU manifest generation."""
    fingerprints = list((release / '.fingerprint').glob('hermos_heaphook-*/lib-hermos_heaphook.json'))
    if len(fingerprints) != 1:
        raise ValueError('missing or ambiguous performance heaphook fingerprint')
    fingerprint = json.loads(fingerprints[0].read_text())
    if fingerprint['features'] != '[]':
        raise ValueError('performance heaphook has observation features')
    hook = prefix / 'hermoslib/lib/libhermos_heaphook.so'
    if digest(hook) != digest(release / hook.name):
        raise ValueError('installed heaphook differs from feature-checked artifact')
    if 'hermos_test_' in subprocess.check_output(['nm', '-D', str(hook)], text=True):
        raise ValueError('performance heaphook exports test instrumentation')
    return fingerprint


def verify_archive(path, expected):
    """Check archived file bytes without extracting them into the working tree."""
    found = {}
    with tarfile.open(path, 'r:gz') as archive:
        for entry in archive:
            if not entry.isfile() or entry.name in found:
                raise ValueError('baseline archive has a non-file or duplicate entry')
            with archive.extractfile(entry) as source:
                found[entry.name] = hashlib.sha256(source.read()).hexdigest()
    if found != expected:
        raise ValueError('baseline archive differs from frozen source manifest')


def bind_frozen_inputs(root, expected, *, replacements=None, archives=()):
    """Bind original hashes to the actual files, or to an archive containing those bytes."""
    bindings = {}
    missing = {}
    for name, sha in expected.items():
        relative = Path(name)
        if not relative.parts or relative.is_absolute() or '..' in relative.parts:
            raise ValueError(f'invalid input path: {name}')
        path = (replacements or {}).get(name, root / name)
        if path.is_file() and digest(path) == sha:
            bindings[str(path.relative_to(root))] = sha
        elif relative.parts[0] in {'build', 'install', 'log'}:
            # These files can be loaded or executed by the experiment.
            raise ValueError('bound input changed: ' + name)
        else:
            missing[name] = sha
    for path in archives:
        if not missing:
            break
        if not path.is_file():
            continue
        remaining = len(missing)
        with tarfile.open(path, 'r:gz') as archive:
            for name in list(missing):
                try:
                    entry = archive.getmember(name)
                except KeyError:
                    continue
                if entry.isfile():
                    with archive.extractfile(entry) as source:
                        if hashlib.sha256(source.read()).hexdigest() == missing[name]:
                            del missing[name]
        if len(missing) < remaining:
            bindings[str(path.relative_to(root))] = digest(path)
    if missing:
        raise ValueError('bound input changed: ' + ', '.join(sorted(missing)))
    return bindings


def verify_build_inputs(root, inputs, archived, *, legacy_archives=()):
    """Older archives omitted exactly two inputs whose build-time hashes survive."""
    legacy = {'phase4_gpu_core_probe/repair/patches/core-lifecycle.patch',
              'build/hermos/device-arm64/host-tools/modpost'}
    omitted = {}
    for name, expected in inputs.items():
        if name in archived:
            if archived[name] != expected:
                raise ValueError(f'frozen compilation input mismatch: {name}')
        elif name in legacy:
            omitted[name] = expected
        else:
            raise ValueError(f'unarchived compilation input: {name}')
    return bind_frozen_inputs(root, omitted, archives=legacy_archives)


def verify_frozen_cpu(root, reference, build, install, prefix, inventory):
    """Verify start/end evidence, archived inputs and the selected install subtree."""
    before = json.loads((reference / 'provenance.json').read_text())
    if before != json.loads((reference / 'provenance-end.json').read_text()):
        raise ValueError('baseline start/end provenance differs')
    verify_archive(reference / 'sources.tar.gz', before['source_sha256'])
    manifest = build / 'build-inputs.json'
    manifest_sha = before['source_sha256'].get(str(manifest.relative_to(root)))
    if manifest_sha is not None and digest(manifest) != manifest_sha:
        raise ValueError('compilation input manifest differs from recorded measurement')
    inputs = json.loads(manifest.read_text())
    legacy_inputs = verify_build_inputs(root, inputs, before['source_sha256'], legacy_archives=(
        root / 'build/hermos/review-fixes/h2-mq-01/sources.tar.gz',))
    expected = {name: sha for name, sha in before['artifact_sha256'].items()
                if (root / name).is_relative_to(install)}
    if not expected or inventory(install) != expected:
        raise ValueError('frozen installation differs from recorded artifacts')
    verify_cpu_install(prefix, before['build_sources'], frozen=True)
    verify_performance_hook(prefix, build / 'heaphook/release')
    return before, expected, legacy_inputs


def verify_bundle(root, bundle, *, expected=None, replacements=None, archives=()):
    """Recheck every source and bundled artifact, optionally using frozen source copies."""
    sources = json.loads((bundle / 'source-before.json').read_text())
    manifest = json.loads((bundle / 'artifacts.json').read_text())
    if expected is not None and expected != dict(source_sha256=sources, artifact_manifest=manifest):
        raise ValueError('bundle differs from its recorded measurement')
    bindings = bind_frozen_inputs(root, sources, replacements=replacements, archives=archives)
    for name, entry in manifest['artifacts'].items():
        path = bundle / name
        if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
            raise ValueError('bound artifact changed: ' + name)
    return dict(source_sha256=bindings, artifact_manifest=manifest)
