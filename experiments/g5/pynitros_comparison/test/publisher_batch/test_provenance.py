"""Frozen sources must remain complete and byte-identical without extraction."""

import hashlib
import io
import tarfile

import pytest

from experiments.g5.evaluation.provenance import verify_archive


def archive(tmp_path, entries):
    path = tmp_path / 'sources.tar.gz'
    with tarfile.open(path, 'w:gz') as output:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            output.addfile(info, io.BytesIO(data))
    return path


def test_frozen_archive_verifies_actual_bytes_without_extracting(tmp_path):
    contents = [('old/module.py', b'old product'), ('current/harness.py', b'harness')]
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in contents}
    verify_archive(archive(tmp_path, contents), expected)
    assert not (tmp_path / 'old').exists()


@pytest.mark.parametrize('entries', [[], [('old.py', b'changed')],
                                   [('old.py', b'original'), ('extra.py', b'extra')],
                                   [('old.py', b'original'), ('old.py', b'original')]])
def test_missing_changed_extra_or_duplicate_archive_entries_fail_closed(tmp_path, entries):
    expected = {'old.py': hashlib.sha256(b'original').hexdigest()}
    with pytest.raises(ValueError, match='archive'):
        verify_archive(archive(tmp_path, entries), expected)
